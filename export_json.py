"""
export_json.py - reads the database and writes docs/data.json, the one file
the web page reads.

For every series it works out:
  - the latest value and its date
  - the change since the last reading, about 1 month ago, and about 1 year ago
  - up to 2 years of history for the charts (cards show the last year,
    the full-size chart lets you pick 1 month to 2 years)
  - whether the data looks out of date ("stale")
It also writes a few plain-English "signals" for the "Today's read" box.

Run it:
    .venv/bin/python export_json.py
"""

import csv
import datetime as dt
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from db import get_connection

PROJECT_DIR = Path(__file__).resolve().parent
SERIES_FILE = PROJECT_DIR / "series.csv"
OUTPUT_FILE = PROJECT_DIR / "docs" / "data.json"

# How many days old a value can be before the page tags it "stale".
# These allow for weekends, holidays and normal publishing delays.
STALE_AFTER_DAYS = {"daily": 10, "daily7": 4, "weekly": 14, "monthly": 80}

# ONE query for the summary of every series (not one query per series).
#
# - ROW_NUMBER() numbers each series' rows newest first, so newest_rank = 1 is
#   the latest value.
# - LAG(value) gives the value from the reading before, on the same row.
# - The two small subqueries find the last value on or before "1 month ago"
#   and "1 year ago". Each one is an index lookup on the primary key
#   (series_code, obs_date), so it costs about O(log N), not a full scan.
#
# Big O: the window functions make one pass over the table, O(N), reading
# rows in primary-key order. The lookups add O(S log N) for S series.
SUMMARY_SQL = """
WITH ranked AS (
    SELECT series_code, obs_date, value,
           ROW_NUMBER() OVER (PARTITION BY series_code ORDER BY obs_date DESC) AS newest_rank,
           LAG(value)   OVER (PARTITION BY series_code ORDER BY obs_date)      AS previous_value
    FROM observations
)
SELECT r.series_code,
       r.obs_date       AS latest_date,
       r.value          AS latest_value,
       r.previous_value,
       (SELECT o.value FROM observations o
         WHERE o.series_code = r.series_code
           AND o.obs_date <= r.obs_date - INTERVAL 1 MONTH
         ORDER BY o.obs_date DESC LIMIT 1) AS value_1m,
       (SELECT o.value FROM observations o
         WHERE o.series_code = r.series_code
           AND o.obs_date <= r.obs_date - INTERVAL 1 YEAR
         ORDER BY o.obs_date DESC LIMIT 1) AS value_1y
FROM ranked r
WHERE r.newest_rank = 1
"""

# Chart history. 28 months, because the inflation chart needs a year of
# 12-month changes, and each of those needs the value a year earlier.
# The idx_obs_date index lets MariaDB jump straight to the start date.
HISTORY_SQL = """
SELECT series_code, obs_date, value
FROM observations
WHERE obs_date >= CURDATE() - INTERVAL 28 MONTH
ORDER BY series_code, obs_date
"""


def load_series_info():
    """Read series.csv in file order. Big O: O(S)."""
    with open(SERIES_FILE, newline="") as file:
        return list(csv.DictReader(file))


def to_float(number):
    """Database DECIMAL values arrive as Decimal objects; JSON needs floats."""
    return None if number is None else float(number)


def change_between(latest, earlier, change_type):
    """'pp' = difference in percentage points; 'pct' = percent change."""
    if latest is None or earlier is None:
        return None
    if change_type == "pp":
        return latest - earlier
    if earlier == 0:
        return None
    return (latest / earlier - 1) * 100


def twelve_month_changes(points):
    """Turn monthly CPI index levels into 12-month inflation rates.

    The index level (like 320.5) means little to a reader; the percent change
    from a year earlier IS the inflation rate.
    A dictionary keyed by month makes each lookup O(1), so the whole job is
    O(M) for M months, instead of O(M^2) from searching the list every time.
    """
    value_by_month = {day: value for day, value in points}
    rates = []
    for day, value in points:
        year_earlier = value_by_month.get(day.replace(year=day.year - 1))
        if year_earlier:
            rates.append((day, (value / year_earlier - 1) * 100))
    return rates


def rounded(number, places):
    return None if number is None else round(number, places)


def build_signals(latest_by_code, history_by_code):
    """A few simple, rule-based notes for the "Today's read" box.

    These are rules of thumb for learning, not predictions or advice.
    """
    signals = []

    curve = latest_by_code.get("T10Y2Y")
    if curve is not None:
        if curve < 0:
            signals.append(f"The yield curve is inverted: the 10-year yield is "
                           f"{abs(curve):.2f} points below the 2-year. Inversions "
                           f"have often come before recessions.")
        elif curve < 0.25:
            signals.append(f"The yield curve is nearly flat ({curve:.2f} points).")
        else:
            signals.append(f"The yield curve is positive ({curve:.2f} points), "
                           f"its normal shape.")

    ten_year = latest_by_code.get("DGS10")
    breakeven = latest_by_code.get("T10YIE")
    if ten_year is not None and breakeven is not None:
        signals.append(f"The 10-year real yield (10-year yield minus expected "
                       f"inflation) is about {ten_year - breakeven:.2f}%.")

    vix = latest_by_code.get("VIXCLS")
    if vix is not None:
        if vix > 30:
            mood = "investors expect big stock swings (high stress)"
        elif vix < 15:
            mood = "markets are calm"
        else:
            mood = "a normal level of worry"
        signals.append(f"The VIX is {vix:.1f}: {mood}.")

    claims = [value for _, value in history_by_code.get("ICSA", [])]
    if len(claims) >= 5:
        latest_claims = claims[-1]
        prior_average = sum(claims[-5:-1]) / 4
        gap = (latest_claims / prior_average - 1) * 100
        if gap > 5:
            signals.append(f"Jobless claims are {gap:.0f}% above their recent "
                           f"4-week average, a sign layoffs may be rising.")
        elif gap < -5:
            signals.append(f"Jobless claims are {abs(gap):.0f}% below their "
                           f"recent 4-week average.")
        else:
            signals.append("Jobless claims are close to their recent 4-week average.")

    inflation = latest_by_code.get("CPIAUCSL")
    if inflation is not None:
        signals.append(f"Consumer prices rose {inflation:.1f}% over the past "
                       f"12 months (CPI).")
    return signals


def main():
    series_info = load_series_info()
    connection = get_connection()
    with connection.cursor() as cursor:
        cursor.execute(SUMMARY_SQL)
        summary = {row[0]: row[1:] for row in cursor.fetchall()}
        cursor.execute(HISTORY_SQL)
        history_rows = cursor.fetchall()
    connection.close()

    if not summary:
        sys.exit("The database has no data yet. Run the fetch scripts first.")

    # Group history rows by series in one pass: O(N).
    history_by_code = defaultdict(list)
    for code, day, value in history_rows:
        history_by_code[code].append((day, float(value)))

    today = dt.date.today()
    two_years_ago = today - dt.timedelta(days=730)
    output_series = []
    latest_by_code = {}

    for info in series_info:  # O(S) series, each O(its history)
        code = info["code"]
        if code not in summary:
            continue  # no data yet for this one; the page just skips it
        latest_date, latest_value, previous_value, value_1m, value_1y = summary[code]
        latest_value = to_float(latest_value)
        points = history_by_code.get(code, [])
        decimals = int(info["decimals"])
        is_monthly = info["frequency"] == "monthly"

        if info["change_type"] == "yoy":
            # Inflation: show the 12-month rate, and changes in that rate.
            rates = twelve_month_changes(points)
            if not rates:
                continue
            rate_by_month = dict(rates)
            latest_date, headline = rates[-1]
            previous_rate = rates[-2][1] if len(rates) >= 2 else None
            rate_year_earlier = rate_by_month.get(latest_date.replace(year=latest_date.year - 1))
            change_last = None
            change_1m = change_between(headline, previous_rate, "pp")
            change_1y = change_between(headline, rate_year_earlier, "pp")
            bases = (None, previous_rate, rate_year_earlier)
            chart = [(day, rate) for day, rate in rates if day >= two_years_ago]
            change_type = "pp"
        else:
            headline = latest_value
            change_type = info["change_type"]
            # For monthly series, "last reading" IS "1 month ago", so show it once.
            change_last = None if is_monthly else change_between(
                headline, to_float(previous_value), change_type)
            change_1m = change_between(headline, to_float(value_1m), change_type)
            change_1y = change_between(headline, to_float(value_1y), change_type)
            # The earlier values themselves, so the page can recompute the
            # changes when a live price arrives.
            bases = (to_float(previous_value), to_float(value_1m), to_float(value_1y))
            chart = [(day, value) for day, value in points if day >= two_years_ago]

        latest_by_code[code] = headline
        age_days = (today - latest_date).days
        output_series.append({
            "code": code,
            "name": info["name"],
            "group": info["group"],
            "units": info["units"],
            "decimals": decimals,
            "change_type": change_type,
            "frequency": info["frequency"],
            "source": info["source"],
            "note": info["plain_note"],
            "latest_date": latest_date.isoformat(),
            "latest_value": rounded(headline, decimals + 2),
            "change_last": rounded(change_last, 4),
            "change_1m": rounded(change_1m, 4),
            "change_1y": rounded(change_1y, 4),
            "base_last": rounded(bases[0], decimals + 2),
            "base_1m": rounded(bases[1], decimals + 2),
            "base_1y": rounded(bases[2], decimals + 2),
            "live": info["live"],             # "stream", "15min" or ""
            "live_symbol": info["live_symbol"],
            "stale": age_days > STALE_AFTER_DAYS.get(info["frequency"], 10),
            "history": [[day.isoformat(), round(value, 4)] for day, value in chart],
        })

    try:
        from zoneinfo import ZoneInfo
        now = dt.datetime.now(ZoneInfo("America/Chicago"))
    except Exception:  # if the time zone database is missing, fall back to UTC
        now = dt.datetime.now(dt.timezone.utc)

    groups = list(dict.fromkeys(info["group"] for info in series_info))  # keeps file order
    payload = {
        "generated_at": now.strftime("%b %-d, %Y at %-I:%M %p %Z"),
        "groups": groups,
        "signals": build_signals(latest_by_code, history_by_code),
        "series": output_series,
    }

    # Write to a temporary file first, then swap it in. The page never sees a
    # half-written file.
    temporary = OUTPUT_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")))
    os.replace(temporary, OUTPUT_FILE)
    size_kb = OUTPUT_FILE.stat().st_size / 1024
    print(f"wrote {OUTPUT_FILE.name}: {len(output_series)} series, {size_kb:.0f} KB")


if __name__ == "__main__":
    main()
