# Daily Economy Dashboard

A public dashboard of 15 US market and economy indicators with a plain-English guide to reading them together. Bitcoin streams live, market prices refresh every 15 minutes on weekdays, and economic data updates every evening.

**Live page:** https://grant-johnston.github.io/econ-dashboard/

It covers interest rates (fed funds, 2-year and 10-year Treasuries, the yield curve, mortgages), inflation (CPI and breakeven inflation), jobs (unemployment and weekly jobless claims), stocks and risk (S&P 500, VIX), the dollar and commodities (DXY, gold, oil) and Bitcoin.

## How it works

1. `fetch_fred.py` downloads economic series from FRED (Federal Reserve Bank of St. Louis) as CSV files.
2. `fetch_markets.py` downloads daily closing prices from Yahoo Finance with the yfinance library.
3. Both save to one MariaDB table, `observations`, keyed on series and date.
4. `export_json.py` runs SQL with window functions (`ROW_NUMBER`, `LAG`) to compute the latest values and 1-day, 1-month and 1-year changes, then writes `docs/data.json`.
5. `fetch_live.py` refreshes `docs/live.json` with the latest S&P 500, VIX, dollar index, gold and oil prices.
6. A static page in `docs/` (HTML, CSS and JavaScript) draws interactive charts with TradingView Lightweight Charts, streams Bitcoin live from Coinbase's public WebSocket feed, and re-reads `live.json` every minute.
7. Cron on a Debian 13 server runs `run_daily.sh` every evening and `run_live.sh` every 15 minutes during market hours. Each pushes only its own data file, and GitHub Pages publishes it.

## Tools

Python 3, MariaDB, SQL (CTEs, window functions, indexed lookups), cron, Bash, Git, GitHub Pages, HTML, CSS, JavaScript, WebSockets, TradingView Lightweight Charts.

## Security and efficiency choices

- The database password lives only in a `.env` file with `600` permissions, which is never committed.
- The database user can only `SELECT`, `INSERT` and `UPDATE` in one database, and connects only through the local socket.
- All SQL uses parameterized queries, which prevents SQL injection.
- Every downloaded value is checked to be a real date and a finite number before it is saved.
- The page loads its code only from this site (the chart library is stored in the repo), inserts text with `textContent` only, and sets a strict Content Security Policy. The only outside connection allowed is Coinbase's public Bitcoin price feed, and every live price is validated before it's shown.
- The scheduled jobs push with a deploy key that can write to this one repository only, share a lock so they never run Git at the same time, and only commit their own data file.
- After the first load, each run downloads only recent rows, saves them in one batch per series, and computes every change in a single SQL query. Lookups use the primary-key index.
- The page redraws live Bitcoin prices at most twice a second, however fast trades arrive, and each live update is constant time.

For learning only, not investment advice.

Charts: TradingView Lightweight Charts™, Copyright (c) 2026 TradingView, Inc., Apache License 2.0 (see `docs/vendor/`).
