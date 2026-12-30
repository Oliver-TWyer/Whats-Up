#!/bin/bash
# Run ON THE PI: puts back the normal desktop and removes the service + power permission.
set -uo pipefail
AUTOSTART="$HOME/.config/lxsession/LXDE-pi/autostart"
sudo systemctl disable --now whatsup.service 2>/dev/null
sudo rm -f /etc/systemd/system/whatsup.service /etc/sudoers.d/whatsup-shutdown \
  /usr/lib/systemd/system-shutdown/whatsup-goodbye
sudo rm -rf /usr/local/share/whatsup
sudo systemctl daemon-reload
if [ -f "$AUTOSTART.before-whatsup" ]; then
  mv "$AUTOSTART.before-whatsup" "$AUTOSTART"
else
  rm -f "$AUTOSTART"      # falls back to the system default desktop
fi
echo "Removed. Reboot to get the normal desktop back: sudo reboot"
