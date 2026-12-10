#!/bin/bash
# Runs Clip Finder straight from this folder, in your browser (for trying changes without building the app).
cd "$(dirname "$0")" || exit 1
if ! .venv/bin/python -c "import cv2, numpy, imageio_ffmpeg, send2trash" >/dev/null 2>&1; then
  echo "Setting up (first run only)…"
  rm -rf .venv
  python3 -m venv .venv && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -q -r requirements.txt \
    || { echo "Setup failed - check your internet connection."; read -r; exit 1; }
fi
exec .venv/bin/python app.py
