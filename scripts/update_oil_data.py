#!/usr/bin/env python3
"""Fetch the latest daily front-month Brent and WTI futures closes from Yahoo Finance."""
import json
import statistics
import time
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime, timezone, time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "oil-data.json"
SYMBOLS = {
    "brent": ("BZ=F", "https://finance.yahoo.com/quote/BZ%3DF/history/"),
    "wti": ("CL=F", "https://finance.yahoo.com/quote/CL%3DF/history/"),
}


def fetch_daily(symbol):
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(symbol, safe="")
        + "?range=3mo&interval=1d&events=history"
    )
    last_error = None
    for host in (url, url.replace("query1.finance.yahoo.com", "query2.finance.yahoo.com")):
        request = urllib.request.Request(
            host,
            headers={
                "User-Agent": "Mozilla/5.0 oil-price-dashboard/1.0",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.load(response)
            result = payload["chart"]["result"][0]
            zone = ZoneInfo(result["meta"].get("exchangeTimezoneName", "America/New_York"))
            timestamps = result.get("timestamp", [])
            closes = result["indicators"]["quote"][0].get("close", [])
            rows = {}
            local_now = datetime.now(zone)
            # Yahoo may expose an unfinished bar for today's session before settlement.
            cutoff_hour = 21 if "London" in zone.key else 18
            allow_today = local_now.time() >= clock_time(cutoff_hour)
            for stamp, close in zip(timestamps, closes):
                if close is None:
                    continue
                session_day = datetime.fromtimestamp(stamp, timezone.utc).astimezone(zone).date()
                if session_day >= local_now.date() and not allow_today:
                    continue
                day = session_day.isoformat()
                rows[day] = round(float(close), 2)
            if not rows:
                raise ValueError("No daily closes returned for " + symbol)
            return rows
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
            last_error = exc
            time.sleep(1)
    raise RuntimeError("Unable to fetch " + symbol + ": " + str(last_error))


def main():
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    histories = {}
    quotes = {}
    for key, (symbol, source_url) in SYMBOLS.items():
        rows = fetch_daily(symbol)
        histories[key] = rows
        latest_day = max(rows)
        quotes[key] = {
            "date": latest_day,
            "value": rows[latest_day],
            "unit": "USD/barrel",
            "source": "Yahoo Finance daily futures close",
            "sourceUrl": source_url,
            "contract": "front-month continuous futures",
        }

    shared_dates = sorted(set(histories["brent"]) & set(histories["wti"]))
    close_history = [
        {
            "date": day,
            "brent": histories["brent"][day],
            "wti": histories["wti"][day],
        }
        for day in shared_dates
    ][-60:]

    forecast = None
    if len(close_history) >= 20:
        prior = close_history[-20:-10]
        recent = close_history[-10:]
        prior_mean = statistics.mean((row["brent"] + row["wti"]) / 2 for row in prior)
        recent_mean = statistics.mean((row["brent"] + row["wti"]) / 2 for row in recent)
        change_pct = (recent_mean / prior_mean - 1) * 100 if prior_mean else 0
        fx_history = fetch_daily("CNY=X")
        fx_date = max(fx_history)
        usd_cny = fx_history[fx_date]
        usd_per_barrel_change = recent_mean - prior_mean
        crude_yuan_per_tonne = usd_per_barrel_change * usd_cny * 7.33
        gasoline_92_change = round(crude_yuan_per_tonne / 1350, 2)
        if abs(crude_yuan_per_tonne) < 50:
            direction = "预计暂不调整"
            gasoline_92_change = 0.0
        else:
            direction = "预计下调" if gasoline_92_change < 0 else "预计上调" if gasoline_92_change > 0 else "预计持平"
        forecast = {
            "direction": direction,
            "gasoline92PerLitre": gasoline_92_change,
            "gasolineYuanPerTonne": round(crude_yuan_per_tonne),
            "exchangeRate": usd_cny,
            "exchangeRateDate": fx_date,
            "changePercent": round(change_pct, 2),
            "currentMean": round(recent_mean, 2),
            "previousMean": round(prior_mean, 2),
            "estimateDate": close_history[-1]["date"],
            "basis": "Brent/WTI两油均价变化折算；1吨原油约7.33桶，美元兑人民币按Yahoo Finance日收盘，92号按约1350升/吨换算；不是官方一揽子计价结果",
        }

    source_text = "Yahoo Finance Brent（BZ=F）、WTI（CL=F）近月期货及美元兑人民币日收盘价；结算数据到齐后更新，非实时"
    if (
        data.get("brent", {}).get("date") == quotes["brent"]["date"]
        and data.get("brent", {}).get("value") == quotes["brent"]["value"]
        and data.get("wti", {}).get("date") == quotes["wti"]["date"]
        and data.get("wti", {}).get("value") == quotes["wti"]["value"]
        and data.get("forecast") == forecast
        and data.get("source") == source_text
        and data.get("brentHistory") == close_history
    ):
        print("No new completed session; keeping existing published data.")
        return
    data["source"] = source_text
    data["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    data["brent"] = quotes["brent"]
    data["wti"] = quotes["wti"]
    data["closeHistory"] = close_history
    data["brentHistory"] = close_history
    data["forecast"] = forecast
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Updated Brent " + quotes["brent"]["date"] + " $" + str(quotes["brent"]["value"]) +
          "; WTI " + quotes["wti"]["date"] + " $" + str(quotes["wti"]["value"]) +
          "; matched sessions=" + str(len(close_history)))


if __name__ == "__main__":
    main()
