#!/bin/sh
# Install the Qareeb Linux client as ~/.local/bin/qareeb.
#
#   curl -fsSL https://raw.githubusercontent.com/praain/qareeb/main/linux/install.sh | sh
#
# or from a checkout:  ./linux/install.sh
set -eu

RAW="https://raw.githubusercontent.com/praain/qareeb/main/linux/qareeb.py"
DEST="${HOME}/.local/bin"

command -v python3 >/dev/null 2>&1 || {
    echo "python3 is required and was not found" >&2
    exit 1
}
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' || {
    echo "python3 3.7 or newer is required" >&2
    exit 1
}

mkdir -p "$DEST"

here="$(dirname "$0" 2>/dev/null || echo .)"
if [ -f "$here/qareeb.py" ]; then
    cp "$here/qareeb.py" "$DEST/qareeb"
elif command -v curl >/dev/null 2>&1; then
    curl -fsSL "$RAW" -o "$DEST/qareeb"
elif command -v wget >/dev/null 2>&1; then
    wget -qO "$DEST/qareeb" "$RAW"
else
    echo "need curl or wget to download the client" >&2
    exit 1
fi

chmod +x "$DEST/qareeb"
echo "installed: $DEST/qareeb"
echo "check it with: qareeb --version"

case ":${PATH}:" in
    *":$DEST:"*) ;;
    *)
        echo
        echo "note: $DEST is not on your PATH yet. Add this line to ~/.bashrc:"
        echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        echo "then open a new terminal."
        ;;
esac
