"""Stock universe: Nifty 500 constituents fetched live, with a built-in fallback list."""
import csv
import io
import logging

import requests

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

SOURCES = [
    "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
]

# Fallback: large and mid caps (symbol -> sector). Used only if the live list can't be fetched.
FALLBACK = {
    "RELIANCE": "Energy", "HDFCBANK": "Financials", "ICICIBANK": "Financials", "INFY": "IT",
    "TCS": "IT", "BHARTIARTL": "Telecom", "ITC": "FMCG", "LT": "Construction", "SBIN": "Financials",
    "AXISBANK": "Financials", "KOTAKBANK": "Financials", "HINDUNILVR": "FMCG", "BAJFINANCE": "Financials",
    "MARUTI": "Auto", "M&M": "Auto", "SUNPHARMA": "Pharma", "HCLTECH": "IT", "NTPC": "Power",
    "TITAN": "Consumer", "ULTRACEMCO": "Cement", "ASIANPAINT": "Consumer", "POWERGRID": "Power",
    "ONGC": "Energy", "TATASTEEL": "Metals", "BAJAJFINSV": "Financials", "ADANIPORTS": "Infra",
    "WIPRO": "IT", "NESTLEIND": "FMCG", "COALINDIA": "Mining", "JSWSTEEL": "Metals",
    "ADANIENT": "Diversified", "GRASIM": "Cement", "TECHM": "IT", "HINDALCO": "Metals",
    "BAJAJ-AUTO": "Auto", "CIPLA": "Pharma", "DRREDDY": "Pharma", "EICHERMOT": "Auto",
    "BEL": "Defence", "TRENT": "Retail", "SBILIFE": "Insurance", "HDFCLIFE": "Insurance",
    "BRITANNIA": "FMCG", "APOLLOHOSP": "Healthcare", "HEROMOTOCO": "Auto", "SHRIRAMFIN": "Financials",
    "ETERNAL": "Internet", "INDUSINDBK": "Financials", "TATACONSUM": "FMCG", "JIOFIN": "Financials",
    "TMPV": "Auto", "HAL": "Defence", "DMART": "Retail", "VEDL": "Metals", "PIDILITIND": "Chemicals",
    "SIEMENS": "Capital Goods", "DLF": "Realty", "IOC": "Energy", "BPCL": "Energy", "GAIL": "Energy",
    "TATAPOWER": "Power", "ADANIGREEN": "Power", "ADANIPOWER": "Power", "PFC": "Financials",
    "RECLTD": "Financials", "BANKBARODA": "Financials", "PNB": "Financials", "CANBK": "Financials",
    "UNIONBANK": "Financials", "CHOLAFIN": "Financials", "LICI": "Insurance", "ICICIGI": "Insurance",
    "ICICIPRULI": "Insurance", "GODREJCP": "FMCG", "DABUR": "FMCG", "MARICO": "FMCG", "COLPAL": "FMCG",
    "UNITDSPR": "FMCG", "VBL": "FMCG", "HAVELLS": "Consumer", "DIVISLAB": "Pharma", "TORNTPHARM": "Pharma",
    "LUPIN": "Pharma", "ZYDUSLIFE": "Pharma", "AUROPHARMA": "Pharma", "MANKIND": "Pharma",
    "AMBUJACEM": "Cement", "SHREECEM": "Cement", "ABB": "Capital Goods", "CGPOWER": "Capital Goods",
    "BHEL": "Capital Goods", "CUMMINSIND": "Capital Goods", "POLYCAB": "Capital Goods",
    "TVSMOTOR": "Auto", "BOSCHLTD": "Auto", "MOTHERSON": "Auto", "ASHOKLEY": "Auto", "TIINDIA": "Auto",
    "LTIM": "IT", "PERSISTENT": "IT", "COFORGE": "IT", "MPHASIS": "IT", "OFSS": "IT", "KPITTECH": "IT",
    "NAUKRI": "Internet", "PAYTM": "Internet", "POLICYBZR": "Internet", "NYKAA": "Internet",
    "INDIGO": "Aviation", "IRCTC": "Services", "IRFC": "Financials", "RVNL": "Infra", "NHPC": "Power",
    "SJVN": "Power", "JSWENERGY": "Power", "TORNTPOWER": "Power", "NMDC": "Mining", "SAIL": "Metals",
    "JINDALSTEL": "Metals", "HINDZINC": "Metals", "NATIONALUM": "Metals", "GODREJPROP": "Realty",
    "OBEROIRLTY": "Realty", "PRESTIGE": "Realty", "LODHA": "Realty", "PHOENIXLTD": "Realty",
    "INDHOTEL": "Hotels", "MAZDOCK": "Defence", "BDL": "Defence", "SOLARINDS": "Defence",
    "DIXON": "Electronics", "PAGEIND": "Textiles", "SRF": "Chemicals", "PIIND": "Chemicals",
    "UPL": "Chemicals", "DEEPAKNTR": "Chemicals", "TATACOMM": "Telecom", "IDEA": "Telecom",
    "INDUSTOWER": "Telecom", "BSE": "Financials", "MCX": "Financials", "CDSL": "Financials",
    "ANGELONE": "Financials", "HDFCAMC": "Financials", "MUTHOOTFIN": "Financials",
    "MFSL": "Insurance", "LICHSGFIN": "Financials", "FEDERALBNK": "Financials", "IDFCFIRSTB": "Financials",
    "AUBANK": "Financials", "BANDHANBNK": "Financials", "YESBANK": "Financials", "ABCAPITAL": "Financials",
    "SUZLON": "Power", "INOXWIND": "Power", "WAAREEENER": "Power", "PREMIERENE": "Power",
    "KALYANKJIL": "Consumer", "VOLTAS": "Consumer", "BLUESTARCO": "Consumer", "CROMPTON": "Consumer",
    "APLAPOLLO": "Metals", "ASTRAL": "Industrials", "SUPREMEIND": "Industrials", "KEI": "Capital Goods",
    "BHARATFORG": "Auto", "EXIDEIND": "Auto", "MRF": "Auto", "BALKRISIND": "Auto", "APOLLOTYRE": "Auto",
    "ESCORTS": "Auto", "SONACOMS": "Auto", "UNOMINDA": "Auto", "PETRONET": "Energy", "HINDPETRO": "Energy",
    "OIL": "Energy", "IGL": "Energy", "GUJGASLTD": "Energy", "CONCOR": "Logistics", "DELHIVERY": "Logistics",
    "MAXHEALTH": "Healthcare", "FORTIS": "Healthcare", "LAURUSLABS": "Pharma", "GLENMARK": "Pharma",
    "ALKEM": "Pharma", "BIOCON": "Pharma", "IPCALAB": "Pharma", "JUBLFOOD": "Consumer",
    "TATAELXSI": "IT", "LTTS": "IT", "CYIENT": "IT", "HFCL": "Telecom", "COCHINSHIP": "Defence",
    "GRSE": "Defence", "DATAPATTNS": "Defence", "HUDCO": "Financials", "IREDA": "Financials",
    "NBCC": "Construction", "NCC": "Construction", "KPIL": "Construction", "ZENTEC": "Defence",
}


def _parse(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    out = {}
    for r in rows:
        sym = (r.get("Symbol") or "").strip()
        if not sym or (r.get("Series") or "EQ").strip() != "EQ":
            continue
        out[sym] = ((r.get("Industry") or "Other").strip(), (r.get("Company Name") or "").strip())
    return out


def load_universe():
    """Returns (sector_by_symbol, company_name_by_symbol)."""
    for url in SOURCES:
        try:
            r = requests.get(url, headers=UA, timeout=15)
            if r.ok and "Symbol" in r.text[:500]:
                u = _parse(r.text)
                if len(u) > 300:
                    log.info("Universe: %d symbols from %s", len(u), url)
                    return {k: v[0] for k, v in u.items()}, {k: v[1] for k, v in u.items()}
        except Exception as e:  # noqa: BLE001
            log.warning("Universe fetch failed %s: %s", url, e)
    log.warning("Using fallback universe (%d symbols)", len(FALLBACK))
    return dict(FALLBACK), {}
