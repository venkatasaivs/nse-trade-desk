"""One-off: dump ~60 days of 5-minute candles for liquid stocks to research intraday rules."""
import os
import pandas as pd
import yfinance as yf
from universe import load_universe

sectors, _ = load_universe()
syms = sorted(sectors)
frames = []
for i in range(0, len(syms), 50):
    part = [s + ".NS" for s in syms[i:i + 50]]
    d = yf.download(part, period="60d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
    for t in part:
        try:
            x = d[t].rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
            x.index = pd.to_datetime(x.index).tz_convert("Asia/Kolkata")
            x["symbol"] = t[:-3]
            frames.append(x)
        except Exception:
            pass
df = pd.concat(frames)
df.index.name = "ts"
os.makedirs("/tmp/research", exist_ok=True)
df.to_csv("/tmp/research/intraday5m.csv.gz")
print(df.shape)
