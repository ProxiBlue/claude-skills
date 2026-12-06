#!/usr/bin/env bash
# Open a site's dedicated Chrome profile in a normal window so the OWNER logs in once.
#   login.sh <profile-dir> <url> [port]
# The runner reuses this window over 127.0.0.1:<port> while it is open, and starts a headless
# copy of the same profile when it is closed. --password-store=basic is required: cron has no
# desktop keyring, and Chrome silently drops cookies it cannot decrypt (looks like a logout).
# Never open this profile without that flag.
set -euo pipefail
PROFILE="${1:?profile dir}"; URL="${2:?url}"; PORT="${3:-9333}"
CHROME="${SITE_CHROME:-$(command -v google-chrome || command -v chromium || command -v chromium-browser)}"
mkdir -p "$PROFILE"; chmod 700 "$PROFILE"
if curl -sf --max-time 2 "http://127.0.0.1:$PORT/json/version" >/dev/null; then
  echo "A Chrome already serves 127.0.0.1:$PORT (close it first if it is not this site's)"; exit 0
fi
nohup "$CHROME" --user-data-dir="$PROFILE" --password-store=basic \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port="$PORT" \
  --no-first-run --no-default-browser-check --new-window "$URL" >/dev/null 2>&1 &
disown
echo "Opened $URL in profile $PROFILE (debug port 127.0.0.1:$PORT). The owner logs in there once."
