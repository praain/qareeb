#!/bin/sh
# Remove Qareeb from this account. Nothing else on the system is touched.
set -eu
rm -f "${HOME}/.local/bin/qareeb" "${HOME}/.local/bin/qareeb-gui" \
      "${HOME}/.local/share/applications/qareeb.desktop" \
      "${HOME}/.local/share/icons/hicolor/512x512/apps/qareeb.png"
echo "Qareeb removed. Settings stay in ~/.config/qareeb if you want to delete them too:"
echo "  rm -rf ~/.config/qareeb"
