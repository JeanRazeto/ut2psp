#!/bin/sh
# Run ut2psp from a source checkout, using the Python 3.14 virtualenv in .venv (see README).
DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHONPATH="$DIR" exec "$DIR/.venv/bin/python" -s -m ut2psp "$@"
