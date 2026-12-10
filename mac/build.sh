#!/bin/bash
# Builds "Jazz's Clip Finder.app" and its installer "build/Jazz's Clip Finder.dmg" for one kind of Mac.
#   ./mac/build.sh                    for this Mac's chip
#   ARCH=arm64 ./mac/build.sh         Apple silicon      ARCH=x86_64 ./mac/build.sh   Intel
#   ./mac/build.sh --install          also put the app in /Applications
# The app carries its own Python (python-build-standalone) with numpy, OpenCV and ffmpeg (imageio-ffmpeg),
# so the Mac it runs on needs nothing else. Works on either kind of Mac: the libraries are downloaded
# for the chip being built for, not the one building.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ARCH="${ARCH:-$(uname -m)}"
NAME="Jazz's Clip Finder"
LABEL="com.jazzcallshome.clipfinder"
PYVER="3.12"
PBS_TAG="20261210"       # python-build-standalone release
PBS_PY="3.12.16"
OUT="$ROOT/build/mac-$ARCH"
APP="$OUT/$NAME.app"
DMG="$ROOT/build/$NAME.dmg"
CACHE="$ROOT/build/cache"

case "$ARCH" in
  arm64)  TRIPLE="aarch64-apple-darwin"; WHEEL_PLAT="macosx_13_0_arm64"; SWIFT_TARGET="arm64-apple-macos13.0" ;;
  x86_64) TRIPLE="x86_64-apple-darwin";  WHEEL_PLAT="macosx_13_0_x86_64"; SWIFT_TARGET="x86_64-apple-macos13.0" ;;
  *) echo "ARCH must be arm64 or x86_64"; exit 1 ;;
esac
echo "Building $NAME for ${ARCH}…"
rm -rf "$OUT"
mkdir -p "$OUT" "$CACHE"
RES="$APP/Contents/Resources"
mkdir -p "$APP/Contents/MacOS" "$RES/engine/assets"

# 1. Python runtime
TAR="cpython-$PBS_PY+$PBS_TAG-$TRIPLE-install_only.tar.gz"
[ -f "$CACHE/$TAR" ] || curl -fsSL -o "$CACHE/$TAR" \
  "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/$TAR"
tar -xzf "$CACHE/$TAR" -C "$RES"          # -> Resources/python
PY="$RES/python"
LIB="$PY/lib/python$PYVER"
# trim what the app never uses (tests, Tk, headers, docs)
rm -rf "$LIB/test" "$LIB/idlelib" "$LIB/tkinter" "$LIB/turtledemo" "$LIB/ensurepip" "$LIB/lib2to3" \
  "$LIB/pydoc_data" "$LIB"/config-* "$LIB"/lib-dynload/_tkinter* "$PY/include" "$PY/share" \
  "$PY"/lib/libtcl* "$PY"/lib/libtk* "$PY"/lib/tcl* "$PY"/lib/tk* "$PY"/lib/itcl* "$PY"/lib/thread*
rm -rf "$LIB"/site-packages/pip "$LIB"/site-packages/pip-*
find "$PY" -name "__pycache__" -type d -prune -exec rm -rf {} +

# 2. numpy, OpenCV, ffmpeg, send2trash, as built for this chip
TOOLS="$CACHE/tools"
[ -x "$TOOLS/bin/pip" ] || { python3 -m venv "$TOOLS" && "$TOOLS/bin/pip" install -q --upgrade pip; }
"$TOOLS/bin/pip" install -q --no-compile --only-binary=:all: --platform "$WHEEL_PLAT" \
  --python-version "$PYVER" --implementation cp --target "$LIB/site-packages" -r "$ROOT/requirements.txt"
find "$LIB/site-packages" \( -name "tests" -o -name "__pycache__" \) -type d -prune -exec rm -rf {} +
find "$LIB/site-packages" -name "*.pyi" -delete
rm -rf "$LIB/site-packages/bin"

# 3. the app: Swift window + engine
swiftc -O -swift-version 5 -target "$SWIFT_TARGET" -framework Cocoa -framework WebKit \
  "$ROOT/mac/ClipFinder.swift" -o "$APP/Contents/MacOS/ClipFinder"
cp "$ROOT/app.py" "$ROOT/engine.py" "$ROOT/ui.html" "$RES/engine/"
cp "$ROOT/assets/"* "$RES/engine/assets/"

# icon: every size macOS wants, from the 1024px render of mac/assets/icon.svg
ICONSET="$OUT/AppIcon.iconset"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$ROOT/mac/assets/icon-1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ROOT/mac/assets/icon-1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/AppIcon.icns"
rm -rf "$ICONSET"

VERSION="$(cat "$ROOT/VERSION" 2>/dev/null || echo 1.0)"
WHY="Clip Finder reads the videos you choose and saves the clips it finds next to them."
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleExecutable</key><string>ClipFinder</string>
  <key>CFBundleIdentifier</key><string>$LABEL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Made with love by Jazz Calls Home + Claude</string>
  <key>NSDesktopFolderUsageDescription</key><string>$WHY</string>
  <key>NSDocumentsFolderUsageDescription</key><string>$WHY</string>
  <key>NSDownloadsFolderUsageDescription</key><string>$WHY</string>
  <key>NSRemovableVolumesUsageDescription</key><string>$WHY</string>
  <key>NSNetworkVolumesUsageDescription</key><string>$WHY</string>
</dict>
</plist>
EOF

# precompile the engine and libraries so it starts fast (the app never writes into itself)
if "$PY/bin/python3" -c "" 2>/dev/null; then
  "$PY/bin/python3" -s -E -m compileall -q -j 0 "$LIB" "$RES/engine" >/dev/null 2>&1 || true
fi

# ad-hoc signature: every binary inside first, then the app
find "$RES" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0 | while IFS= read -r -d '' f; do
  file -b "$f" | grep -q "Mach-O" && codesign --force --sign - "$f" >/dev/null 2>&1 || true
done
codesign --force --sign - "$APP"
codesign --verify --deep "$APP"
echo "Built $APP ($(du -sh "$APP" | cut -f1))"

# 4. the installer: open it, drag the app onto Applications
STAGE="$OUT/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
CHIP=$([ "$ARCH" = arm64 ] && echo "Apple silicon (M1 and later)" || echo "Intel")
sed "s/@CHIP@/$CHIP/" "$ROOT/mac/ReadMeFirst.txt" > "$STAGE/Read Me First.txt"
rm -f "$DMG"
hdiutil create -volname "$NAME" -srcfolder "$STAGE" -ov -format UDZO -fs HFS+ "$DMG" >/dev/null
rm -rf "$STAGE"
echo "Made $DMG ($(du -h "$DMG" | cut -f1))"

if [ "${1:-}" = "--install" ]; then
  osascript -e "tell application id \"$LABEL\" to quit" 2>/dev/null || true
  sleep 1
  rm -rf "/Applications/$NAME.app"
  cp -R "$APP" "/Applications/"
  echo "Installed /Applications/$NAME.app"
fi
