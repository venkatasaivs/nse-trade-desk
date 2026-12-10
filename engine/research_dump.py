"""One-off: dump 5 years of daily candles for the universe so the strategy can be researched offline."""
import os
import subprocess

import pandas as pd
import yfinance as yf

from universe import load_universe

sectors, _ = load_universe()
syms = sorted(sectors)
frames = []
for i in range(0, len(syms), 100):
    part = [s + ".NS" for s in syms[i:i + 100]]
    d = yf.download(part, period="6y", interval="1d", group_by="ticker", auto_adjust=False, threads=True, progress=False)
    for t in part:
        try:
            x = d[t].rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
            x["symbol"] = t[:-3]
            frames.append(x)
        except Exception:
            pass
n = yf.download("^NSEI", period="6y", interval="1d", auto_adjust=False, progress=False)
if isinstance(n.columns, pd.MultiIndex):
    n.columns = n.columns.droplevel(1)
n = n.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
n["symbol"] = "NIFTY"
frames.append(n)
df = pd.concat(frames)
df.index.name = "date"
os.makedirs("/tmp/research", exist_ok=True)
df.to_csv("/tmp/research/daily.csv.gz")
pd.Series(sectors).to_csv("/tmp/research/sectors.csv")
print(df.shape)
