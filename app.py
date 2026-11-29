"""Nib in its own program window (no browser).

Starts the Nib server in the background and shows the interface in a
program window: Edge WebView2 on Windows (built into Windows 11), the system
WebKit on macOS, Qt WebEngine on Linux. Closing the window quits Nib. If a plot
is running, the user is asked first. If no window can be opened (e.g. Linux
without the Qt libraries), Nib opens in the browser instead.

build_exe.bat builds Nib.exe from this file, build_app.command builds Nib.app,
build_linux.sh builds the Linux version.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import traceback
import webbrowser

import webview

import server as S


def _log_to_file():
    """Without a console window, output goes to nib.log next to the exe."""
    if sys.stdout is None or sys.stderr is None:
        f = open(os.path.join(S.DATA, "nib.log"), "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def _mac_dialog(title, text, buttons, default, icon):
    """Native macOS dialog via AppleScript. Title and text are passed as arguments, never
    pasted into the script. Returns the clicked button ("" if the dialog failed)."""
    script = ("on run argv\n"
              f"display dialog (item 2 of argv) with title (item 1 of argv) "
              f"buttons {{{', '.join(chr(34) + b + chr(34) for b in buttons)}}} "
              f"default button \"{default}\" with icon {icon}\n"
              "end run")
    r = subprocess.run(["osascript", "-e", script, title, text], capture_output=True, text=True)
    return r.stdout.strip().removeprefix("button returned:") if r.returncode == 0 else ""


def _linux_dialog(kind, title, text):
    """Dialog via zenity (GNOME etc.) or kdialog (KDE). kind: "question" or "error".
    Returns True for "Yes"/"OK", False for "No", None if neither tool is installed."""
    if shutil.which("zenity"):
        cmd = ["zenity", f"--{kind}", "--title", title, "--text", text, "--no-markup"]
        if kind == "question":
            cmd += ["--default-cancel", "--ok-label", "Yes", "--cancel-label", "No"]
    elif shutil.which("kdialog"):
        cmd = ["kdialog", "--title", title, "--warningyesno" if kind == "question" else "--error", text]
    else:
        return None
    try:
        return subprocess.run(cmd, capture_output=True).returncode == 0
    except OSError:
        return None


def _ask(title, text):
    """Yes/no question as a normal system dialog. Defaults to "No"."""
    if sys.platform == "win32":
        MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2, MB_TOPMOST, IDYES = 0x4, 0x30, 0x100, 0x40000, 6
        return ctypes.windll.user32.MessageBoxW(None, text, title,
                                                MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST) == IDYES
    if sys.platform == "darwin":
        return _mac_dialog(title, text, ["No", "Yes"], "No", "caution") == "Yes"
    answer = _linux_dialog("question", title, text)
    return True if answer is None else answer       # no dialog available: closing wins


def _error(title, text):
    print(f"{title}: {text}", file=sys.stderr)
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    elif sys.platform == "darwin":
        _mac_dialog(title, text, ["OK"], "OK", "stop")
    else:
        _linux_dialog("error", title, text)


def _run_in_browser(srv, url):
    """Fallback without a program window: open Nib in the browser. Like server.py, Nib
    exits once the browser tab is closed (never in the middle of a plot)."""
    print(f"No program window available – opening Nib in the browser: {url}")
    webbrowser.open(url)
    S.watchdog(srv)                   # returns once the tab is closed and no plot is running


def main():
    _log_to_file()
    try:
        srv = S.make_server(S.PORT, fallback=True)
    except Exception as e:
        _error("Nib", f"Nib could not start:\n{e}")
        return
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Nib running at http://127.0.0.1:{port}/")

    win = webview.create_window(
        "Nib", f"http://127.0.0.1:{port}/",
        width=1600, height=1000, min_size=(1100, 700),
        maximized=True, background_color="#121110", text_select=True)

    def on_closing():
        if S._job_busy():
            if not _ask("Quit Nib?",
                        "A plot is running.\n\nQuit anyway? The plot will be aborted; "
                        "the position is saved so you can resume later."):
                return False          # keep the window open
            try:
                m = S.APP.settings["machine"]
                job = S.APP.job
                job.abort(m["z_up"], m["z_feed"])
                S.APP.save_progress(job, force=True)
            except Exception:
                traceback.print_exc()
        return True

    win.events.closing += on_closing

    # browser storage (layout, reference point, step size) kept permanently next to the exe
    storage = os.path.join(S.DATA, "webview_data")
    old = os.path.join(S.DATA, "fensterdaten")          # folder name used by older versions
    if os.path.isdir(old) and not os.path.exists(storage):
        try:
            os.rename(old, storage)
        except OSError:
            storage = old
    gui = {"win32": "edgechromium", "darwin": None}.get(sys.platform, "qt")
    try:
        try:
            webview.start(private_mode=False, storage_path=storage, gui=gui)
        except Exception:
            if sys.platform in ("win32", "darwin"):
                raise
            traceback.print_exc()
            _run_in_browser(srv, f"http://127.0.0.1:{port}/")
    finally:
        try:
            S.APP.machine.disconnect()
        except Exception:
            pass
        srv.shutdown()


if __name__ == "__main__":
    main()
