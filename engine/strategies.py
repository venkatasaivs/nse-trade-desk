"""Swing (delivery, 2-10 days) and intraday setups, plus a daily walk-forward backtest."""
import math

import numpy as np
import pandas as pd

from indicators import add_daily, ema, rsi, vwap

MIN_TURNOVER = 10e7      # ₹10 crore average daily traded value: keeps picks liquid
SWING_HOLD_DAYS = 10


# ---------------------------------------------------------------- swing rules
def swing_flags(d):
    """Vectorised setup detection on an indicator frame. Returns (breakout, pullback) boolean Series."""
    c = d["close"]
    rng = (d["high"] - d["low"]).replace(0, np.nan)
    upper_close = ((c - d["low"]) / rng).fillna(0.5) >= 0.6
    liquid = d["val20"] >= MIN_TURNOVER
    uptrend = (d["ema50"] > d["ema200"]) & (c > d["ema50"])
    breakout = (liquid & uptrend & (c > d["hh20"]) & d["rsi"].between(55, 76) &
                (d["volume"] >= 1.5 * d["vol20"]) & (d["adx"] >= 18) & upper_close &
                (c - d["ema20"] <= 2.5 * d["atr"]))
    pullback = (liquid & (d["ema20"] > d["ema50"]) & (d["ema50"] > d["ema200"]) &
                (d["low"] <= d["ema20"] * 1.01) & (c > d["ema20"]) & (c > d["open"]) &
                d["rsi"].between(42, 62) & (d["ret63"] > 0) & (d["macdh"] > d["macdh"].shift()))
    return breakout, pullback


def swing_levels(close, atr_v, ll10):
    """Stop below recent swing low, bounded to 1-2.5 ATR. Targets at 1.5R and 3R."""
    stop = min(ll10 * 0.995, close - atr_v)
    risk = min(max(close - stop, 1.0 * atr_v), 2.5 * atr_v)
    stop = close - risk
    return stop, close + 1.5 * risk, close + 3.0 * risk, risk


def simulate(d, i, stop, t1, t2):
    """Enter next day's open; 50% off at T1 then stop to cost; rest at T2 or close of day 10.
    Returns R-multiple of the trade."""
    n = len(d)
    if i + 1 >= n:
        return None
    entry = d["open"].iat[i + 1]
    risk = entry - stop
    if risk <= 0 or entry >= t1:
        return None
    half_done, sl, realised = False, stop, 0.0
    last = min(i + SWING_HOLD_DAYS, n - 1)
    for j in range(i + 1, last + 1):
        o, h, lo = d["open"].iat[j], d["high"].iat[j], d["low"].iat[j]
        if lo <= sl:
            px = min(o, sl) if j > i + 1 else sl
            part = 0.5 if half_done else 1.0
            return realised + part * (px - entry) / risk
        if not half_done and h >= t1:
            realised += 0.5 * (t1 - entry) / risk
            half_done, sl = True, entry
        if h >= t2:
            return realised + (0.5 if half_done else 1.0) * (t2 - entry) / risk
    part = 0.5 if half_done else 1.0
    return realised + part * (d["close"].iat[last] - entry) / risk


def backtest(daily_ind):
    """Run the swing rules over the history of every stock. Returns (overall stats, per-stock stats)."""
    trades, per = [], {}
    for sym, d in daily_ind.items():
        if len(d) < 230:
            continue
        b, p = swing_flags(d)
        sig = (b | p).to_numpy()
        res = []
        i, n = 200, len(d) - 1
        while i < n:
            if sig[i]:
                stop, t1, t2, _ = swing_levels(d["close"].iat[i], d["atr"].iat[i], d["ll10"].iat[i])
                r = simulate(d, i, stop, t1, t2)
                if r is not None:
                    kind = "Breakout" if b.iat[i] else "Pullback"
                    res.append(r)
                    trades.append((kind, r))
                    i += 3      # don't stack overlapping trades
                    continue
            i += 1
        if res:
            per[sym] = {"n": len(res), "win": float(np.mean([r > 0 for r in res])),
                        "avg_r": float(np.mean(res))}

    def stats(rs):
        rs = np.array(rs)
        if not len(rs):
            return {"trades": 0}
        gains, losses = rs[rs > 0].sum(), -rs[rs < 0].sum()
        return {"trades": int(len(rs)), "win_rate": round(float((rs > 0).mean()) * 100, 1),
                "avg_r": round(float(rs.mean()), 2),
                "profit_factor": round(float(gains / losses), 2) if losses else None}

    overall = {"all": stats([r for _, r in trades]),
               "Breakout": stats([r for k, r in trades if k == "Breakout"]),
               "Pullback": stats([r for k, r in trades if k == "Pullback"])}
    return overall, per


def with_live_bar(d, q, session_frac):
    """Append/replace today's bar using a live quote so swing rules see today's action.
    Volume is scaled up to a full-day estimate."""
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
        if len(d) < 210:
            continue
        if live:
            d = with_live_bar(d, quotes.get(sym), session_frac)
        b, p = swing_flags(d)
        if not (b.iat[-1] or p.iat[-1]):
            continue
        last = d.iloc[-1]
        price = float(last["close"])
        stop, t1, t2, risk = swing_levels(price, last["atr"], last["ll10"])
        hist = per_stock.get(sym, {"n": 0, "win": 0.5, "avg_r": 0.0})
        # shrink each stock's own history towards neutral when it has few trades
        w = hist["n"] / (hist["n"] + 8)
        edge = w * hist["avg_r"]
        volr = float(last["volume"] / last["vol20"]) if last["vol20"] else 1.0
        score = (35 * rs_rank.get(sym, 0.5) + 15 * min(volr / 3, 1) + 10 * min(last["adx"] / 40, 1) +
                 20 * (1 if b.iat[-1] else 0.8) + 20 * max(min(0.5 + edge, 1), 0))
        setup = "Breakout" if b.iat[-1] else "Pullback"
        atr_pct = float(last["atr"] / price * 100)
        why = []
        if setup == "Breakout":
            why.append(f"Closed above its 20-day high ({last['hh20']:.2f}) on {volr:.1f}x average volume")
        else:
            why.append("Pulled back to the 20-day average in an uptrend and bounced")
        why.append(f"RSI {last['rsi']:.0f}, ADX {last['adx']:.0f}, 3-month return {last['ret63']*100:+.1f}%")
        why.append(f"Price above 50 and 200-day averages ({last['ema50']:.2f} / {last['ema200']:.2f})")
        if hist["n"]:
            why.append(f"This setup on this stock: {hist['n']} past trades, {hist['win']*100:.0f}% wins, "
                       f"avg {hist['avg_r']:+.2f}R")
        picks.append({
            "symbol": sym, "sector": sectors.get(sym, ""), "setup": setup, "price": round(price, 2),
            "entry": round(price, 2),
            "buy_zone": [round(price - 0.3 * last["atr"], 2), round(price + 0.2 * last["atr"], 2)],
            "stop": round(stop, 2), "target1": round(t1, 2), "target2": round(t2, 2),
            "risk_pct": round(risk / price * 100, 2), "atr_pct": round(atr_pct, 2),
            "risk": risk_label(atr_pct), "score": round(score, 1), "hold": "2-10 days",
            "turnover_cr": round(float(last["val20"]) / 1e7, 1),
            "rsi": round(float(last["rsi"]), 1), "vol_ratio": round(volr, 2),
            "hist": hist, "why": why,
            "plan": "Book 50% at Target 1 and move the stop to your buy price. Exit the rest at Target 2, "
                    "on a close below the stop, or after 10 trading days.",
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
    vals = {s: d["ret63"].iat[-1] * 0.6 + d["ret21"].iat[-1] * 0.4 for s, d in daily_ind.items()
            if len(d) > 70 and not math.isnan(d["ret63"].iat[-1])}
    if not vals:
        return {}
    ser = pd.Series(vals).rank(pct=True)
    return ser.to_dict()
