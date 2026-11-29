#!/bin/bash
# Builds Nib for Linux into dist/Nib (a folder with the program "Nib" and its libraries)
# and packs it as dist/Nib-linux.tar.gz.
# Settings (settings.json) and the resume point (job_state.json) are stored in ~/.config/Nib.
cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"

fail() { echo "Build failed."; exit 1; }

if pgrep -x Nib >/dev/null; then
  echo "Nib is still running - please quit it first, then run this again."
  fail
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/3] Setting up a Python environment (first run only)..."
  command -v python3 >/dev/null 2>&1 || { echo "Python 3 not found - install it with your package manager (e.g. sudo apt install python3 python3-venv)."; fail; }
  python3 -m venv .venv || { echo "Creating the environment failed - on Debian/Ubuntu: sudo apt install python3-venv"; fail; }
else
  echo "[1/3] Python environment found."
fi

echo "[2/3] Installing/checking packages (the first run can take a few minutes)..."
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller || fail

echo "[3/3] Building Nib (about a minute)..."
# Nib only needs Qt's window with the web view: leave out the other Qt modules (3D, multimedia,
# QML, sensors, ...), which would add a few hundred MB.
EXCLUDE=""
for m in Qt3DAnimation Qt3DCore Qt3DExtras Qt3DInput Qt3DLogic Qt3DRender QtBluetooth QtCharts \
         QtDataVisualization QtDesigner QtHelp QtMultimedia QtMultimediaWidgets QtNfc QtPdf \
         QtPdfWidgets QtQml QtQuick QtQuick3D QtQuickWidgets QtRemoteObjects QtSensors QtSerialPort \
         QtSpatialAudio QtSql QtStateMachine QtSvg QtSvgWidgets QtTest QtTextToSpeech QtWebEngineQuick \
         QtWebSockets QtXml; do
  EXCLUDE="$EXCLUDE --exclude-module PyQt6.$m --exclude-module qtpy.$m"
done
# --onedir: starts much faster than a single file, because Qt doesn't have to be unpacked first
# shellcheck disable=SC2086
.venv/bin/python -m PyInstaller --noconfirm --clean --onedir --windowed --log-level ERROR \
  --name Nib \
  --add-data "$HERE/web:web" \
  --exclude-module mockgrbl_tests --exclude-module tkinter $EXCLUDE \
  --distpath "$HERE/dist" --workpath "$HERE/build/linux" --specpath "$HERE/build/linux" \
  app.py || fail

# Qt's interface translations aren't used (Nib's interface is HTML); of the web view's
# translations only English is needed
QT="$HERE/dist/Nib/_internal/PyQt6/Qt6"
rm -f "$QT"/translations/*.qm
find "$QT/translations/qtwebengine_locales" -name '*.pak' ! -name 'en-US.pak' -delete 2>/dev/null

tar -czf "$HERE/dist/Nib-linux.tar.gz" -C "$HERE/dist" Nib || fail

echo
echo "Done: dist/Nib/Nib (start it with ./dist/Nib/Nib) and dist/Nib-linux.tar.gz"
