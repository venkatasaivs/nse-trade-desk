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


def swing_tiers(d, rs):
    """Returns (strong, standard) boolean Series.
    strong:   RSI(2) < 5 and relative strength in the top 20%   (backtest ~+1.0%/trade, PF ~1.7)
    standard: RSI(2) < 10 and relative strength in the top 30%, not strong (~+0.35%/trade, PF ~1.2)
    Looser versions (RSI(2) < 15 or < 25) tested at break-even or worse, so they are not used."""
    r = rs.reindex(d.index).fillna(0)
    base = (d["val20"] >= MIN_TURNOVER) & (d["close"] > d["sma200"]) & (d["ema50"] > d["ema200"])
    strong = base & (d["rsi2"] < 5) & (r >= RS_MIN)
    standard = base & (d["rsi2"] < 10) & (r >= 0.7) & ~strong
    return strong, standard


def swing_flags(d, rs):
    a, b = swing_tiers(d, rs)
    return a | b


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
        ta, tb = swing_tiers(d, rs[sym])
        sig, strong = (ta | tb).to_numpy(), ta.to_numpy()
        res, i, n = [], 200, len(d) - 1
        while i < n:
            if sig[i]:
                r = simulate(d, i)
                if r is not None:
                    res.append(r)
                    trades.append((d.index[i], r[0], r[1], bool(strong[i])))
                    i += r[1] + 1
                    continue
            i += 1
        if res:
            rets = [x[0] for x in res]
            per[sym] = {"n": len(rets), "win": float(np.mean([x > 0 for x in rets])),
                        "avg_ret": float(np.mean(rets)) * 100}
    if not trades:
        return {"all": {"trades": 0}}, per
    def tier_stats(rows):
        v = np.array([x[1] for x in rows])
        if not len(v):
            return {"trades": 0}
        return {"trades": int(len(v)), "win_rate": round(float((v > 0).mean()) * 100, 1),
                "avg_ret": round(float(v.mean()) * 100, 2),
                "profit_factor": round(float(v[v > 0].sum() / -v[v < 0].sum()), 2) if (v < 0).any() else None}
    t = np.array([x[1] for x in trades])
    years = {}
    for dte, r, _, _ in trades:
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
        "cost_pct": COST * 100},
        "Strong": tier_stats([x for x in trades if x[3]]),
        "Standard": tier_stats([x for x in trades if not x[3]])}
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
        last = d.iloc[-1]
        ta, tb = swing_tiers(d, rs)
        strong = bool(ta.iat[-1])
        days_ago = 0
        if not strong:
            # a strong signal from the last 3 sessions that hasn't bounced or hit its stop is still valid
            # (backtest of entering 1-3 days late: ~+0.6%/trade, PF ~1.5)
            n = len(d)
            for k in range(n - 2, n - 5, -1):
                if k < 1 or not ta.iat[k]:
                    continue
                stop_k = d["close"].iat[k] - STOP_ATR * d["atr"].iat[k]
                later = d.iloc[k + 1:]
                if (later["close"] <= later["sma5"]).all() and (later["low"] > stop_k).all():
                    strong, days_ago = True, n - 1 - k
                break
        triggered = strong or bool(tb.iat[-1])
        near = (not triggered and last["rsi2"] < 15 and last["close"] > last["sma200"] and
                last["ema50"] > last["ema200"] and last["val20"] >= MIN_TURNOVER)
        if not (triggered or near):
            continue
        price = float(last["close"])
        a = float(last["atr"])
        stop = price - STOP_ATR * a
        t1 = max(float(last["sma5"]), price + 0.5 * a)
        t2 = max(float(last["hh10"]), t1 + 0.5 * a)
        hist = per_stock.get(sym, {"n": 0, "win": 0.6, "avg_ret": 0.0})
        w = hist["n"] / (hist["n"] + 6)
        atr_pct = a / price * 100
        drop5 = (price / float(d["close"].iat[-6]) - 1) * 100 if len(d) > 6 else 0
        score = (40 * rs_rank.get(sym, 0) + 25 * max(1 - last["rsi2"] / 15, 0) + (15 if strong else 0) +
                 20 * max(min(0.5 + w * hist["avg_ret"] / 4, 1), 0) + 15 * (1 if atr_pct < 3.5 else 0.5))
        why = [f"Market leader: stronger than {rs_rank.get(sym, 0)*100:.0f}% of Nifty 500 stocks over 1-3 months "
               f"(3-month return {last['ret63']*100:+.1f}%)",
               f"Sharp short-term dip: RSI(2) {last['rsi2']:.1f}, {drop5:+.1f}% over 5 sessions",
               f"Long-term uptrend intact: above its 200-day average ({last['sma200']:.2f})",
               "Leaders that dip like this have tended to bounce within days"]
        if days_ago:
            why.insert(0, f"Strong signal fired {days_ago} session(s) ago and is still valid: no bounce yet, stop not hit")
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
            "hist": hist, "why": why, "watch": not triggered,
            "tier": "Strong" if strong else ("Standard" if triggered else "Watch"),
            "signal_age": days_ago,
            "size": 1.0 if strong else 0.5,
            "plan": ("Watchlist only: not a buy yet. It becomes a buy if it dips further and RSI(2) falls "
                     "below 5." if not triggered else
                     "Buy in the last 30 minutes of the day or at the next open. Main exit: the first day it "
                     f"closes above its 5-day average (about {t1:.2f} today; this level moves daily). "
                     "Exit at the stop-loss if hit, or after 10 trading days whatever happens."),
        })
    picks.sort(key=lambda x: (x["watch"], x["tier"] != "Strong", -x["score"]))
    # diversify: at most 2 buy signals per sector (extras go to the watchlist)
    per_sector = {}
    for p in picks:
        if p["watch"]:
            continue
        k = p["sector"] or p["symbol"]
        per_sector[k] = per_sector.get(k, 0) + 1
        if per_sector[k] > 2:
            p["watch"], p["tier"] = True, "Watch"
            p["plan"] = "Sector limit: already 2 picks from this sector today. Watchlist only."
    picks.sort(key=lambda x: (x["watch"], x["tier"] != "Strong", -x["score"]))
    return picks


# ------------------------------------------------------------- intraday rules
# "Failed gap": a liquid stock opens with a gap of more than 2% and by 10:15-11:00 has traded back
# through its opening price (by 0.5%) and VWAP. Trade against the gap, stop beyond the day's
# extreme, exit at 3:15 PM. Tested on 5-minute data for Nifty 500 (Sep-Dec 2026, 919 trades):
# 54% winners, +0.17% per trade after 0.07% costs, profit factor 1.31, 71% of weeks positive.
# (Opening-range breakouts were also tested and lost money after costs, so they are not used.)
GAP_MIN = 2.0
INTRA_STATS = {"trades": 919, "win_rate": 54.0, "avg_ret": 0.17, "profit_factor": 1.31,
               "positive_weeks": 71, "period": "Sep-Dec 2026 (60 trading days)", "cost_pct": 0.07}


def gap_candidates(daily_ind, quotes):
    out = []
    for sym, q in quotes.items():
        d = daily_ind.get(sym)
        if d is None or d["val20"].iat[-1] < 20e7 or not q.get("open"):
            continue
        gap = (q["open"] / d["close"].iat[-1] - 1) * 100
        if abs(gap) >= GAP_MIN:
            out.append(sym)
    return out


def intraday_picks(bars, daily_ind, quotes, sectors, now):
    """bars: today's 5-minute candles for stocks that gapped 2%+."""
    picks = []
    t = now.hour * 60 + now.minute
    in_window = 10 * 60 + 15 <= t <= 11 * 60 + 5
    for sym, b in bars.items():
        d = daily_ind.get(sym)
        if d is None or len(b) < 3:
            continue
        b = b[[ts.date() == now.date() for ts in b.index]]
        if len(b) < 3:
            continue
        pdc = float(d["close"].iat[-1])
        q = quotes.get(sym) or {}
        ltp = float(q.get("ltp") or b["close"].iat[-1])
        day_open = float(b["open"].iat[0])
        hi, lo = max(float(b["high"].max()), ltp), min(float(b["low"].min()), ltp)
        vw = float(vwap(b).iat[-1])
        gap = (day_open / pdc - 1) * 100
        from_open = (ltp / day_open - 1) * 100
        side = None
        if gap >= GAP_MIN and from_open <= -0.5 and ltp < vw:
            side = "SELL"
        elif gap <= -GAP_MIN and from_open >= 0.5 and ltp > vw:
            side = "BUY"
        watch = not (side and in_window)
        if not side:
            side = "SELL" if gap > 0 else "BUY"
        if side == "SELL":
            stop = hi * 1.001
            risk = stop - ltp
            target = min(pdc, ltp - 0.5 * risk)
        else:
            stop = lo * 0.999
            risk = ltp - stop
            target = max(pdc, ltp + 0.5 * risk)
        if risk <= 0:
            continue
        risk_pct = risk / ltp * 100
        score = 40 * min(abs(gap) / 5, 1) + 30 * min(abs(from_open) / 2, 1) + 30 * (1 if risk_pct < 2 else 0.5)
        why = [f"Opened {gap:+.2f}% vs yesterday's close ({pdc:.2f})",
               f"Now {from_open:+.2f}% from the open ({day_open:.2f}) and {'above' if ltp > vw else 'below'} "
               f"VWAP ({vw:.2f})" + (": not reversed enough yet" if watch else ": the gap is failing"),
               "Failed gaps tend to keep moving toward the previous close"]
        picks.append({
            "symbol": sym, "sector": sectors.get(sym, ""), "side": side, "price": round(ltp, 2),
            "entry": round(ltp, 2), "stop": round(stop, 2), "target1": round(target, 2),
            "target2": round(target, 2), "risk_pct": round(risk_pct, 2), "gap_pct": round(gap, 2),
            "change_pct": round((ltp / pdc - 1) * 100, 2), "from_open": round(from_open, 2),
            "vwap": round(vw, 2), "score": round(score, 1), "watch": watch,
            "risk": "Low" if risk_pct < 1.2 else ("Medium" if risk_pct < 2.5 else "High"),
            "why": why,
            "plan": ("Gap watchlist: not a trade yet. It becomes one if, between 10:15 and 11:00 AM, the price "
                     "moves 0.5% back through the open and crosses VWAP." if watch else
                     "Enter now. Book half at the gap-fill target (yesterday's close) if it gets there, exit the "
                     "rest at 3:15 PM, or exit at the stop-loss (the day's extreme)."),
        })
    picks.sort(key=lambda x: (x["watch"], -x["score"]))
    return picks


def rs_ranks(daily_ind):
    """Latest relative-strength percentile per stock (same formula as the backtest)."""
    vals = {s: d["ret63"].iat[-1] * 0.6 + d["ret21"].iat[-1] * 0.4 for s, d in daily_ind.items()
            if len(d) > 70 and not math.isnan(d["ret63"].iat[-1])}
    return pd.Series(vals).rank(pct=True).to_dict() if vals else {}
