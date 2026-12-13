#!/usr/bin/env bash
# run_live.sh - the 15-minute job. Cron runs this every 15 minutes on weekdays
# during US market hours.
#
# It refreshes docs/live.json (S&P 500, VIX, dollar index, gold, oil) and,
# only if a price changed, commits that one file and pushes it.
# That's about 4 pushes an hour, well under GitHub Pages' soft limit of
# 10 site builds an hour.
#
# Run it by hand:   ./run_live.sh
# Read its log:     tail -n 20 logs/run_live.log

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
mkdir -p logs

LOG_FILE="logs/run_live.log"
if [ -f "$LOG_FILE" ] && [ "$(stat -c %s "$LOG_FILE")" -gt 1000000 ]; then
  mv "$LOG_FILE" "$LOG_FILE.old"
fi
exec >>"$LOG_FILE" 2>&1

# Same lock file as run_daily.sh, so the two jobs never touch Git at the
# same time. If the other job is running, skip this round.
exec 9>"logs/run_daily.lock"
if ! flock -n 9; then
  echo "$(date '+%F %T') another job is running; skipping this round"
  exit 0
fi

echo "--- $(date '+%F %T') live start ---"
git pull --rebase --autostash --quiet
"$PROJECT_DIR/.venv/bin/python" fetch_live.py || echo "fetch_live.py had a problem (see above)"

if [ -n "$(git status --porcelain -- docs/live.json)" ]; then
  git add docs/live.json          # this one file only
  git commit --quiet -m "live prices $(date '+%F %H:%M')"
  git push --quiet
  echo "pushed new prices"
else
  echo "no price changes to push"
fi
echo "--- $(date '+%F %T') live done ---"
