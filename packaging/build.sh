#!/bin/sh
# Build a replaceable-library app folder for THIS operating system.
# Needs Python 3.14 (same as the preprocessor exe) in .venv:  python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt pyinstaller
set -e
cd "$(dirname "$0")/.."
export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$PWD/build/pyinstaller-cache}"
.venv/bin/pyinstaller --noconfirm --onedir --name UT2PSP --distpath build/dist --workpath build/pyinstaller --specpath build/spec \
  --paths . --hidden-import PIL.Image --hidden-import PIL.PngImagePlugin --hidden-import numpy --collect-all soundfile \
  --exclude-module tkinter --exclude-module matplotlib packaging/launcher.py
./build/dist/UT2PSP/UT2PSP selftest
echo "Built build/dist/UT2PSP (keep the whole folder together)"
