"""
fetch_live.py - gets the latest prices for the series marked "15min" in
series.csv (S&P 500, VIX, US Dollar Index, gold and oil) and writes them to
docs/live.json. run_live.sh runs this every 15 minutes on weekdays.

Bitcoin is NOT here: the web page streams Bitcoin directly from Coinbase,
second by second, so it doesn't need this script.

Yahoo's quotes can themselves be delayed by up to about 15 minutes, so the
page labels these values with the time of the quote.

Run it:
    .venv/bin/python fetch_live.py
"""

import csv
import datetime as dt
import json
import math
import os
import sys

import yfinance as yf

from common import PROJECT_DIR, SERIES_FILE, setup_logging

OUTPUT_FILE = PROJECT_DIR / "docs" / "live.json"
TIMEOUT_SECONDS = 30

# Raise an error when a download fails instead of quietly returning nothing.
yf.config.debug.hide_exceptions = False


def load_live_series():
    """Rows of series.csv marked for 15-minute updates. Big O: O(S)."""
    with open(SERIES_FILE, newline="") as file:
        return [row for row in csv.DictReader(file) if row["live"] == "15min"]


def is_good_price(value):
    """A price must be a real, positive number."""
    return value is not None and math.isfinite(value) and value > 0


def latest_quote(symbol):
    """Return the newest price, its time, and the previous day's close.

    Two small downloads: today's 5-minute bars for the latest price, and the
    last 10 daily bars for the previous close.
    Big O: O(B) for the B bars downloaded (under 100).
    """
    ticker = yf.Ticker(symbol)
    intraday = ticker.history(period="1d", interval="5m", auto_adjust=False,
                              actions=False, timeout=TIMEOUT_SECONDS)
    if intraday.empty:
        raise ValueError("no intraday prices yet (market may be closed)")
    price = float(intraday["Close"].iloc[-1])
    when = intraday.index[-1]  # a time in the exchange's own time zone

    daily = ticker.history(period="10d", interval="1d", auto_adjust=False,
                           actions=False, timeout=TIMEOUT_SECONDS)
    # The previous close is the last daily close from before today's date.
    earlier_closes = [float(close) for day, close in daily["Close"].items()
                      if day.date() < when.date()]
    prev_close = earlier_closes[-1] if earlier_closes else None

    if not is_good_price(price):
        raise ValueError(f"bad price: {price}")
    if prev_close is not None and not is_good_price(prev_close):
        prev_close = None
    return {
        "symbol": symbol,
        "price": round(price, 4),
        "prev_close": None if prev_close is None else round(prev_close, 4),
        "time": when.isoformat(),
        "date": when.date().isoformat(),
    }


def read_existing():
    """The current live.json, so a failed fetch keeps its last good quote."""
    try:
        return json.loads(OUTPUT_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {"quotes": {}}


def main():
    log = setup_logging("fetch_live")
    existing = read_existing()
    quotes = dict(existing.get("quotes", {}))  # start from the last good values

    series_list = load_live_series()
    failures = 0
    for series in series_list:  # Big O: O(Q) for Q quotes (5)
        code, symbol = series["code"], series["live_symbol"]
        try:
            quotes[code] = latest_quote(symbol)
            log.info("%s (%s): %s at %s", code, symbol,
                     quotes[code]["price"], quotes[code]["time"])
        except Exception as error:
            failures += 1
            log.error("%s (%s): failed: %s", code, symbol, error)

    # Only rewrite the file when a price actually changed. Outside market
    # hours nothing changes, so the nightly push history stays quiet.
    if quotes == existing.get("quotes"):
        print("no new prices")
    else:
        payload = {
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "quotes": quotes,
        }
        temporary = OUTPUT_FILE.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, separators=(",", ":")))
        os.replace(temporary, OUTPUT_FILE)  # swap in the new file in one step
        print(f"wrote {OUTPUT_FILE.name}: {len(quotes)} quotes")

    sys.exit(1 if series_list and failures == len(series_list) else 0)


if __name__ == "__main__":
    main()
