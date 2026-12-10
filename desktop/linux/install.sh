#!/bin/sh
# Adds Jazz's Clip Finder to your applications menu, pointing at this folder.
# Run it from inside the unpacked ClipFinder folder:  ./install.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$APPS" "$ICONS"
cp "$HERE/jazzs-clip-finder.png" "$ICONS/"
cat > "$APPS/jazzs-clip-finder.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Jazz's Clip Finder
Comment=Pulls the most striking 4-6 second shots out of your footage
Exec="$HERE/ClipFinder" %F
Icon=jazzs-clip-finder
Categories=AudioVideo;Video;
Terminal=false
EOF
echo "Added Jazz's Clip Finder to your applications menu."
