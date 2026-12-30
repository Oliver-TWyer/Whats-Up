#!/bin/bash
# Started by the desktop session at login (~/.config/lxsession/LXDE-pi/autostart).
# Keeps the screen on, waits for the server, then runs Chromium full screen, restarting it if it exits.
LOG="$HOME/.cache/whatsup-kiosk.log"
URL="http://localhost:8000/?kiosk=1"
exec >>"$LOG" 2>&1
echo "== kiosk start $(date)"

xset s off
xset s noblank
xset -dpms

until curl -sf -o /dev/null http://localhost:8000/api/config; do sleep 2; done

while true; do
  chromium \
    --kiosk "$URL" \
    --incognito \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --no-first-run \
    --disable-translate \
    --disable-features=Translate,TranslateUI \
    --overscroll-history-navigation=0 \
    --disable-pinch \
    --check-for-update-interval=31536000 \
    --password-store=basic \
    --disable-gpu
  echo "chromium exited ($?) at $(date); restarting"
  sleep 3
done
