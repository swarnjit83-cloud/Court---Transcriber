#!/usr/bin/env python3
"""India daily scanner (NSE / BSE). Standard library only, no keys.

Reads daily closes and volumes from Yahoo's chart endpoint and lists the
charts that match a rule. It is a list of charts that match a rule, not a
list of stocks to buy. Not financial advice.

Same five daily setups as the US trader-scanner, computed on closes:
  breakout_20d     last close above every close of the 20 sessions before it
  bull_flag        up > 10% over the 10 sessions before the last 5, and the
                   last 5 closes inside a 5% range
  reclaim_ma20     prior close under its 20-day average, last close above it
  oversold         RSI 14 (Wilder) under 30
  oversold_bounce  RSI 14 was under 30 yesterday and today closed up

Usage:
  india_scan.py --exchange NSE --symbols RELIANCE,TCS,INFY
  india_scan.py --exchange BSE --file symbols.txt        # one symbol a line
  india_scan.py --exchange both                          # built-in sample list
  india_scan.py --symbols RELIANCE.NS,500325.BO          # suffix given: used as is

A symbol with a suffix (.NS or .BO) is used as is. A bare symbol gets .NS for
--exchange NSE, .BO for BSE, and both for "both".

Known limit of the free Yahoo data: NSE (.NS) charts come back with a full
history. BSE (.BO) charts are patchy: some tickers return a full history
(TCS.BO), some only a bar or a few (RELIANCE.BO, INFY.BO, SBIN.BO), and
6-digit scrip codes (500325.BO) returned nothing when tested. Charts under 30
sessions are skipped and counted, never guessed at, so a BSE scan can be
partial. For liquid names the NSE listing is the more reliable read.

Host needed: query1.finance.yahoo.com (query2 is tried on a 429 or 5xx).
Exit code 0 when something matched, 1 when nothing matched or nothing could
be fetched.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "india-scan/1.0 (research client)"
HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
PAUSE = 0.3

# A convenience sample of large, liquid NSE names. It is NOT an official index
# list: pass --symbols or --file for the names you actually trade.
SAMPLE = (
    "RELIANCE TCS HDFCBANK INFY ICICIBANK SBIN BHARTIARTL ITC LT KOTAKBANK "
    "AXISBANK HINDUNILVR BAJFINANCE MARUTI SUNPHARMA TATASTEEL NTPC ONGC "
    "ADANIENT WIPRO HCLTECH TITAN ASIANPAINT ULTRACEMCO POWERGRID COALINDIA "
    "JSWSTEEL TECHM"
).split()


def fetch(sym, timeout=30):
    """Return (closes, volumes, meta) with null bars dropped, or None."""
    path = "/v8/finance/chart/%s?range=6mo&interval=1d" % urllib.parse.quote(sym)
    for i, host in enumerate(HOSTS):
        req = urllib.request.Request("https://" + host + path,
                                     headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i == 0:
                time.sleep(2)
                continue
            return None
        except (urllib.error.URLError, OSError, ValueError):
            if i == 0:
                continue
            return None
        try:
            res = data["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            rows = [(c, v) for c, v in zip(q["close"], q["volume"]) if c is not None]
            if not rows:
                return None
            return [c for c, _ in rows], [v or 0 for _, v in rows], res.get("meta", {})
        except (KeyError, IndexError, TypeError):
            return None
    return None


def rsi(closes, n=14):
    """Wilder RSI series aligned to closes (None until enough data)."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def setups(c):
    """Names of the setups the last close matches. Needs 30+ closes."""
    tags = []
    last = c[-1]
    if last > max(c[-21:-1]):
        tags.append("breakout_20d")
    base, flag = c[-15], c[-6]            # 10 sessions before the last 5
    box = c[-5:]
    if base > 0 and flag / base - 1 > 0.10 and (max(box) - min(box)) / min(box) <= 0.05:
        tags.append("bull_flag")
    ma_now = sum(c[-20:]) / 20
    ma_prev = sum(c[-21:-1]) / 20
    if c[-2] < ma_prev and last > ma_now:
        tags.append("reclaim_ma20")
    r = rsi(c)
    if r[-1] is not None and r[-1] < 30:
        tags.append("oversold")
    if r[-2] is not None and r[-2] < 30 and last > c[-2]:
        tags.append("oversold_bounce")
    return tags, r[-1]


def expand(symbols, exchange):
    out = []
    for s in symbols:
        s = s.strip().upper()
        if not s:
            continue
        if s.endswith((".NS", ".BO")):
            out.append(s)
        elif exchange == "NSE":
            out.append(s + ".NS")
        elif exchange == "BSE":
            out.append(s + ".BO")
        else:
            out += [s + ".NS", s + ".BO"]
    seen, uniq = set(), []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def main(argv=None):
    ap = argparse.ArgumentParser(description="NSE / BSE daily setup scanner (Yahoo, closes only)")
    ap.add_argument("--exchange", choices=["NSE", "BSE", "both"], default="NSE")
    ap.add_argument("--symbols", help="comma-separated symbols")
    ap.add_argument("--file", help="file with one symbol a line")
    ap.add_argument("--min-price", type=float, default=0.0, help="last close in INR (default 0)")
    ap.add_argument("--min-volume", type=int, default=0, help="last session volume (default 0)")
    ap.add_argument("--show", type=int, default=25)
    ap.add_argument("--out", default="trader/watchlist-india.json")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.symbols:
        raw = a.symbols.split(",")
    elif a.file:
        with open(a.file) as f:
            raw = [ln.split("|")[0] for ln in f if ln.strip() and not ln.startswith("#")]
    else:
        raw = SAMPLE
    syms = expand(raw, a.exchange)
    print("Fetching daily closes for %d symbols (Yahoo, %s)..." % (len(syms), a.exchange),
          file=sys.stderr)

    fetched = failed = short = illiquid = 0
    hits, asof = [], ""
    for i, s in enumerate(syms):
        got = fetch(s)
        time.sleep(PAUSE)
        if not got:
            failed += 1
            continue
        fetched += 1
        closes, vols, meta = got
        if len(closes) < 30:
            short += 1
            continue
        if closes[-1] < a.min_price or vols[-1] < a.min_volume:
            illiquid += 1
            continue
        t = meta.get("regularMarketTime")
        if t:
            asof = max(asof, time.strftime("%Y-%m-%d", time.gmtime(t + 19800)))  # IST
        tags, r = setups(closes)
        if tags:
            hits.append({"symbol": s, "price": round(closes[-1], 2), "rsi": round(r, 1) if r else None,
                         "volume": vols[-1], "traded_value": round(closes[-1] * vols[-1]),
                         "setups": tags})
    hits.sort(key=lambda h: -h["traded_value"])
    scanned = fetched - short - illiquid
    result = {"mode": "daily-india", "exchange": a.exchange, "as_of": asof, "universe": len(syms),
              "fetched": fetched, "failed": failed, "scanned": scanned, "hits": hits}

    if a.json:
        print(json.dumps(result, indent=2))
    else:
        print("India daily scan (%s), closes through %s (Yahoo, daily closes only)."
              % (a.exchange, asof or "n/a"))
        print("Fetched %d of %d charts (%d failed or had no data); %d under 30 days, %d under the "
              "filters; %d scanned." % (fetched, len(syms), failed, short, illiquid, scanned))
        counts = {}
        for h in hits:
            for t in h["setups"]:
                counts[t] = counts.get(t, 0) + 1
        print("%d charts matched a setup%s" % (len(hits), (": " + ", ".join(
            "%d %s" % (v, k) for k, v in sorted(counts.items()))) if hits else "."))
        if hits:
            print("Most traded first (price x volume):")
            for h in hits[:a.show]:
                print("  %-14s Rs %10.2f  RSI %5s  %s" % (h["symbol"], h["price"],
                      h["rsi"] if h["rsi"] is not None else "n/a", ", ".join(h["setups"])))
            if len(hits) > a.show:
                print("  ... and %d more (--show N for more)." % (len(hits) - a.show))
        if short or failed:
            print("PARTIAL: %d of %d charts could not be scanned (%d failed, %d too short)."
                  % (short + failed, len(syms), failed, short))
        print("A scan is a list of charts that match a rule, not a list of stocks to buy.")

    if hits and not a.no_write:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(result, f, indent=2)
        print("Wrote %s" % a.out, file=sys.stderr)
    return 0 if hits else 1


if __name__ == "__main__":
    sys.exit(main())
