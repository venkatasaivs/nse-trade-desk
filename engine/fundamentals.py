"""Fundamentals for shortlisted stocks (free, via Yahoo Finance), cached for a day.

Gives P/E, P/B, ROE, debt/equity, profit and revenue growth, margins, market cap, and the next
results date, plus a 0-100 quality score and plain-English flags.
"""
import datetime as dt
import logging
import time

log = logging.getLogger(__name__)
FIELDS = {"trailingPE": "pe", "forwardPE": "fwd_pe", "priceToBook": "pb", "returnOnEquity": "roe",
          "debtToEquity": "de", "earningsGrowth": "eps_growth", "revenueGrowth": "rev_growth",
          "profitMargins": "margin", "marketCap": "mcap", "dividendYield": "div_yield"}


def _fetch(sym):
    import yfinance as yf
    t = yf.Ticker(f"{sym}.NS")
    info = t.info or {}
    out = {v: info.get(k) for k, v in FIELDS.items()}
    if out.get("mcap"):
        out["mcap_cr"] = round(out.pop("mcap") / 1e7)
    else:
        out.pop("mcap", None)
    nxt = None
    for k in ("earningsTimestamp", "earningsTimestampStart"):
        ts = info.get(k)
        if ts and ts > time.time() - 86400:
            nxt = dt.datetime.utcfromtimestamp(ts).date().isoformat()
            break
    if not nxt:
        try:
            cal = t.calendar or {}
            ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
            if ed:
                d0 = ed[0] if isinstance(ed, (list, tuple)) else ed
                if d0 >= dt.date.today():
                    nxt = d0.isoformat()
        except Exception:  # noqa: BLE001
            pass
    out["results_date"] = nxt
    return out


def quality(f):
    """0-100 score and flags. Missing data counts as neutral."""
    score, flags = 50.0, []
    pe, roe, de, g, rg = f.get("pe"), f.get("roe"), f.get("de"), f.get("eps_growth"), f.get("rev_growth")
    if pe is None and f.get("margin") is not None and f["margin"] < 0:
        score -= 20; flags.append("Loss-making")
    elif pe is not None:
        if pe > 80:
            score -= 10; flags.append(f"Expensive (P/E {pe:.0f})")
        elif pe < 25:
            score += 5
    if roe is not None:
        if roe >= 0.18:
            score += 15; flags.append(f"High ROE {roe*100:.0f}%")
        elif roe < 0.08:
            score -= 10; flags.append(f"Low ROE {roe*100:.0f}%")
    if de is not None:          # Yahoo reports D/E in percent
        if de > 150:
            score -= 15; flags.append(f"High debt (D/E {de/100:.1f})")
        elif de < 50:
            score += 5
    if g is not None:
        if g >= 0.15:
            score += 15; flags.append(f"Profit growth {g*100:+.0f}%")
        elif g < 0:
            score -= 10; flags.append(f"Profit falling {g*100:+.0f}%")
    if rg is not None and rg >= 0.15:
        score += 5
    return max(0, min(100, round(score))), flags


class Fundamentals:
    def __init__(self, cache):
        self.cache = cache or {}

    def get(self, symbols, max_new=40):
        today = dt.date.today().isoformat()
        fetched = 0
        for s in symbols:
            c = self.cache.get(s)
            if c and c.get("asof") == today:
                continue
            if fetched >= max_new:
                break
            try:
                f = _fetch(s)
                f["quality"], f["flags"] = quality(f)
                f["asof"] = today
                self.cache[s] = f
            except Exception as e:  # noqa: BLE001
                log.warning("fundamentals %s: %s", s, e)
            fetched += 1
            time.sleep(0.3)
        return {s: self.cache[s] for s in symbols if s in self.cache}
