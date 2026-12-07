#!/usr/bin/env bash
# Schedule the update run for this checkout: once a day it runs
#     python -m lawline.updates run --due --trigger schedule
# which looks only at the sources whose own cadence says they are due (daily, weekly, bimonthly, halfyearly, ...;
# set with `python -m lawline.updates cadence NAME --source S`), takes new judgments in, and prepares statute
# changes for approval. A running API notices a promotion by itself and reloads.
#
#   scripts/install_update_schedule.sh                 install (macOS: a launchd agent; Linux: a crontab line)
#   scripts/install_update_schedule.sh --hour 3 --minute 30
#   scripts/install_update_schedule.sh --print         show what would be installed, change nothing
#   scripts/install_update_schedule.sh --uninstall
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"; PY="$ROOT/.venv/bin/python"; LABEL="ai.lawline.updates"
HOUR=3; MINUTE=30; MODE=install
while [ $# -gt 0 ]; do
  case "$1" in
    --hour) HOUR="$2"; shift 2 ;;
    --minute) MINUTE="$2"; shift 2 ;;
    --print) MODE=print; shift ;;
    --uninstall) MODE=uninstall; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -x "$PY" ] || { echo "no virtual environment at $PY (see the README, Quick start)" >&2; exit 1; }
mkdir -p "$ROOT/data/updates"
LOG="$ROOT/data/updates/schedule.log"

if [ "$(uname)" = "Darwin" ]; then
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  BODY=$(cat <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>lawline.updates</string>
    <string>run</string><string>--due</string><string>--trigger</string><string>schedule</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MINUTE</integer></dict>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PLIST
)
  case "$MODE" in
    print) echo "# $PLIST"; echo "$BODY" ;;
    uninstall) launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true; rm -f "$PLIST"; echo "removed $PLIST" ;;
    install)
      mkdir -p "$(dirname "$PLIST")"; echo "$BODY" > "$PLIST"
      launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
      launchctl bootstrap "gui/$(id -u)" "$PLIST"
      printf 'installed %s: runs every day at %02d:%02d, log in %s\n' "$PLIST" "$HOUR" "$MINUTE" "$LOG" ;;
  esac
else
  LINE="$MINUTE $HOUR * * * cd $ROOT && $PY -m lawline.updates run --due --trigger schedule >> $LOG 2>&1  # $LABEL"
  case "$MODE" in
    print) echo "$LINE" ;;
    uninstall) (crontab -l 2>/dev/null | grep -v "# $LABEL" || true) | crontab -; echo "removed the crontab line" ;;
    install) ( (crontab -l 2>/dev/null | grep -v "# $LABEL" || true); echo "$LINE") | crontab -; echo "installed: $LINE" ;;
  esac
fi
