import numpy as np
import pandas as pd


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def atr(df, n=14):
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def macd_hist(s):
    m = ema(s, 12) - ema(s, 26)
    return m - ema(m, 9)


def adx(df, n=14):
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0)
    minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(plus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(minus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean().fillna(0)


def vwap(df):
    tp = (df["high"] + df["low"] + df["close"]) / 3
    v = df["volume"].replace(0, np.nan).fillna(1)
    return (tp * v).cumsum() / v.cumsum()


def add_daily(df):
    df = df.copy()
    c = df["close"]
    df["ema20"], df["ema50"], df["ema200"] = ema(c, 20), ema(c, 50), ema(c, 200)
    df["rsi"] = rsi(c)
    df["atr"] = atr(df)
    df["macdh"] = macd_hist(c)
    df["adx"] = adx(df)
    df["hh20"] = df["high"].rolling(20).max().shift(1)   # prior 20-day high (breakout level)
    df["ll10"] = df["low"].rolling(10).min()
    df["vol20"] = df["volume"].rolling(20).mean().shift(1)
    df["val20"] = (df["close"] * df["volume"]).rolling(20).mean()
    df["ret63"] = c.pct_change(63)
    df["ret21"] = c.pct_change(21)
    df["rsi2"] = rsi(c, 2)
    df["sma5"] = c.rolling(5).mean()
    df["sma200"] = c.rolling(200).mean()
    df["hh10"] = df["high"].rolling(10).max()
    return df
