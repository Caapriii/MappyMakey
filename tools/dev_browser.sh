#!/usr/bin/env bash
# The development browser: a *visible* Helium window with a CDP port.
#
# Headless Chromium composites the MapLibre canvas badly — tiles come back
# partly unpainted and WebGL looks like a rendering bug that isn't there. A real
# window is the only place to judge a map, and it is what the driver sees.
#
# The debugging port is the other half: probe scripts attach to *this* window
# (`--cdp http://127.0.0.1:9222`) instead of launching their own unseen copy, so
# an assertion that fails is visible on screen at the moment it fails.
#
#   tools/dev_browser.sh              # http://127.0.0.1:8501, phone-sized window
#   tools/dev_browser.sh 9224         # a second instance on another port
#   APP=... PROFILE=... tools/dev_browser.sh
#
# A separate --user-data-dir keeps this window out of the user's own Helium
# session (and keeps their settings, history and logins out of the probes).
set -euo pipefail

PORT="${1:-9222}"
PROFILE="${PROFILE:-var/helium-dev}"
APP="${APP:-http://127.0.0.1:8501}"
BROWSER="${BROWSER:-/opt/helium-browser-bin/helium}"

mkdir -p "$PROFILE"
exec "$BROWSER" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE" \
  --no-first-run \
  --no-default-browser-check \
  --window-size=430,940 \
  --window-position=80,40 \
  "$APP"
