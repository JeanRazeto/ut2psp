#!/bin/sh
set -e
cd "$(dirname "$0")"

# A download from a browser is flagged by macOS as quarantined, which can block the bundled helpers.
xattr -dr com.apple.quarantine . 2>/dev/null || true

if [ ! -f .venv/.requirements-installed ] || [ ! -x .venv/bin/python ]; then
  python=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14
  if [ ! -x "$python" ]; then
    python=$(command -v python3.14 || true)
  fi
  if [ -z "$python" ]; then
    echo "UT2PSP requires Python 3.14. Install it from https://www.python.org/downloads/macos/ and open Start.command again." >&2
    exit 1
  fi
  echo "First run: setting up UT2PSP (needs an internet connection, about a minute)..."
  rm -rf .venv
  if ! "$python" -m venv .venv || ! .venv/bin/python -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt; then
    rm -rf .venv
    echo "Setup failed. Check your internet connection and open Start.command again." >&2
    exit 1
  fi
  # The bundled ATRAC encoder links to SoundFile's libsndfile at this path.
  mkdir -p _internal
  ln -sfn ../.venv/lib/python3.14/site-packages/_soundfile_data _internal/_soundfile_data
  touch .venv/.requirements-installed
fi

exec .venv/bin/python -m ut2psp "$@"
