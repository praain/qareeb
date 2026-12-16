#!/bin/sh
# Install Qareeb on Linux: the desktop window (qareeb-gui) and the command-line
# client (qareeb).
#
#   curl -fsSL https://raw.githubusercontent.com/praain/qareeb/main/linux/install.sh | sh
#
# or from a checkout:  ./linux/install.sh
set -eu

RAW="https://raw.githubusercontent.com/praain/qareeb/main/linux"
DEST="${HOME}/.local/bin"
APPS="${HOME}/.local/share/applications"

command -v python3 >/dev/null 2>&1 || {
    echo "python3 is required and was not found" >&2
    exit 1
}
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' || {
    echo "python3 3.7 or newer is required" >&2
    exit 1
}

mkdir -p "$DEST" "$APPS"

here="$(dirname "$0" 2>/dev/null || echo .)"

fetch() {
    if [ -f "$here/$1" ]; then
        cp "$here/$1" "$2"
    elif command -v curl >/dev/null 2>&1; then
        curl -fsSL "$RAW/$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$2" "$RAW/$1"
    else
        echo "need curl or wget to download $1" >&2
        exit 1
    fi
}

fetch qareeb.py "$DEST/qareeb"
fetch qareeb_gui.py "$DEST/qareeb-gui"
chmod +x "$DEST/qareeb" "$DEST/qareeb-gui"

cat > "$APPS/qareeb.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=قريب
Name[en]=Qareeb
Comment=محادثة وإرسال ملفات مع الموبايل على نفس الشبكة
Comment[en]=Messages and files with the phone on the same network
Exec=$DEST/qareeb-gui
Icon=network-wireless
Terminal=false
Categories=Network;Chat;InstantMessaging;
StartupNotify=true
DESKTOP

echo "installed:"
echo "  $DEST/qareeb-gui   the window (also in your applications menu as قريب)"
echo "  $DEST/qareeb       the command-line client"

case ":${PATH}:" in
    *":$DEST:"*) ;;
    *)
        echo
        echo "note: $DEST is not on your PATH yet. Add this line to ~/.bashrc:"
        echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        echo "then open a new terminal."
        ;;
esac
