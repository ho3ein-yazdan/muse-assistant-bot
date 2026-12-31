#!/usr/bin/env bash
# Watchdog: restart the bot if it died, report new inbox work.
# Run every minute from cron/systemd timer, or: WATCHDOG_LOOP=1 ./watchdog.sh
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${BOT_DATA_DIR:-$ROOT/data}"
mkdir -p "$DATA"
check_once() {
  if ! pgrep -f "bot/bot.py" >/dev/null 2>&1; then
    echo "[$(date '+%F %T')] bot not running; restarting"
    nohup python3 "$ROOT/bot/bot.py" >> "$DATA/bot.log" 2>&1 &
  fi
  if [ -s "$DATA/inbox.jsonl" ]; then
    echo "[$(date '+%F %T')] inbox has $(grep -c . "$DATA/inbox.jsonl") pending line(s) for the agent"
  fi
}
if [ "${WATCHDOG_LOOP:-0}" = "1" ]; then
  while true; do check_once; sleep "${WATCHDOG_INTERVAL:-5}"; done
else
  check_once
fi
