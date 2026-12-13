"""
common.py - code shared by fetch_fred.py and fetch_markets.py.

Keeping shared code in one place means a fix only has to be made once.
"""

import csv
import datetime as dt
import logging
import math
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
SERIES_FILE = PROJECT_DIR / "series.csv"
LOG_DIR = PROJECT_DIR / "logs"

# The first time a series is loaded we go back about 2 years and 4 months.
# Two years (not one) so the inflation card can compare this year's
# 12-month change with last year's, plus extra months because inflation
# data is published about 6 weeks after the month it covers.
BACKFILL_DAYS = 2 * 365 + 120

# After the first load we only ask for recent data, but we re-check the last
# 10 days because sources sometimes correct recent values.
OVERLAP_DAYS = 10

# Insert a new row, or update the value if that series + date already exists.
# The %s placeholders are filled in safely by the database driver, which is
# what stops "SQL injection". Never build SQL by gluing strings together.
UPSERT_SQL = """
    INSERT INTO observations (series_code, obs_date, value, source)
    VALUES (%s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE value = VALUES(value), source = VALUES(source)
"""

LATEST_DATES_SQL = """
    SELECT series_code, MAX(obs_date)
    FROM observations
    GROUP BY series_code
"""


def setup_logging(script_name):
    """Log to the screen and to logs/fetch.log, one line per event."""
    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format=f"%(asctime)s {script_name} %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(LOG_DIR / "fetch.log"),
            logging.StreamHandler(),
        ],
    )
    return logging.getLogger(script_name)


def load_series(source):
    """Return the rows of series.csv for one source ('fred' or 'yahoo').

    Big O: O(S) where S is the number of series (16).
    """
    with open(SERIES_FILE, newline="") as file:
        return [row for row in csv.DictReader(file) if row["source"] == source]


def latest_dates(connection):
    """Return {series_code: newest stored date} using ONE query.

    One query for all series instead of one query per series. The primary
    key index lets MariaDB find each series' newest date quickly.
    """
    with connection.cursor() as cursor:
        cursor.execute(LATEST_DATES_SQL)
        return {code: newest for code, newest in cursor.fetchall()}


def start_date_for(code, newest_by_code, today=None):
    """Pick the first date to download for a series.

    New series: go back BACKFILL_DAYS. Known series: start OVERLAP_DAYS
    before the newest stored date, so each run downloads only a few rows.
    """
    today = today or dt.date.today()
    newest = newest_by_code.get(code)
    if newest is None:
        return today - dt.timedelta(days=BACKFILL_DAYS)
    return newest - dt.timedelta(days=OVERLAP_DAYS)


def clean_rows(code, source, raw_pairs, start, log):
    """Turn raw (date_text, value_text) pairs into safe rows for the database.

    Skips holidays (FRED leaves the value blank or writes "."), and rejects
    anything that isn't a real date and a finite number.
    Big O: O(R) where R is the number of raw rows. One pass, no nested loops.
    """
    tomorrow = dt.date.today() + dt.timedelta(days=1)
    rows = []
    rejected = 0
    for date_text, value_text in raw_pairs:
        value_text = (value_text or "").strip()
        if value_text in ("", "."):
            continue  # holiday or no data that day: normal, not an error
        try:
            obs_date = dt.date.fromisoformat(date_text.strip())
            value = float(value_text)
        except ValueError:
            rejected += 1
            continue
        if not math.isfinite(value) or not (start <= obs_date <= tomorrow):
            rejected += 1
            continue
        rows.append((code, obs_date, round(value, 6), source))
    if rejected:
        log.warning("%s: rejected %d rows that failed validation", code, rejected)
    return rows


def save_rows(connection, rows):
    """Save all rows for one series in a single batch and transaction.

    executemany sends the rows together instead of one round trip per row.
    If anything fails, rollback() undoes the whole batch, so a series is
    never left half-saved.
    """
    if not rows:
        return 0
    try:
        with connection.cursor() as cursor:
            cursor.executemany(UPSERT_SQL, rows)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return len(rows)
