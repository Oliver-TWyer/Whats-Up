#!/bin/bash
# Run ON THE PI from the project folder:  bash deploy/install.sh
# Safe to re-run. Undo with:              bash deploy/uninstall.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
AUTOSTART="$HOME/.config/lxsession/LXDE-pi/autostart"
fill() { sed -e "s|@USER@|$USER_NAME|g" -e "s|@DIR@|$DIR|g" "$1"; }

if [ ! -f "$DIR/config.toml" ]; then
  cp "$DIR/config.example.toml" "$DIR/config.toml"
  echo "== Created config.toml from the example: edit [home] and [weather] to your location"
fi

echo "== Python packages"
[ -d "$DIR/.venv" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade -q pip
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

echo "== Server service"
fill "$DIR/deploy/whatsup.service" | sudo tee /etc/systemd/system/whatsup.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable whatsup.service
sudo systemctl restart whatsup.service

echo "== Power-button permission"
tmp="$(mktemp)"
fill "$DIR/deploy/sudoers-whatsup" > "$tmp"
sudo visudo -cf "$tmp"                      # refuse to install a broken sudoers file
sudo install -m 0440 -o root -g root "$tmp" /etc/sudoers.d/whatsup-shutdown
rm -f "$tmp"

echo "== Final 'Safe to unplug' / 'Restarting' screens"
sudo install -d /usr/local/share/whatsup
sudo install -m 0644 "$DIR/deploy/screens/off.raw" "$DIR/deploy/screens/restart.raw" /usr/local/share/whatsup/
sudo install -m 0755 "$DIR/deploy/whatsup-goodbye" /usr/lib/systemd/system-shutdown/whatsup-goodbye

echo "== Kiosk autostart"
chmod +x "$DIR/deploy/kiosk.sh"
mkdir -p "$(dirname "$AUTOSTART")"
if [ -f "$AUTOSTART" ] && ! grep -q "deploy/kiosk.sh" "$AUTOSTART"; then
  cp "$AUTOSTART" "$AUTOSTART.before-whatsup"
  echo "   (saved your previous autostart as $AUTOSTART.before-whatsup)"
fi
fill "$DIR/deploy/autostart" > "$AUTOSTART"

echo
echo "Done. Server: $(systemctl is-active whatsup.service). Reboot to start the kiosk: sudo reboot"
