#!/bin/bash
# Packages Jazz's Clip Finder for Windows or Linux. Run it on that system (the GitHub workflow does):
#   ./desktop/build.sh
# Windows -> build/out/ClipFinder-Windows-Setup.exe and ClipFinder-Windows-Portable.zip
# Linux   -> build/out/ClipFinder-Linux.AppImage and ClipFinder-Linux.tar.gz
# Each carries its own Python, numpy, OpenCV and ffmpeg.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(cat VERSION)"
PYTHON="${PYTHON:-python}"
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) OS=windows ;; Linux) OS=linux ;; *) echo "Run this on Windows or Linux"; exit 1 ;; esac

"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q -r requirements.txt pyinstaller pillow
[ "$OS" = windows ] && "$PYTHON" -m pip install -q pywebview

rm -rf build/dist build/pyi build/out build/icons
mkdir -p build/out build/icons
"$PYTHON" desktop/make_icons.py mac/assets/icon-1024.png build/icons

ICON=build/icons/icon-256.png
[ "$OS" = windows ] && ICON=build/icons/icon.ico
"$PYTHON" -m PyInstaller --noconfirm --clean --windowed --name ClipFinder --icon "$ICON" \
  --add-data "ui.html:." --add-data "assets:assets" \
  --collect-all imageio_ffmpeg --hidden-import send2trash \
  --distpath build/dist --workpath build/pyi app.py
rm -f ClipFinder.spec

if [ "$OS" = windows ]; then
  # the installer (Inno Setup); a plain zip for running without installing
  ISCC="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
  [ -x "$ISCC" ] || { choco install innosetup -y --no-progress >/dev/null; }
  CF_VERSION="$VERSION" "$ISCC" //Q desktop/windows/installer.iss
  (cd build/dist && powershell -NoProfile -Command "Compress-Archive -Path ClipFinder -DestinationPath ../out/ClipFinder-Windows-Portable.zip -Force")
else
  # AppImage: one file that runs on most Linux desktops
  APPDIR=build/AppDir
  rm -rf "$APPDIR"
  mkdir -p "$APPDIR/usr/lib"
  cp -R build/dist/ClipFinder "$APPDIR/usr/lib/clipfinder"
  cp desktop/linux/AppRun "$APPDIR/AppRun"
  chmod +x "$APPDIR/AppRun"
  cp desktop/linux/jazzs-clip-finder.desktop "$APPDIR/"
  cp build/icons/icon-256.png "$APPDIR/jazzs-clip-finder.png"
  cp build/icons/icon-256.png "$APPDIR/.DirIcon"
  TOOL=build/appimagetool
  [ -x "$TOOL" ] || { curl -fsSL -o "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; chmod +x "$TOOL"; }
  ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" build/out/ClipFinder-Linux.AppImage
  # tarball: unpack anywhere and run ./ClipFinder/ClipFinder (or ./install.sh for a menu entry)
  cp desktop/linux/install.sh build/dist/ClipFinder/install.sh
  cp build/icons/icon-256.png build/dist/ClipFinder/jazzs-clip-finder.png
  tar -czf build/out/ClipFinder-Linux.tar.gz -C build/dist ClipFinder
fi
ls -l build/out
