#!/usr/bin/env python3
"""Fetches free market data and writes data/latest.json.
Standard library only. Every source is wrapped so one failure never stops the rest;
the 'status' section of the output says exactly what worked and what did not."""
import json, os, urllib.request, urllib.parse, datetime as dt

FRED_KEY = os.environ.get("FRED_API_KEY", "")
CG_KEY = os.environ.get("COINGECKO_API_KEY", "")
UA = "Mozilla/5.0 (compatible; portfolio-data/1.0)"

# name -> Yahoo symbol. Edit freely; the status page shows which ones work.
YAHOO = {
    "VWRA": "VWRA.L", "IWVL": "IWVL.L", "IB01": "IB01.L", "IWDA": "IWDA.L", "ISLN": "ISLN.L",
    "GOLD_SPOT": "XAUUSD=X", "SILVER_SPOT": "XAGUSD=X", "GOLD_FUT": "GC=F", "SILVER_FUT": "SI=F",
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "SPX": "^GSPC",
}
COINS = {"BTC": "bitcoin", "HBAR": "hedera-hashgraph"}


def get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def mean(xs):
    return sum(xs) / len(xs)


def yahoo(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol) + "?range=1y&interval=1d"
    res = get(url)["chart"]["result"][0]
    meta = res["meta"]
    closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
    price = meta.get("regularMarketPrice") or closes[-1]
    out = {"symbol": symbol, "price": price, "currency": meta.get("currency"),
           "asof": dt.datetime.utcfromtimestamp(meta["regularMarketTime"]).strftime("%Y-%m-%d %H:%M UTC") if meta.get("regularMarketTime") else None,
           "days_of_history": len(closes)}
    if len(closes) >= 150:
        d = mean(closes[-200:])
        out["dma200"] = d
        out["vs_dma200"] = price / d - 1
    return out


def coingecko(coin):
    headers = {"x-cg-demo-api-key": CG_KEY} if CG_KEY else {}
    d = get(f"https://api.coingecko.com/api/v3/coins/{coin}/market_chart?vs_currency=usd&days=210&interval=daily", headers)
    px = [p[1] for p in d["prices"] if p[1] is not None]
    price = px[-1]
    out = {"price": price, "currency": "USD", "days_of_history": len(px)}
    if len(px) >= 150:
        dma = mean(px[-200:])
        out["dma200"] = dma
        out["vs_dma200"] = price / dma - 1
    return out


def fred(series, units="lin", limit=1):
    q = urllib.parse.urlencode({"series_id": series, "api_key": FRED_KEY, "file_type": "json",
                                "sort_order": "desc", "limit": limit, "units": units})
    d = get("https://api.stlouisfed.org/fred/series/observations?" + q)
    return [o for o in d["observations"] if o["value"] not in (".", "")]


def num(o):
    return float(o["value"])


def macro():
    out, status = {}, {}

    def run(key, fn):
        try:
            out[key] = fn()
            status["fred:" + key] = "ok"
        except Exception as e:
            status["fred:" + key] = "error: " + repr(e)[:200]

    def simple(series, scale=0.01, units="lin"):
        def f():
            o = fred(series, units)[0]
            return {"value": num(o) * scale, "date": o["date"], "series": series}
        return f

    run("HYOAS", simple("BAMLH0A0HYM2"))
    run("TIPS10", simple("DFII10"))
    run("M2YOY", simple("M2SL", 0.01, "pc1"))
    run("CPI_YOY", simple("CPIAUCSL", 0.01, "pc1"))
    run("FEDFUNDS", simple("FEDFUNDS"))
    run("UST10", simple("DGS10"))

    def m2():
        o = fred("M2SL")[0]
        return {"value": num(o) / 1000.0, "date": o["date"], "unit": "USD trillions", "series": "M2SL"}
    run("M2_LEVEL", m2)

    def fedbs():
        obs = fred("WALCL", limit=14)
        latest, old = num(obs[0]), num(obs[min(13, len(obs) - 1)])
        chg = latest / old - 1
        stance = "Easing (QE)" if chg > 0.01 else "Tightening (QT)" if chg < -0.01 else "Neutral / reserve management"
        return {"value": latest / 1e6, "date": obs[0]["date"], "unit": "USD trillions", "change_13w": chg, "stance": stance, "series": "WALCL"}
    run("FEDBS", fedbs)

    def sp():
        obs = fred("SP500", limit=260)
        px = [num(o) for o in obs]            # newest first
        dma = mean(px[:200])
        return {"value": px[0], "date": obs[0]["date"], "dma200": dma, "vs_dma200": px[0] / dma - 1, "series": "SP500"}
    run("SP500", sp)
    return out, status


def main():
    result = {"generated_utc": dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), "prices": {}, "crypto": {}, "macro": {}, "status": {}}
    for name, sym in YAHOO.items():
        try:
            result["prices"][name] = yahoo(sym); result["status"]["yahoo:" + name] = "ok"
        except Exception as e:
            result["status"]["yahoo:" + name] = "error: " + repr(e)[:200]
    for name, coin in COINS.items():
        try:
            result["crypto"][name] = coingecko(coin); result["status"]["coingecko:" + name] = "ok"
        except Exception as e:
            result["status"]["coingecko:" + name] = "error: " + repr(e)[:200]
    if FRED_KEY:
        m, s = macro(); result["macro"] = m; result["status"].update(s)
    else:
        result["status"]["fred"] = "skipped: FRED_API_KEY not set"
    os.makedirs("data", exist_ok=True)
    with open("data/latest.json", "w") as f:
        json.dump(result, f, indent=1)
    ok = sum(1 for v in result["status"].values() if v == "ok")
    print(f"{ok} of {len(result['status'])} sources ok")
    for k, v in result["status"].items():
        print(("OK    " if v == "ok" else "FAIL  ") + k + ("" if v == "ok" else " -> " + v))


if __name__ == "__main__":
    main()
