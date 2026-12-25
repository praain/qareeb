#!/bin/sh
# Remove Qareeb from this account. Nothing else on the system is touched.
set -eu
rm -f "${HOME}/.local/bin/qareeb" "${HOME}/.local/bin/qareeb-gui" \
      "${HOME}/.local/bin/qareeb_net.py" "${HOME}/.local/bin/qareeb_wifi.py" \
      "${HOME}/.local/bin/qareeb_secure.py" "${HOME}/.local/bin/qareeb_registry.py" \
      "${HOME}/.local/bin/qareeb_transfer.py" "${HOME}/.local/bin/qareeb_events.py" \
      "${HOME}/.local/share/applications/qareeb.desktop" \
      "${HOME}/.local/share/icons/hicolor/512x512/apps/qareeb.png"
echo "Qareeb removed. Settings stay in ~/.config/qareeb if you want to delete them too:"
echo "  rm -rf ~/.config/qareeb"
