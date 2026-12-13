"""
fetch_markets.py - downloads daily closing prices from Yahoo Finance for the
Yahoo rows in series.csv (S&P 500, FXAIX, DXY, gold, Bitcoin) and saves them.

It uses the yfinance library. yfinance is free but is NOT run by Yahoo, so it
sometimes breaks for a day or two when Yahoo changes something. When that
happens this script logs the error and the FRED data still updates.

Run it:
    .venv/bin/python fetch_markets.py
"""

import sys

import yfinance as yf

from common import (clean_rows, latest_dates, load_series, save_rows,
                    setup_logging, start_date_for)
from db import get_connection

TIMEOUT_SECONDS = 30

# Make yfinance raise an error when a download fails, instead of quietly
# returning nothing, so the log says what went wrong.
yf.config.debug.hide_exceptions = False


def download_yahoo(code, start):
    """Download daily closing prices from `start` onward.

    Returns (date, value) pairs as text, the same shape fetch_fred.py makes,
    so both can share clean_rows().

    Note: Bitcoin's "day" ends at midnight UTC (6 PM Central), so the newest
    Bitcoin value is part of a day still in progress. The next run's overlap
    window overwrites it with the final value.
    Big O: O(R) for R rows returned.
    """
    history = yf.Ticker(code).history(
        start=start.isoformat(),
        interval="1d",
        auto_adjust=False,   # plain closing prices
        actions=False,       # skip dividends and splits
        timeout=TIMEOUT_SECONDS,
    )
    if history.empty:
        raise ValueError("Yahoo returned no rows")
    return [(timestamp.date().isoformat(), str(close))
            for timestamp, close in history["Close"].items()]


def main():
    log = setup_logging("fetch_markets")
    series_list = load_series("yahoo")
    connection = get_connection()
    newest_by_code = latest_dates(connection)

    failures = 0
    for series in series_list:
        code = series["code"]
        try:
            start = start_date_for(code, newest_by_code)
            raw_pairs = download_yahoo(code, start)
            rows = clean_rows(code, "yahoo", raw_pairs, start, log)
            saved = save_rows(connection, rows)
            log.info("%s: saved %d rows starting %s", code, saved, start)
        except Exception as error:  # keep going with the other tickers
            failures += 1
            log.error("%s: failed: %s", code, error)

    connection.close()
    log.info("done: %d of %d series failed", failures, len(series_list))
    sys.exit(1 if failures == len(series_list) else 0)


if __name__ == "__main__":
    main()
