#!/bin/bash
# Nib as a server on a Mac: starts with the Mac (nobody has to log in), restarts after a crash
# and is reachable from other devices in the network with a password (see USAGE.md).
#
#   bash autostart_mac.command           set up, or set up again after moving the folder
#   bash autostart_mac.command remove    switch the automatic start off again
cd "$(dirname "$0")" || exit 1
DIR="$PWD"
LABEL="io.github.pedda90.nib"
PLIST="/Library/LaunchDaemons/$LABEL.plist"
LOG="$HOME/Library/Logs/Nib.log"
# python.org's installer puts Python here; a command sent through ssh doesn't look there by itself
export PATH="/usr/local/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin:$PATH"

if [ "$(uname)" != "Darwin" ]; then echo "This script is for macOS."; exit 1; fi
if [ "$(id -u)" = 0 ]; then echo "Please run this without sudo. It asks for the password itself."; exit 1; fi

if [ "$1" != "remove" ]; then
  # first a Python that has everything Nib needs
  PY=""
  for p in "$DIR/.venv/bin/python" python3.13 python3.12 python3.11 python3.14 python3; do
    p="$(command -v "$p")" || continue
    if "$p" -c "import serial, svgelements, numpy" >/dev/null 2>&1; then PY="$p"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "No Python with the needed packages found. Install them with:"
    echo "  python3.13 -m pip install pyserial svgelements numpy"
    exit 1
  fi
  if [ ! -f "$DIR/access.json" ]; then "$PY" server.py --set-password || exit 1; fi
fi

read -r -p "Nib will be restarted now. Make sure no plot is running. Continue? [y/N] " a
case "$a" in y|Y|j|J) ;; *) echo "Nothing was changed."; exit 1 ;; esac

echo "macOS may now ask for your Mac password."
sudo -v || exit 1
sudo launchctl bootout "system/$LABEL" 2>/dev/null
# a Nib started by hand (Terminal, screen) still holds the port: end it, but nothing else
for _ in 1 2 3 4 5; do
  OLD=""
  for pid in $(/usr/sbin/lsof -nP -t -iTCP:8765 -sTCP:LISTEN 2>/dev/null); do
    case "$(ps -o command= -p "$pid")" in *server.py*|*Nib*) OLD="$OLD $pid" ;; esac
  done
  [ -z "$OLD" ] && break
  kill $OLD 2>/dev/null
  sleep 1
done

if [ "$1" = "remove" ]; then
  sudo rm -f "$PLIST"
  echo "Nib no longer starts automatically."
  exit 0
fi

TMP="$(mktemp)" || exit 1
mkdir -p "$HOME/Library/Logs"
"$PY" - "$TMP" "$LABEL" "$PY" "$DIR" "$(id -un)" "$HOME" "$LOG" <<'PYTHON' || exit 1
import plistlib, sys
out, label, py, folder, user, home, log = sys.argv[1:]
with open(out, "wb") as f:
    plistlib.dump({
        "Label": label,
        "ProgramArguments": [py, "-u", folder + "/server.py", "--lan", "--no-browser"],
        "WorkingDirectory": folder,
        "UserName": user,
        "EnvironmentVariables": {"HOME": home, "PATH": home + "/.local/bin:/usr/local/bin:/usr/bin:/bin"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Interactive",       # never slowed down as a background task
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }, f)
PYTHON
sudo install -o root -g wheel -m 644 "$TMP" "$PLIST" || exit 1
rm -f "$TMP"

# the old Nib may take a moment to end
for _ in 1 2 3 4 5; do
  sleep 2
  sudo launchctl bootstrap system "$PLIST" 2>/dev/null && break
done
for _ in $(seq 1 20); do
  sleep 1
  if curl -s -o /dev/null "http://127.0.0.1:8765/"; then
    if [ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: nib-check' "http://127.0.0.1:8765/")" = 303 ]; then
      echo "Done. Nib is running and starts with this Mac from now on."
      echo "Open it on other devices:  http://$(scutil --get LocalHostName).local:8765"
      fdesetup status 2>/dev/null | grep -q "FileVault is On" &&
        echo "Note: FileVault is on, so after a restart somebody has to log in at the Mac first."
      exit 0
    fi
    echo "Port 8765 is used by another program, or Nib runs without network access. See $LOG"
    exit 1
  fi
done
echo "Nib didn't start. The reason should be in $LOG"
exit 1
