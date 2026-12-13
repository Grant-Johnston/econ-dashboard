#!/usr/bin/env bash
# run_daily.sh - the nightly job. Cron runs this every evening.
#
# What it does, in order:
#   1. Gets the latest copy of the project from GitHub (in case you changed it).
#   2. Downloads new data from FRED and Yahoo into the database.
#   3. Rebuilds docs/data.json from the database.
#   4. If the data changed, commits ONLY docs/data.json and pushes it to GitHub.
#      GitHub Pages then publishes it within a few minutes.
#
# Run it by hand:   ./run_daily.sh
# Read its log:     tail -n 40 logs/run_daily.log

# Stop on any error (-e), on unset variables (-u), and on errors inside pipes.
set -euo pipefail

# Work from the project folder, wherever this script is called from.
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
mkdir -p logs

# Keep the log under about 1 MB: when it gets bigger, start a fresh one
# and keep the previous one as run_daily.log.old.
LOG_FILE="logs/run_daily.log"
if [ -f "$LOG_FILE" ] && [ "$(stat -c %s "$LOG_FILE")" -gt 1000000 ]; then
  mv "$LOG_FILE" "$LOG_FILE.old"
fi

# From here on, everything this script prints goes into the log file.
exec >>"$LOG_FILE" 2>&1

# A lock, so two copies of this job can never run at the same time.
exec 9>"logs/run_daily.lock"
if ! flock -n 9; then
  echo "$(date '+%F %T') another run is still going; skipping this one"
  exit 0
fi

echo "=== $(date '+%F %T') start ==="
PYTHON="$PROJECT_DIR/.venv/bin/python"

# --autostash sets aside any edits you're in the middle of, then puts them back.
git pull --rebase --autostash --quiet

# If a fetch fails, log it and keep going, so the other source still publishes.
"$PYTHON" fetch_fred.py    || echo "fetch_fred.py had a problem (see above); continuing"
"$PYTHON" fetch_markets.py || echo "fetch_markets.py had a problem (see above); continuing"
"$PYTHON" export_json.py

# Commit and push only if data.json is new or changed.
if [ -n "$(git status --porcelain -- docs/data.json)" ]; then
  git add docs/data.json          # this one file only, never "git add ."
  git commit --quiet -m "data update $(date +%F)"
  git push --quiet
  echo "pushed new data"
else
  echo "no data changes to push"
fi

echo "=== $(date '+%F %T') done ==="
