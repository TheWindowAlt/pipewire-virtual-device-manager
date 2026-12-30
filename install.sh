#!/bin/sh
# Installs PipeWire Virtual Device Manager.
#
# The application is installed to <prefix>/lib/pipewire-virtual-device-manager
# (the launcher sits next to the pvdm package, so its imports resolve), with a
# symlink in <prefix>/bin and an application shortcut in
# <prefix>/share/applications.
#
# PVDM_PREFIX overrides the installation prefix (defaults to /usr/local).
# DESTDIR stages the install into a package build root (e.g. makepkg),
# without running the desktop database update.
#
# Run as root for a real install, e.g. through KDevelop's Install action, or
# manually with:
#     sudo ./install.sh
set -e

SRC="$(dirname "$(readlink -f "$0")")"
DESTDIR="${DESTDIR:-}"
PREFIX="${PVDM_PREFIX:-/usr/local}"
LIB_DIR="$PREFIX/lib/pipewire-virtual-device-manager"
BIN_LINK="$PREFIX/bin/pipewire-virtual-device-manager"
DESKTOP_DIR="$PREFIX/share/applications"

install -d "$DESTDIR$LIB_DIR" "$DESTDIR$PREFIX/bin" "$DESTDIR$DESKTOP_DIR"
rm -rf "$DESTDIR$LIB_DIR/pvdm"
cp -r "$SRC/pvdm" "$DESTDIR$LIB_DIR/pvdm"
find "$DESTDIR$LIB_DIR/pvdm" -name __pycache__ -prune -exec rm -rf {} +
install -m 755 "$SRC/pipewire-virtual-device-manager.py" \
    "$DESTDIR$LIB_DIR/pipewire-virtual-device-manager.py"
ln -sfn "$LIB_DIR/pipewire-virtual-device-manager.py" "$DESTDIR$BIN_LINK"

cat > "$DESTDIR$DESKTOP_DIR/pipewire-virtual-device-manager.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PipeWire Virtual Device Manager
GenericName=Virtual Device Manager
Comment=Create and manage PipeWire combine sinks
Exec=$BIN_LINK
Icon=audio-card
Categories=AudioVideo;Audio;Mixer;
Keywords=pipewire;audio;sound;combine;sink;virtual;
Terminal=false
StartupWMClass=pipewire-virtual-device-manager
EOF

if [ -z "$DESTDIR" ]; then
    command -v update-desktop-database >/dev/null 2>&1 \
        && update-desktop-database "$DESKTOP_DIR"
fi

echo "Installed: $DESTDIR$BIN_LINK"
echo "Installed: $DESTDIR$DESKTOP_DIR/pipewire-virtual-device-manager.desktop"
