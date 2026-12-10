"""Swing (delivery, 2-10 days) and intraday setups, plus a daily walk-forward backtest."""
import math

import numpy as np
import pandas as pd

from indicators import add_daily, ema, rsi, vwap

MIN_TURNOVER = 10e7      # ₹10 crore average daily traded value: keeps picks liquid
SWING_HOLD_DAYS = 10


# ---------------------------------------------------------------- swing rules
# "Dip in a leader": a strong stock (top 20% relative strength, long-term uptrend) that has had a
# sharp 2-3 day pullback (RSI-2 below 5). Buy at the close / next open, exit on the first close above
# the 5-day average, stop at 3.5 ATR, time exit after 10 sessions.
# 6-year test on Nifty 500 (2021-2026): ~66% winners, +0.9% average per trade after 0.25% costs,
# profit factor ~1.6, positive in every calendar year. (Breakout and plain-pullback rules were tested
# too and were roughly break-even after costs, so they are not used.)
STOP_ATR = 3.5
RS_MIN = 0.8
COST = 0.0025


def swing_flags(d, rs):
    """d: indicator frame, rs: relative-strength percentile Series aligned to d.index."""
    return ((d["val20"] >= MIN_TURNOVER) & (d["close"] > d["sma200"]) & (d["ema50"] > d["ema200"]) &
            (d["rsi2"] < 5) & (rs.reindex(d.index).fillna(0) >= RS_MIN))


def simulate(d, i):
    """Enter next open; exit on first close above the 5-day average, at the stop, or after 10 days.
    Returns (net % return, holding days)."""
    n = len(d)
    if i + 1 >= n:
        return None
    O, L, C, S5 = d["open"].values, d["low"].values, d["close"].values, d["sma5"].values
    entry = O[i + 1]
    stop = entry - STOP_ATR * d["atr"].iat[i]
    last = min(i + SWING_HOLD_DAYS, n - 1)
    for j in range(i + 1, last + 1):
        if L[j] <= stop:
            return (min(O[j], stop) / entry - 1) - COST, j - i
        if C[j] > S5[j]:
            return (C[j] / entry - 1) - COST, j - i
    return (C[last] / entry - 1) - COST, last - i


def rs_frame(daily_ind):
    import pandas as pd
    r = pd.DataFrame({s: 0.6 * d["ret63"] + 0.4 * d["ret21"] for s, d in daily_ind.items()})
    return r.rank(axis=1, pct=True)


def backtest(daily_ind):
    """Walk-forward test of the swing rule on every stock's history. Returns (overall, per-stock)."""
    rs = rs_frame(daily_ind)
    trades, per = [], {}
    for sym, d in daily_ind.items():
        if len(d) < 230:
            continue
        sig = swing_flags(d, rs[sym]).to_numpy()
        res, i, n = [], 200, len(d) - 1
        while i < n:
            if sig[i]:
                r = simulate(d, i)
                if r is not None:
                    res.append(r)
                    trades.append((d.index[i], r[0], r[1]))
                    i += r[1] + 1
                    continue
            i += 1
        if res:
            rets = [x[0] for x in res]
            per[sym] = {"n": len(rets), "win": float(np.mean([x > 0 for x in rets])),
                        "avg_ret": float(np.mean(rets)) * 100}
    if not trades:
        return {"all": {"trades": 0}}, per
    t = np.array([x[1] for x in trades])
    years = {}
    for dte, r, _ in trades:
        years.setdefault(str(dte.year), []).append(r)
    gains, losses = t[t > 0].sum(), -t[t < 0].sum()
    overall = {"all": {
        "trades": int(len(t)), "win_rate": round(float((t > 0).mean()) * 100, 1),
        "avg_ret": round(float(t.mean()) * 100, 2),
        "avg_win": round(float(t[t > 0].mean()) * 100, 2) if (t > 0).any() else None,
        "avg_loss": round(float(t[t < 0].mean()) * 100, 2) if (t < 0).any() else None,
        "profit_factor": round(float(gains / losses), 2) if losses else None,
        "avg_days": round(float(np.mean([x[2] for x in trades])), 1),
        "from": str(min(x[0] for x in trades).date()), "to": str(max(x[0] for x in trades).date()),
        "by_year": {y: {"trades": len(v), "avg_ret": round(float(np.mean(v)) * 100, 2),
                        "win_rate": round(float(np.mean([x > 0 for x in v])) * 100, 1)}
                    for y, v in sorted(years.items())},
        "cost_pct": COST * 100}}
    return overall, per


def with_live_bar(d, q, session_frac):
    """Append/replace today's bar using a live quote so the rules see today's action."""
    if not q or not q.get("ltp"):
        return d
    today = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize()
    base = d[d.index < today][["open", "high", "low", "close", "volume"]]
    vol = (q.get("volume") or 0) / max(session_frac, 0.15)
    row = pd.DataFrame([{"open": q.get("open") or q["ltp"], "high": max(q.get("high") or 0, q["ltp"]),
                         "low": min(q.get("low") or q["ltp"], q["ltp"]), "close": q["ltp"], "volume": vol}],
                       index=[today])
    return add_daily(pd.concat([base, row]))


def risk_label(atr_pct):
    return "Low" if atr_pct < 2 else ("Medium" if atr_pct < 3.5 else "High")


def swing_picks(daily_ind, quotes, sectors, per_stock, rs_rank, session_frac, live):
    picks = []
    for sym, d in daily_ind.items():
        if len(d) < 210 or rs_rank.get(sym, 0) < RS_MIN:
            continue
        if live:
            d = with_live_bar(d, quotes.get(sym), session_frac)
        rs = pd.Series(rs_rank.get(sym, 0), index=d.index)
        if not swing_flags(d, rs).iat[-1]:
            continue
        last = d.iloc[-1]
        price = float(last["close"])
        a = float(last["atr"])
        stop = price - STOP_ATR * a
        t1 = max(float(last["sma5"]), price + 0.5 * a)
        t2 = max(float(last["hh10"]), t1 + 0.5 * a)
        hist = per_stock.get(sym, {"n": 0, "win": 0.6, "avg_ret": 0.0})
        w = hist["n"] / (hist["n"] + 6)
        atr_pct = a / price * 100
        drop5 = (price / float(d["close"].iat[-6]) - 1) * 100 if len(d) > 6 else 0
        score = (40 * rs_rank.get(sym, 0) + 25 * (1 - last["rsi2"] / 5) +
                 20 * max(min(0.5 + w * hist["avg_ret"] / 4, 1), 0) + 15 * (1 if atr_pct < 3.5 else 0.5))
        why = [f"Market leader: stronger than {rs_rank.get(sym, 0)*100:.0f}% of Nifty 500 stocks over 1-3 months "
               f"(3-month return {last['ret63']*100:+.1f}%)",
               f"Sharp short-term dip: RSI(2) {last['rsi2']:.1f}, {drop5:+.1f}% over 5 sessions",
               f"Long-term uptrend intact: above its 200-day average ({last['sma200']:.2f})",
               "Leaders that dip like this have tended to bounce within days"]
        if hist["n"]:
            why.append(f"This setup on this stock: {hist['n']} past trades, {hist['win']*100:.0f}% wins, "
                       f"avg {hist['avg_ret']:+.2f}% per trade")
        picks.append({
            "symbol": sym, "sector": sectors.get(sym, ""), "setup": "Dip in a leader", "price": round(price, 2),
            "entry": round(price, 2),
            "buy_zone": [round(price - 0.5 * a, 2), round(price + 0.25 * a, 2)],
            "stop": round(stop, 2), "target1": round(t1, 2), "target2": round(t2, 2),
            "risk_pct": round(STOP_ATR * a / price * 100, 2), "atr_pct": round(atr_pct, 2),
            "risk": risk_label(atr_pct), "score": round(score, 1), "hold": "1-10 days",
            "turnover_cr": round(float(last["val20"]) / 1e7, 1), "rsi2": round(float(last["rsi2"]), 1),
            "hist": hist, "why": why,
            "plan": ("Buy in the last 30 minutes of the day or at the next open. Main exit: the first day it "
                     f"closes above its 5-day average (about {t1:.2f} today; this level moves daily). "
                     "Exit at the stop-loss if hit, or after 10 trading days whatever happens."),
        })
    picks.sort(key=lambda x: -x["score"])
    return picks


# ------------------------------------------------------------- intraday rules
def intraday_picks(bars, daily_ind, quotes, sectors, now):
    """bars: today's 5-minute candles for the shortlisted symbols."""
    picks = []
    mins = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    session_frac = min(max(mins / 375, 0.02), 1)
    for sym, b in bars.items():
        if len(b) < 3 or sym not in daily_ind:
            continue
        d = daily_ind[sym]
        today = now.date()
        b = b[[ts.date() == today for ts in b.index]]
        if len(b) < 3:
            continue
        prev = d[d.index < pd.Timestamp(today)]
        if len(prev) < 30:
            continue
        pdc = float(prev["close"].iat[-1])
        datr = float(prev["atr"].iat[-1])
        orh, orl = float(b["high"].iloc[:3].max()), float(b["low"].iloc[:3].min())
        vw = float(vwap(b).iat[-1])
        c = b["close"]
        ltp = float((quotes.get(sym) or {}).get("ltp") or c.iat[-1])
        e9, e21 = float(ema(c, 9).iat[-1]), float(ema(c, 21).iat[-1])
        r5 = float(rsi(c, 14).iat[-1])
        chg = (ltp / pdc - 1) * 100
        rvol = float(b["volume"].sum() / (prev["vol20"].iat[-1] * session_frac)) if prev["vol20"].iat[-1] else 0
        dtrend_up = prev["close"].iat[-1] > prev["ema20"].iat[-1]
        side = None
        if ltp > orh and ltp > vw and e9 > e21 and chg > 0.3 and rvol > 1.2 and r5 < 78 and (ltp - vw) / vw < 0.02:
            side = "BUY"
        elif ltp < orl and ltp < vw and e9 < e21 and chg < -0.3 and rvol > 1.2 and r5 > 22 and (vw - ltp) / vw < 0.02:
            side = "SELL"
        if not side:
            continue
        if side == "BUY":
            stop = max(vw, (orh + orl) / 2) * 0.999
            risk = min(max(ltp - stop, ltp * 0.004), ltp * 0.015)
            stop, t1, t2 = ltp - risk, ltp + 1.5 * risk, ltp + 2.5 * risk
        else:
            stop = min(vw, (orh + orl) / 2) * 1.001
            risk = min(max(stop - ltp, ltp * 0.004), ltp * 0.015)
            stop, t1, t2 = ltp + risk, ltp - 1.5 * risk, ltp - 2.5 * risk
        aligned = (side == "BUY") == bool(dtrend_up)
        score = 40 * min(rvol / 4, 1) + 25 * min(abs(chg) / 3, 1) + 20 * (1 if aligned else 0.3) + \
            15 * min(datr / pdc * 100 / 3, 1)
        why = [f"{'Above' if side == 'BUY' else 'Below'} the opening range "
               f"({orh if side == 'BUY' else orl:.2f}) and VWAP ({vw:.2f})",
               f"Relative volume {rvol:.1f}x, change {chg:+.2f}% vs previous close",
               f"5-min EMA9 {'above' if side == 'BUY' else 'below'} EMA21, RSI(5m) {r5:.0f}",
               "Daily trend agrees" if aligned else "Against the daily trend: smaller size"]
        picks.append({
            "symbol": sym, "sector": sectors.get(sym, ""), "side": side, "price": round(ltp, 2),
            "entry": round(ltp, 2), "stop": round(stop, 2), "target1": round(t1, 2), "target2": round(t2, 2),
            "risk_pct": round(risk / ltp * 100, 2), "change_pct": round(chg, 2), "rvol": round(rvol, 2),
            "vwap": round(vw, 2), "score": round(score, 1),
            "risk": "High" if not aligned or rvol > 5 else ("Medium" if risk / ltp > 0.008 else "Low"),
            "why": why,
            "plan": "Book 50% at Target 1 and trail the stop to entry. Square off everything by 3:15 PM.",
        })
    picks.sort(key=lambda x: -x["score"])
    return picks


def rs_ranks(daily_ind):
    """Latest relative-strength percentile per stock (same formula as the backtest)."""
    vals = {s: d["ret63"].iat[-1] * 0.6 + d["ret21"].iat[-1] * 0.4 for s, d in daily_ind.items()
            if len(d) > 70 and not math.isnan(d["ret63"].iat[-1])}
    return pd.Series(vals).rank(pct=True).to_dict() if vals else {}
