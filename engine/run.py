"""Analysis engine. Runs unattended in GitHub Actions.

  python run.py --until 12:20      # loop until 12:20 IST, publishing every minute
  python run.py --once             # single update (used for evening / manual runs)

Output: live.json (+ briefs.json) pushed to the `data` branch, read by the dashboard.
"""
import argparse
import datetime as dt
import json
import logging
import os
import shutil
import subprocess
import time
import traceback

import numpy as np

from data_sources import FailoverProvider, now_ist
from fundamentals import Fundamentals
from indicators import add_daily
from news import fetch_news
from strategies import INTRA_STATS, backtest, gap_candidates, intraday_picks, rs_ranks, swing_picks
from universe import load_universe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("engine")

OUT = os.environ.get("OUT_DIR", "/tmp/pub")
DISCLAIMER = ("For education and research only. This is a rules-based model, not a SEBI-registered "
              "investment adviser, and nothing here is investment advice. Markets carry risk of loss; "
              "past results don't guarantee future returns. Always use a stop-loss and decide your own "
              "position size.")

OPEN, CLOSE = dt.time(9, 15), dt.time(15, 30)
# Known NSE trading holidays (weekdays). Unknown ones are detected automatically from missing bars.
HOLIDAYS = {"2026-12-25"}


def t_ist(s):
    h, m = map(int, s.split(":"))
    return dt.time(h, m)


def session_frac(now):
    mins = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    return float(min(max(mins / 375, 0.0), 1.0))


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if (o != o or o in (float("inf"), float("-inf"))) else round(float(o), 4)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


class Publisher:
    """Force-pushes a single-commit `data` branch so the history never grows."""

    def __init__(self):
        self.repo = os.environ.get("GITHUB_REPOSITORY")
        self.token = os.environ.get("GITHUB_TOKEN")
        os.makedirs(OUT, exist_ok=True)
        self.enabled = bool(self.repo and self.token)
        if self.enabled:
            # start from the current data branch so briefs.json survives between jobs
            subprocess.run(["git", "init", "-q", OUT], check=True)
            self._git("remote", "add", "origin",
                      f"https://x-access-token:{self.token}@github.com/{self.repo}.git", check=False)
            self._git("config", "user.name", "nse-engine")
            self._git("config", "user.email", "actions@users.noreply.github.com")
            if self._git("fetch", "-q", "--depth=1", "origin", "data", check=False).returncode == 0:
                self._git("checkout", "-q", "-B", "data", "FETCH_HEAD")
            else:
                self._git("checkout", "-q", "--orphan", "data")

    def _git(self, *a, check=True):
        return subprocess.run(["git", "-C", OUT, *a], check=check, capture_output=True, text=True)

    def read(self, name, default):
        try:
            with open(os.path.join(OUT, name)) as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return default

    def write(self, files):
        for name, obj in files.items():
            with open(os.path.join(OUT, name), "w") as f:
                json.dump(clean(obj), f, separators=(",", ":"))
        if not self.enabled:
            return
        self._git("add", "-A")
        if self._has_commit():
            self._git("commit", "-q", "--amend", "-m", "data update", check=False)
        else:
            self._git("commit", "-q", "-m", "data update", check=False)
        r = self._git("push", "-q", "-f", "origin", "HEAD:data", check=False)
        if r.returncode:
            log.error("push failed: %s", r.stderr[-300:])

    def _has_commit(self):
        return self._git("rev-parse", "-q", "--verify", "HEAD", check=False).returncode == 0


class Engine:
    def __init__(self):
        self.provider = FailoverProvider(os.environ.get("UPSTOX_ANALYTICS_TOKEN") or None)
        self.sectors, self.names = load_universe()
        self.symbols = sorted(self.sectors)
        self.pub = Publisher()
        self.briefs = self.pub.read("briefs.json", {})
        self.fund = Fundamentals(self.pub.read("fundamentals.json", {}))
        self.news, self.news_at = [], 0
        self.bars, self.bars_at = {}, 0
        self.intraday, self.swing = [], []
        self.quotes, self.indices = {}, {}
        self.holiday = now_ist().date().isoformat() in HOLIDAYS
        self.load_daily()

    def load_daily(self):
        t0 = time.time()
        raw = self.provider.daily(self.symbols)
        today = now_ist().date()
        self.daily = {}
        for s, d in raw.items():
            d = d[d.index.date < today]          # completed sessions only; today comes from live quotes
            if len(d) >= 60:
                self.daily[s] = add_daily(d)
        log.info("Daily data: %d/%d symbols in %.0fs", len(self.daily), len(self.symbols), time.time() - t0)
        t0 = time.time()
        self.bt_overall, self.bt_per = backtest(self.daily)
        log.info("Backtest done in %.0fs: %s", time.time() - t0, self.bt_overall["all"])
        self.rs = rs_ranks(self.daily)

    # --------------------------------------------------------------- market
    def market_snapshot(self, now):
        rows = []
        for s, d in self.daily.items():
            q = self.quotes.get(s)
            pc = float(d["close"].iat[-1])
            ltp = (q or {}).get("ltp") or pc
            rows.append((s, ltp, (ltp / pc - 1) * 100, float(d["ema50"].iat[-1]), float(d["val20"].iat[-1])))
        adv = sum(1 for r in rows if r[2] > 0.05)
        dec = sum(1 for r in rows if r[2] < -0.05)
        above50 = np.mean([r[1] > r[3] for r in rows]) * 100 if rows else 50
        liquid = [r for r in rows if r[4] >= 20e7]
        liquid.sort(key=lambda r: -r[2])
        mv = lambda r: {"symbol": r[0], "price": round(r[1], 2), "change_pct": round(r[2], 2)}  # noqa: E731
        regime = "Bullish" if above50 >= 60 else ("Bearish" if above50 < 40 else "Neutral")
        status = ("Pre-open" if now.time() < OPEN else "Open" if now.time() <= CLOSE else "Closed")
        if now.weekday() >= 5:
            status = "Closed (weekend)"
        return {"status": status, "indices": self.indices, "advancers": adv, "decliners": dec,
                "pct_above_50dma": round(float(above50), 1), "regime": regime,
                "gainers": [mv(r) for r in liquid[:10]], "losers": [mv(r) for r in liquid[::-1][:10]],
                "universe": len(self.daily)}

    def refresh_quotes(self):
        try:
            self.quotes = self.provider.quotes(list(self.daily)) or self.quotes
        except Exception as e:  # noqa: BLE001
            log.warning("quotes failed: %s", e)
        try:
            idx = self.provider.indices() or {}
            for k, v in idx.items():
                prev = self.indices.get(k, {})
                v.setdefault("prev_close", prev.get("prev_close"))
            self.indices = {**self.indices, **idx}
        except Exception as e:  # noqa: BLE001
            log.warning("indices failed: %s", e)

    def shortlist(self, now, n=40):
        frac = max(session_frac(now), 0.02)
        cand = []
        for s, q in self.quotes.items():
            d = self.daily.get(s)
            if d is None or d["val20"].iat[-1] < 20e7 or not q.get("ltp"):
                continue
            chg = (q["ltp"] / d["close"].iat[-1] - 1) * 100
            rvol = (q.get("volume") or 0) / (d["vol20"].iat[-1] * frac) if d["vol20"].iat[-1] else 0
            cand.append((abs(chg) * (0.5 + min(rvol, 5)), s))
        cand.sort(reverse=True)
        return [s for _, s in cand[:n]]

    # --------------------------------------------------------------- briefs
    def make_brief(self, slot, now, mkt):
        idx = mkt["indices"]
        lines = [f"**Market brief {now:%a %d %b %Y}, {slot[:2]}:{slot[2:]} AM IST**", ""]
        for k in ("NIFTY 50", "NIFTY BANK", "INDIA VIX"):
            v = idx.get(k)
            if v and v.get("ltp"):
                lines.append(f"- {k}: {v['ltp']:,.2f}")
        lines.append(f"- Breadth: {mkt['pct_above_50dma']}% of {mkt['universe']} stocks above their 50-day "
                     f"average. Regime: **{mkt['regime']}**.")
        if slot == "0930":
            lines.append(f"- First 15 minutes: {mkt['advancers']} advancing, {mkt['decliners']} declining.")
            g = ", ".join(f"{m['symbol']} {m['change_pct']:+.1f}%" for m in mkt["gainers"][:5])
            lo = ", ".join(f"{m['symbol']} {m['change_pct']:+.1f}%" for m in mkt["losers"][:5])
            lines += [f"- Top gainers: {g}", f"- Top losers: {lo}"]
        lines += ["", "**Delivery ideas (1-10 days, dip in a leader)**"]
        buys = [p for p in self.swing if not p.get("watch")]
        for p in buys[:8]:
            lines.append(f"- {'STRONG BUY' if p.get('tier') == 'Strong' else 'BUY (half size)'} {p['symbol']} (risk {p['risk']}): buy {p['buy_zone'][0]}-{p['buy_zone'][1]}, "
                         f"stop {p['stop']}, exit on a close above the 5-day average (about {p['target1']}), "
                         f"stretch target {p['target2']}")
        if not buys:
            lines.append("- No stock meets every rule today. Staying in cash is a position too.")
        watch = [p["symbol"] for p in self.swing if p.get("watch")][:8]
        if watch:
            lines.append(f"- Watchlist (close to a buy signal): {', '.join(watch)}")
        if slot == "0930":
            lines += ["", "**Intraday ideas**"]
            gaps = [f"{p['symbol']} {p['gap_pct']:+.1f}%" for p in self.intraday][:10]
            lines.append("- Failed-gap trades trigger between 10:15 and 11:00 AM. Gap watchlist: "
                         + (", ".join(gaps) if gaps else "no liquid stock gapped 2%+ today."))
        heads = [n for n in self.news if n["sentiment"] != 0][:5]
        if heads:
            lines += ["", "**News to watch**"] + [f"- {n['title']} ({n['source']})" for n in heads]
        bt = self.bt_overall.get("all", {})
        if bt.get("trades"):
            lines += ["", f"_Delivery model backtest ({bt['from'][:4]}-{bt['to'][:4]}, {bt['trades']} trades): "
                          f"{bt['win_rate']}% wins, {bt['avg_ret']:+.2f}% average per trade after costs, "
                          f"profit factor {bt['profit_factor']}._"]
        return {"date": str(now.date()), "slot": slot, "generated_at": now.isoformat(), "text": "\n".join(lines)}

    # --------------------------------------------------------------- loop
    def update(self, now, force_bars=False):
        market_open = OPEN <= now.time() <= CLOSE and now.weekday() < 5 and not self.holiday
        self.refresh_quotes()
        if time.time() - self.news_at > 600:
            try:
                self.news = fetch_news(list(self.daily), self.names)
                self.news_at = time.time()
            except Exception as e:  # noqa: BLE001
                log.warning("news failed: %s", e)
        live = (market_open or now.time() > CLOSE) and not self.holiday and now.weekday() < 5
        live = live and bool(self.quotes)
        self.swing = swing_picks(self.daily, self.quotes, self.sectors, self.bt_per, self.rs,
                                 max(session_frac(now), 0.15), live)[:25]
        if market_open and now.time() >= dt.time(9, 20):
            if force_bars or time.time() - self.bars_at > 170:
                self.bars = self.provider.intraday(gap_candidates(self.daily, self.quotes)[:60])
                self.bars_at = time.time()
                if self.bars and not any(len(b) and b.index[-1].date() == now.date() for b in self.bars.values()):
                    log.warning("No intraday bars for today: treating as a market holiday")
                    self.holiday = True
            ip = intraday_picks(self.bars, self.daily, self.quotes, self.sectors, now)
            if now.time() > dt.time(11, 5):
                # keep the trades that triggered in the window; drop untriggered watchlist names
                keep = {p["symbol"] for p in self.intraday if not p.get("watch")}
                ip = [p for p in ip if p["symbol"] in keep]
                for p in ip:
                    p["watch"] = False
            note = ("Failed-gap trades: stocks that gapped 2%+ and reversed through the open and VWAP. "
                    "Signals only between 10:15 and 11:00 AM; exit everything by 3:15 PM.")
            if now.time() >= dt.time(15, 15):
                note = "3:15 PM: square off all intraday positions."
            self.intraday = ip[:20]
        else:
            note = ("Gap watchlist appears after 9:20 AM; signals between 10:15 and 11:00 AM." if now.time() < dt.time(9, 20)
                    else "Market closed. Intraday ideas reset tomorrow.")
            if now.time() < dt.time(9, 20):
                self.intraday = []
        news_by_sym = {}
        for n in self.news:
            for s in n["symbols"]:
                news_by_sym.setdefault(s, []).append({"title": n["title"], "link": n["link"],
                                                      "sentiment": n["sentiment"]})
        for p in self.swing + self.intraday:
            p["news"] = news_by_sym.get(p["symbol"], [])[:3]
            sent = sum(n["sentiment"] for n in news_by_sym.get(p["symbol"], []))
            p["news_sentiment"] = sent
            if sent < 0 and (p.get("side") or "BUY") == "BUY":
                p["caution"] = "Negative news today: check the headlines before buying."
        try:
            want = [p["symbol"] for p in self.swing] + [p["symbol"] for p in self.intraday if not p.get("watch")]
            funds = self.fund.get(want)
        except Exception as e:  # noqa: BLE001
            log.warning("fundamentals failed: %s", e)
            funds = {}
        soon = (now + dt.timedelta(days=12)).date().isoformat()
        for p in self.swing + self.intraday:
            f = funds.get(p["symbol"])
            if not f:
                continue
            p["fundamentals"] = f
            if p in self.swing:
                p["score"] = round(0.85 * p["score"] + 0.15 * f["quality"], 1)
                rd = f.get("results_date")
                if rd and now.date().isoformat() <= rd <= soon:
                    p["caution"] = (f"Results due {rd}: the trade could be held through results, which can "
                                    "gap the price past the stop. Consider skipping or using half size.")
                    p["results_soon"] = True
                if f["quality"] < 35:
                    p["caution"] = "Weak fundamentals (" + ", ".join(f["flags"]) + "): consider half size."
        self.swing.sort(key=lambda x: (x.get("watch", False), x.get("results_soon", False), -x["score"]))
        mkt = self.market_snapshot(now)
        if self.holiday:
            mkt["status"] = "Closed (holiday)"
        if mkt["regime"] == "Bearish":
            for p in self.swing:
                p["caution"] = "Weak market breadth: consider half size."
        for slot, at in (("0900", dt.time(9, 0)), ("0930", dt.time(9, 30))):
            key = f"{now.date()}-{slot}"
            if now.time() >= at and key not in self.briefs and now.weekday() < 5 and not self.holiday \
                    and now.time() < dt.time(11, 0):
                self.briefs[key] = self.make_brief(slot, now, mkt)
                self.briefs = dict(sorted(self.briefs.items())[-20:])
        doc = {
            "updated_at": now.isoformat(), "provider": self.provider.name,
            "token_error": self.provider.token_error, "market": mkt,
            "swing": self.swing, "intraday": self.intraday, "intraday_note": note,
            "backtest": self.bt_overall, "intraday_stats": INTRA_STATS, "news": self.news[:80], "disclaimer": DISCLAIMER,
        }
        self.pub.write({"live.json": doc, "briefs.json": self.briefs, "fundamentals.json": self.fund.cache})
        log.info("Published: %d swing, %d intraday, %d news, %s", len(self.swing), len(self.intraday),
                 len(self.news), mkt["status"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", help="HH:MM IST to stop looping")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    a = ap.parse_args()
    if a.until and now_ist().time() >= t_ist(a.until):
        log.info("Window already over (a backup start that wasn't needed); exiting.")
        return
    eng = Engine()
    if a.once or not a.until:
        eng.update(now_ist(), force_bars=True)
        return
    stop_at = t_ist(a.until)
    # GitHub kills jobs after 350 minutes; stop cleanly before that so the next queued run takes over
    deadline = time.time() + 335 * 60
    while True:
        now = now_ist()
        if now.time() >= stop_at or time.time() > deadline:
            break
        try:
            eng.update(now)
        except Exception:  # noqa: BLE001
            log.error("update failed:\n%s", traceback.format_exc())
        # outside market hours there's nothing to watch tick-by-tick
        pause = a.interval if OPEN <= now.time() <= CLOSE else 300
        if now.time() < dt.time(9, 30):
            # wake exactly for the 9:00 and 9:30 briefs
            for t in (dt.time(9, 0, 5), dt.time(9, 15, 5), dt.time(9, 30, 5)):
                target = now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
                if target > now:
                    pause = min(pause, (target - now).total_seconds())
                    break
        if now.time() > CLOSE or eng.holiday:
            break
        time.sleep(max(pause, 5))
    eng.update(now_ist())     # final post-close snapshot
    shutil.rmtree(os.path.join(OUT, "__pycache__"), ignore_errors=True)


if __name__ == "__main__":
    main()
