#!/bin/bash
# Starts Nib on Linux in its own window (from the source code).
# The first start sets up a Python environment and installs what Nib needs (a few minutes).
cd "$(dirname "$0")" || exit 1

if [ ! -x ".venv/bin/python" ]; then
  echo "First start: setting up the Python environment..."
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 not found - install it with your package manager (e.g. sudo apt install python3 python3-venv)."
    exit 1
  fi
  python3 -m venv .venv || { echo "On Debian/Ubuntu: sudo apt install python3-venv"; exit 1; }
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt || { rm -rf .venv; exit 1; }
fi

exec .venv/bin/python app.py
