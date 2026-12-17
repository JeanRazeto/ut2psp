#!/bin/sh
# Runs INSIDE python:3.14-slim-bookworm (linux/amd64): builds the one-file Linux app from /src into /out.
set -e
apt-get update -qq && apt-get install -y -qq binutils >/dev/null
python -m venv /tmp/v && . /tmp/v/bin/activate
pip install -q --only-binary=:all: -r /src/requirements.txt pyinstaller
cd /tmp && rm -rf work && mkdir work && cd work
cp -r /src/ut2psp /src/packaging . 2>/dev/null || true
pyinstaller --noconfirm --onefile --name UT2PSP --paths . \
  --hidden-import PIL.Image --hidden-import PIL.PngImagePlugin --hidden-import numpy \
  --collect-all soundfile --exclude-module tkinter --exclude-module matplotlib \
  packaging/launcher.py >/tmp/pyi.log 2>&1 || { tail -30 /tmp/pyi.log; exit 1; }
./dist/UT2PSP selftest
cp dist/UT2PSP /out/UT2PSP-linux-x86_64
