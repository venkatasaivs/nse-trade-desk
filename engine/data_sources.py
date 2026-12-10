"""Market data providers.

UpstoxProvider uses the Upstox Analytics Token (read-only, valid 1 year, no daily login).
YahooProvider is the free fallback (slightly delayed) used when no token is configured
or when Upstox fails.

Every provider returns:
  daily(symbols)    -> {sym: DataFrame[open, high, low, close, volume] indexed by date}
  intraday(symbols) -> {sym: DataFrame of today's 5-minute bars indexed by IST timestamp}
  quotes(symbols)   -> {sym: {"ltp", "open", "high", "low", "volume"}}
  indices()         -> {"NIFTY 50": {...}, "NIFTY BANK": {...}, "INDIA VIX": {...}}
"""
import datetime as dt
import gzip
import io
import json
import logging
import time
from urllib.parse import quote as urlquote

import pandas as pd
import requests

log = logging.getLogger(__name__)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def now_ist():
    return dt.datetime.now(IST)


def _frame(rows):
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume", "oi"])
    df["ts"] = pd.to_datetime(df["ts"])
    df = df.drop(columns=["oi"]).set_index("ts").sort_index()
    return df.astype(float)


class UpstoxProvider:
    name = "Upstox (live)"
    BASE = "https://api.upstox.com"
    INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
    INDEX_KEYS = {"NIFTY 50": "NSE_INDEX|Nifty 50", "NIFTY BANK": "NSE_INDEX|Nifty Bank",
                  "INDIA VIX": "NSE_INDEX|India VIX"}

    def __init__(self, token):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})
        self._keys = None
        self._last = 0.0

    # Upstox limits: 50/s, 500/min, 2000/30min. Stay well under.
    def _get(self, path, params=None, min_gap=0.13):
        wait = self._last + min_gap - time.time()
        if wait > 0:
            time.sleep(wait)
        for attempt in range(4):
            self._last = time.time()
            r = self.s.get(self.BASE + path, params=params, timeout=20)
            if r.status_code == 429:
                time.sleep(2 + attempt * 3)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    def keys(self):
        if self._keys is None:
            raw = requests.get(self.INSTRUMENTS, timeout=60).content
            data = json.load(io.BytesIO(gzip.decompress(raw)))
            self._keys = {d["trading_symbol"]: d["instrument_key"] for d in data
                          if d.get("segment") == "NSE_EQ" and d.get("instrument_type") == "EQ"}
            log.info("Upstox instruments loaded: %d equities", len(self._keys))
        return self._keys

    def check(self):
        self._get("/v3/market-quote/ltp", {"instrument_key": self.INDEX_KEYS["NIFTY 50"]})
        return True

    def daily(self, symbols, days=2200):
        keys, out = self.keys(), {}
        to_d = now_ist().date()
        fr_d = to_d - dt.timedelta(days=days)
        for sym in symbols:
            k = keys.get(sym)
            if not k:
                continue
            try:
                j = self._get(f"/v3/historical-candle/{urlquote(k, safe='')}/days/1/{to_d}/{fr_d}")
                rows = j.get("data", {}).get("candles", [])
                if rows:
                    df = _frame(rows)
                    df.index = df.index.tz_localize(None).normalize()
                    out[sym] = df
            except Exception as e:  # noqa: BLE001
                log.warning("Upstox daily %s: %s", sym, e)
        return out

    def intraday(self, symbols, minutes=5):
        keys, out = self.keys(), {}
        for sym in symbols:
            k = keys.get(sym)
            if not k:
                continue
            try:
                j = self._get(f"/v3/historical-candle/intraday/{urlquote(k, safe='')}/minutes/{minutes}")
                rows = j.get("data", {}).get("candles", [])
                if rows:
                    out[sym] = _frame(rows)
            except Exception as e:  # noqa: BLE001
                log.warning("Upstox intraday %s: %s", sym, e)
        return out

    def _ohlc(self, key_by_name):
        out, items = {}, list(key_by_name.items())
        for i in range(0, len(items), 450):
            chunk = dict(items[i:i + 450])
            rev = {v: n for n, v in chunk.items()}
            j = self._get("/v3/market-quote/ohlc",
                          {"instrument_key": ",".join(chunk.values()), "interval": "1d"})
            for _, q in (j.get("data") or {}).items():
                name = rev.get(q.get("instrument_token"))
                lo = q.get("live_ohlc") or {}
                if name and q.get("last_price"):
                    out[name] = {"ltp": q["last_price"], "open": lo.get("open"), "high": lo.get("high"),
                                 "low": lo.get("low"), "volume": lo.get("volume") or 0}
        return out

    def quotes(self, symbols):
        keys = self.keys()
        return self._ohlc({s: keys[s] for s in symbols if s in keys})

    def indices(self):
        return self._ohlc(self.INDEX_KEYS)


class YahooProvider:
    name = "Yahoo Finance (free, slightly delayed)"
    INDEX = {"NIFTY 50": "^NSEI", "NIFTY BANK": "^NSEBANK", "INDIA VIX": "^INDIAVIX"}

    @staticmethod
    def _t(sym):
        return f"{sym}.NS"

    def _download(self, tickers, **kw):
        import yfinance as yf
        data = yf.download(tickers, group_by="ticker", auto_adjust=False, threads=True,
                           progress=False, **kw)
        out = {}
        for t in tickers:
            try:
                df = data[t] if len(tickers) > 1 else data
                if isinstance(df.columns, pd.MultiIndex):
                    df = df.droplevel(0, axis=1)
                df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
                if len(df):
                    out[t] = df.astype(float)
            except Exception:  # noqa: BLE001
                pass
        return out

    def daily(self, symbols, days=2200):
        res = {}
        for i in range(0, len(symbols), 100):
            part = symbols[i:i + 100]
            got = self._download([self._t(s) for s in part], period="6y", interval="1d")
            for s in part:
                df = got.get(self._t(s))
                if df is not None:
                    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                    res[s] = df.iloc[-days:]
        return res

    def intraday(self, symbols, minutes=5):
        got = self._download([self._t(s) for s in symbols], period="1d", interval=f"{minutes}m")
        res = {}
        for s in symbols:
            df = got.get(self._t(s))
            if df is not None:
                idx = pd.to_datetime(df.index)
                df.index = idx.tz_convert(IST) if idx.tz is not None else idx.tz_localize(IST)
                res[s] = df
        return res

    def _q(self, mapping):
        got = self._download(list(mapping.values()), period="1d", interval="1m")
        out = {}
        for name, t in mapping.items():
            df = got.get(t)
            if df is not None and len(df):
                out[name] = {"ltp": float(df["close"].iloc[-1]), "open": float(df["open"].iloc[0]),
                             "high": float(df["high"].max()), "low": float(df["low"].min()),
                             "volume": float(df["volume"].sum())}
        return out

    def quotes(self, symbols):
        out = {}
        for i in range(0, len(symbols), 150):
            out.update(self._q({s: self._t(s) for s in symbols[i:i + 150]}))
        return out

    def indices(self):
        return self._q(self.INDEX)


class FailoverProvider:
    """Uses Upstox when a token is present and working; otherwise Yahoo. Falls back per call."""

    def __init__(self, token=None):
        self.yahoo = YahooProvider()
        self.primary = None
        if token:
            try:
                p = UpstoxProvider(token)
                p.check()
                self.primary = p
                log.info("Upstox token OK")
            except Exception as e:  # noqa: BLE001
                log.error("Upstox token not usable, falling back to Yahoo: %s", e)
        self.token_error = bool(token) and self.primary is None

    @property
    def name(self):
        return self.primary.name if self.primary else self.yahoo.name

    def _call(self, fn, *a, **kw):
        if self.primary:
            try:
                res = getattr(self.primary, fn)(*a, **kw)
                if res:
                    return res
            except Exception as e:  # noqa: BLE001
                log.warning("Upstox %s failed, using Yahoo: %s", fn, e)
        return getattr(self.yahoo, fn)(*a, **kw)

    def daily(self, symbols):
        return self._call("daily", symbols)

    def intraday(self, symbols):
        return self._call("intraday", symbols)

    def quotes(self, symbols):
        return self._call("quotes", symbols)

    def indices(self):
        return self._call("indices")
