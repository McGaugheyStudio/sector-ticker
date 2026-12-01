"""Sector Ticker price robot.

Fetches prices from Yahoo Finance and writes the data files the page reads:
  data/quotes.json          the front page (today's moves, sparklines, spreads)
  data/history-<id>.json    one per section (charts: today, daily, weekly)

To change the tickers, edit SECTIONS below. Nothing else needs to change.
"""
import json
import math
import os
import sys
import time
from datetime import date, datetime, timezone

import pandas as pd
import yfinance as yf

# Spreads and "since" numbers are measured from the close on this day.
BASE_DAY = "2026-11-30"
BASE_LABEL = "since Nov 30"

# (symbol, name shown on the page, sub group)
SECTIONS = [
    {"id": "ai", "name": "AI", "tickers": [
        ("SMH", "Chip fund", ""),
        ("NVDA", "Nvidia", ""),
        ("AMD", "AMD", ""),
        ("AVGO", "Broadcom", ""),
        ("TSM", "TSMC", ""),
        ("MSFT", "Microsoft", ""),
        ("GOOGL", "Alphabet", ""),
        ("META", "Meta", ""),
        ("ANT", "Anthropic", ""),
    ]},
    {"id": "energy", "name": "Energy", "tickers": [
        ("XLE", "Oil and gas fund", "Oil and gas"),
        ("XOM", "Exxon", "Oil and gas"),
        ("CVX", "Chevron", "Oil and gas"),
        ("ICLN", "Clean energy fund", "Renewables"),
        ("TAN", "Solar fund", "Renewables"),
        ("FSLR", "First Solar", "Renewables"),
        ("NEE", "NextEra", "Renewables"),
        ("NLR", "Nuclear and uranium fund", "Nuclear"),
        ("CEG", "Constellation Energy", "Nuclear"),
        ("CCJ", "Cameco", "Nuclear"),
    ]},
    {"id": "retail", "name": "Retail", "tickers": [
        ("XRT", "Retail fund (benchmark)", "Benchmark"),
        ("AMZN", "Amazon", "Online"),
        ("SHOP", "Shopify", "Online"),
        ("COST", "Costco", "Warehouse and big box"),
        ("WMT", "Walmart", "Warehouse and big box"),
        ("TGT", "Target", "Warehouse and big box"),
        ("DG", "Dollar General", "Discount"),
        ("DLTR", "Dollar Tree", "Discount"),
        ("TJX", "TJ Maxx (TJX)", "Discount"),
        ("RL", "Ralph Lauren", "Luxury"),
        ("TPR", "Tapestry (Coach)", "Luxury"),
        ("AFRM", "Affirm", "Pay later"),
    ], "spreads": [
        ("Discount minus luxury", "Discount", "Luxury"),
        ("Online minus big box", "Online", "Warehouse and big box"),
    ]},
    {"id": "safe", "name": "Gold and short-term bonds", "tickers": [
        ("GLD", "Gold fund", ""),
        ("GDX", "Gold miners fund", ""),
        ("SHY", "1 to 3 year Treasuries", ""),
        ("SGOV", "0 to 3 month Treasuries", ""),
        ("BIL", "1 to 3 month Treasuries", ""),
    ]},
]

SYMS = [t[0] for s in SECTIONS for t in s["tickers"]]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def download(**kw):
    """Yahoo sometimes refuses a request. Try a few times before giving up."""
    last = None
    for attempt in range(4):
        try:
            df = yf.download(SYMS, progress=False, group_by="ticker", auto_adjust=False, threads=False, **kw)
            if df is not None and len(df):
                return df
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(8 * (attempt + 1))
    raise RuntimeError(f"Yahoo gave no data for {kw}: {last}")


def series(df, sym):
    """Close and volume for one symbol, with empty rows dropped."""
    try:
        s = df[sym][["Close", "Volume"]].dropna(subset=["Close"])
    except KeyError:
        return None
    return s if len(s) else None


def r2(x):
    return round(float(x), 2)


def avg(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return sum(xs) / len(xs) if xs else None


def kvol(v):
    """Volume in thousands of shares (keeps the files small)."""
    return [int(round(float(x) / 1000)) if math.isfinite(float(x)) else 0 for x in v]


def main():
    intraday = download(period="5d", interval="15m")
    daily = download(period="1y", interval="1d")
    weekly = download(period="5y", interval="1wk")

    base_day = date.fromisoformat(BASE_DAY)
    quotes = {}   # sym -> front page numbers
    hist = {}     # sym -> chart data
    for sym in SYMS:
        d = series(daily, sym)
        i = series(intraday, sym)
        w = series(weekly, sym)
        if d is None or len(d) < 2:
            print(f"warning: no daily data for {sym}", file=sys.stderr)
            continue
        d_days = [ts.date() for ts in d.index]
        # The session shown as "today" is the latest one Yahoo has intraday bars for.
        if i is not None:
            i = i.tz_convert("America/New_York") if i.index.tz is not None else i
            last_day = i.index[-1].date()
            i = i[[ts.date() == last_day for ts in i.index]]
        else:
            last_day = d_days[-1]
        before = [k for k, dd in enumerate(d_days) if dd < last_day]
        if not before:
            continue
        prev = float(d["Close"].iloc[before[-1]])
        price = float(i["Close"].iloc[-1]) if i is not None and len(i) else float(d["Close"].iloc[-1])
        pct = (price / prev - 1) * 100
        base_idx = [k for k, dd in enumerate(d_days) if dd <= base_day]
        base = float(d["Close"].iloc[base_idx[-1]]) if base_idx else None
        since = (price / base - 1) * 100 if base else None
        quotes[sym] = {
            "day": last_day.isoformat(), "pct": r2(pct), "prev": r2(prev), "price": r2(price),
            "since": r2(since) if since is not None else None,
            "spark": [r2(x) for x in i["Close"]] if i is not None else [],
        }
        h = {"prev": r2(prev)}
        if i is not None and len(i):
            # minutes after midnight, New York time
            h["i"] = {"t": [ts.hour * 60 + ts.minute for ts in i.index],
                      "c": [r2(x) for x in i["Close"]], "v": kvol(i["Volume"])}
        # days since 1970-01-01
        h["d"] = {"t": [(dd - date(1970, 1, 1)).days for dd in d_days],
                  "c": [r2(x) for x in d["Close"]], "v": kvol(d["Volume"])}
        if w is not None:
            h["w"] = {"t": [(ts.date() - date(1970, 1, 1)).days for ts in w.index],
                      "c": [r2(x) for x in w["Close"]], "v": kvol(w["Volume"])}
        hist[sym] = h

    if len(quotes) < len(SYMS) * 0.6:
        raise RuntimeError(f"Only {len(quotes)} of {len(SYMS)} tickers came back. Keeping the old data.")

    as_of = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    doc = {"asOf": as_of, "sections": []}
    os.makedirs(OUT, exist_ok=True)
    for sec in SECTIONS:
        rows = []
        for sym, name, group in sec["tickers"]:
            q = quotes.get(sym)
            if not q:
                continue
            rows.append({"sym": sym, "name": name, "group": group, **q})
        sec_pct = avg([r["pct"] for r in rows])
        out = {"id": sec["id"], "name": sec["name"], "pct": r2(sec_pct) if sec_pct is not None else None, "tickers": rows}
        if sec.get("spreads"):
            def gavg(group, key):
                return avg([r[key] for r in rows if r["group"] == group and r.get(key) is not None])
            out["spreads"] = []
            for label, a, b in sec["spreads"]:
                ta, tb, sa, sb = gavg(a, "pct"), gavg(b, "pct"), gavg(a, "since"), gavg(b, "since")
                out["spreads"].append({
                    "label": label,
                    "pct": r2(ta - tb) if ta is not None and tb is not None else None,
                    "since": r2(sa - sb) if sa is not None and sb is not None else None,
                    "sinceLabel": BASE_LABEL,
                })
        doc["sections"].append(out)
        with open(os.path.join(OUT, f"history-{sec['id']}.json"), "w") as f:
            json.dump({"asOf": as_of, "tickers": {r["sym"]: hist[r["sym"]] for r in rows}}, f, separators=(",", ":"))

    with open(os.path.join(OUT, "quotes.json"), "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    print(f"ok: {len(quotes)} of {len(SYMS)} tickers, as of {as_of}")


if __name__ == "__main__":
    main()
