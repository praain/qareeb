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
ICONS="${HOME}/.local/share/icons/hicolor/512x512/apps"

command -v python3 >/dev/null 2>&1 || {
    echo "python3 is required and was not found" >&2
    exit 1
}
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' || {
    echo "python3 3.7 or newer is required" >&2
    exit 1
}

mkdir -p "$DEST" "$APPS" "$ICONS"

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

# Every module the window loads beside itself. Each one is optional to the code
# (a missing module makes its feature say so instead of crashing), which is
# exactly why leaving one out of the install is easy to miss: the app still
# starts, and quietly loses that feature. Adding a module to the repository
# means adding it to this list.
MODULES="qareeb_net qareeb_wifi qareeb_secure qareeb_registry qareeb_transfer qareeb_events"
for module in $MODULES; do
    fetch "$module.py" "$DEST/$module.py"
done
chmod +x "$DEST/qareeb" "$DEST/qareeb-gui"

# The app's own icon, when the repository has it. Without it the entry keeps a
# stock network icon rather than pointing at a file that is not there.
icon=""
if [ -f "$here/qareeb.png" ]; then
    cp "$here/qareeb.png" "$ICONS/qareeb.png" && icon="qareeb"
elif command -v curl >/dev/null 2>&1 && curl -fsSL "$RAW/qareeb.png" -o "$ICONS/qareeb.png" 2>/dev/null; then
    icon="qareeb"
elif command -v wget >/dev/null 2>&1 && wget -qO "$ICONS/qareeb.png" "$RAW/qareeb.png" 2>/dev/null; then
    icon="qareeb"
fi
if [ -n "$icon" ]; then
    chmod 644 "$ICONS/qareeb.png"
else
    rm -f "$ICONS/qareeb.png"
    icon="network-wireless"
fi

cat > "$APPS/qareeb.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=قريب
Name[en]=Qareeb
Comment=محادثة وإرسال ملفات مع الموبايل على نفس الشبكة
Comment[en]=Messages and files with the phone on the same network
Exec=$DEST/qareeb-gui
Icon=$icon
Terminal=false
Categories=Network;Chat;InstantMessaging;
StartupNotify=true
DESKTOP

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "installed:"
echo "  $DEST/qareeb-gui   the window (also in your applications menu as قريب)"
echo "  $DEST/qareeb       the command-line client"
for module in $MODULES; do
    if [ -f "$DEST/$module.py" ]; then
        echo "  $DEST/$module.py"
    else
        echo "  MISSING: $module.py" >&2
    fi
done
if [ "$icon" = "qareeb" ]; then
    echo "  $ICONS/qareeb.png  the icon in your applications menu"
fi

case ":${PATH}:" in
    *":$DEST:"*) ;;
    *)
        echo
        echo "note: $DEST is not on your PATH yet. Add this line to ~/.bashrc:"
        echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        echo "then open a new terminal."
        ;;
esac
