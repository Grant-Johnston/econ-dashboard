"""
fetch_fred.py - downloads the FRED series listed in series.csv and saves
them to the database.

FRED (Federal Reserve Economic Data, run by the St. Louis Fed) offers every
series as a CSV file at a public link. No account or API key is needed.

Run it:
    .venv/bin/python fetch_fred.py
"""

import csv
import io
import sys

import requests

from common import (clean_rows, latest_dates, load_series, save_rows,
                    setup_logging, start_date_for)
from db import get_connection

# Always HTTPS, so the data can't be altered on the way to us.
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
TIMEOUT_SECONDS = 30


def download_fred(session, code, start):
    """Download one series from `start` onward. Returns (date, value) pairs.

    The `cosd` parameter tells FRED the first date we want, so after the first
    run each download is only a couple of weeks of rows.
    Big O: O(R) for R rows in the file.
    """
    response = session.get(
        FRED_CSV_URL,
        params={"id": code, "cosd": start.isoformat()},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()  # stop on errors like 404 or 500

    reader = csv.reader(io.StringIO(response.text))
    header = next(reader, None)
    # The file should start with: observation_date,<CODE>
    if not header or len(header) < 2 or header[1] != code:
        raise ValueError(f"unexpected CSV header from FRED: {header}")
    return [(row[0], row[1]) for row in reader if len(row) >= 2]


def main():
    log = setup_logging("fetch_fred")
    series_list = load_series("fred")
    connection = get_connection()
    newest_by_code = latest_dates(connection)

    # One session reuses the same secure connection for every download.
    session = requests.Session()
    session.headers["User-Agent"] = "econ_dashboard personal project"

    failures = 0
    # Big O: O(S x R) overall: S series, R new rows each. After the first
    # run, R is only about 2 weeks of rows per series.
    for series in series_list:
        code = series["code"]
        try:
            start = start_date_for(code, newest_by_code)
            raw_pairs = download_fred(session, code, start)
            rows = clean_rows(code, "fred", raw_pairs, start, log)
            saved = save_rows(connection, rows)
            log.info("%s: saved %d rows starting %s", code, saved, start)
        except Exception as error:  # keep going: one bad series shouldn't stop the rest
            failures += 1
            log.error("%s: failed: %s", code, error)

    connection.close()
    log.info("done: %d of %d series failed", failures, len(series_list))
    # Exit code 1 only if EVERY series failed, so the nightly job still
    # publishes whatever did update.
    sys.exit(1 if failures == len(series_list) else 0)


if __name__ == "__main__":
    main()
