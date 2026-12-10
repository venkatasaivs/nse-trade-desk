"""Market news from several public RSS feeds, with simple headline sentiment and stock tagging."""
import calendar
import datetime as dt
import logging
import re
from urllib.parse import quote_plus

import feedparser
import requests

log = logging.getLogger(__name__)

FEEDS = {
    "Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "ET Stocks": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Moneycontrol": "https://www.moneycontrol.com/rss/marketreports.xml",
    "Moneycontrol Business": "https://www.moneycontrol.com/rss/business.xml",
    "Livemint": "https://www.livemint.com/rss/markets",
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
    "Google News": "https://news.google.com/rss/search?q=" + quote_plus("NSE stock market India when:1d")
                   + "&hl=en-IN&gl=IN&ceid=IN:en",
}

POS = ["surge", "jump", "rall", "soar", "gain", "rise", "record high", "upgrade", "beat", "strong", "profit up",
       "order win", "bags order", "wins order", "buy rating", "outperform", "bullish", "approval", "acquire",
       "dividend", "bonus", "buyback", "expansion", "52-week high", "top gainer", "boost", "climb"]
NEG = ["fall", "drop", "slump", "plunge", "crash", "tumble", "decline", "downgrade", "miss", "weak", "loss",
       "probe", "penalty", "fraud", "raid", "sell rating", "underperform", "bearish", "resign", "default",
       "52-week low", "top loser", "slip", "cut", "concern", "ban", "sebi order"]

UA = {"User-Agent": "Mozilla/5.0 (compatible; MarketDashboard/1.0)"}


def sentiment(text):
    t = text.lower()
    s = sum(1 for w in POS if w in t) - sum(1 for w in NEG if w in t)
    return 1 if s > 0 else (-1 if s < 0 else 0)


def _ts(e):
    for k in ("published_parsed", "updated_parsed"):
        if e.get(k):
            return calendar.timegm(e[k])
    return None


def fetch_news(symbols, names=None, max_age_h=30):
    names = names or {}
    items, seen = [], set()
    cutoff = dt.datetime.now(dt.timezone.utc).timestamp() - max_age_h * 3600
    for src, url in FEEDS.items():
        try:
            r = requests.get(url, headers=UA, timeout=15)
            feed = feedparser.parse(r.content)
        except Exception as e:  # noqa: BLE001
            log.warning("News %s failed: %s", src, e)
            continue
        for e in feed.entries[:60]:
            title = re.sub(r"\s+", " ", e.get("title", "")).strip()
            key = title.lower()[:80]
            if not title or key in seen:
                continue
            ts = _ts(e)
            if ts and ts < cutoff:
                continue
            seen.add(key)
            items.append({"title": title, "link": e.get("link"), "source": src, "ts": ts,
                          "sentiment": sentiment(title)})
    tag_items(items, symbols, names)
    items.sort(key=lambda x: -(x["ts"] or 0))
    return items[:150]

def tag_items(items, symbols, names):
    # tag stocks mentioned in headlines: short company name (case-insensitive) or symbol (exact case)
    stop = re.compile(r"\b(limited|ltd\.?|india|industries|corporation|company|the|of|and)\b", re.I)
    pats = []
    for s in symbols:
        nm = re.sub(r"[^A-Za-z0-9& ]", " ", stop.sub(" ", names.get(s, "")))
        nm = re.sub(r"\s+", " ", nm).strip()
        nm = " ".join(nm.split()[:2])
        name_re = re.compile(r"\b" + re.escape(nm) + r"\b", re.I) if len(nm) >= 4 else None
        sym_re = re.compile(r"\b" + re.escape(s) + r"\b") if len(s) >= 4 else None
        pats.append((s, name_re, sym_re))
    for it in items:
        it["symbols"] = [s for s, a, b in pats
                         if (a and a.search(it["title"])) or (b and b.search(it["title"]))][:4]
