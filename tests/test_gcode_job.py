"""Plotting a loaded G-code file: its lines reach the plotter unchanged, and a plot can
continue at a stroke.

Run with:  python -m pytest tests
"""
import pytest

from conftest import wait
import server as S

GCODE = b"""; square and a line, pen on Z
G21
G90
G1 Z0.5 F1000
G0 X5 Y5
G1 Z5
G1 X15 Y5 F3000
G1 X15 Y15
G1 Z0.5
G0 X30 Y5
G1 Z5
G1 X40 Y5 F3000
G1 Z0.5
"""


@pytest.fixture
def app(machine, monkeypatch, tmp_path):
    m, _ = machine
    for name in ("SETTINGS_FILE", "JOBSTATE_FILE", "MEMORY_FILE"):
        monkeypatch.setattr(S, name, str(tmp_path / f"{name}.json"))
    a = S.App()
    a.settings["machine"].update({"z_up": 0.5, "z_down": 5.0, "invert_x": False, "invert_y": False,
                                  "swap_xy": False, "limits_on": False})
    a.machine = m
    m.zero_set = True
    return a


def sent(m):
    return [line for _, kind, line in m._raw if kind == "tx"]


def run(app, body):
    n0 = len(sent(app.machine))
    r = app.start_job({"layers": ["L0"], **body})
    assert r == {"ok": True}, r
    assert wait(lambda: app.job.state == "done", 20), app.job.message
    return sent(app.machine)[n0:]


def test_gcode_doc(app):
    out = app.upload("test.gcode", GCODE)
    d = out["doc"]
    assert d["gcode"] and d["resumable"]
    assert d["layers"][0]["count"] == 2
    assert d["bbox"] == [5, 5, 40, 15]
    assert app.process({"preset": "standard"})["doc"]["layers"][0]["count"] == 2   # unchanged


def test_lines_sent_unchanged(app):
    app.upload("test.gcode", GCODE)
    lines = run(app, {"place": {"x": 99, "y": 99, "scale": 3, "rotate": 90}, "reverse": True})
    assert lines == [l for l in GCODE.decode().splitlines() if l and not l.startswith(";")]


def test_resume_at_second_stroke(app):
    app.upload("test.gcode", GCODE)
    lines = run(app, {"start_layer": 0, "start_path": 1})
    assert lines == ["G21", "G90", "G1 Z0.5", "F3000",          # state, pen up, feed
                     "G0 X30 Y5", "G1 Z5", "G1 X40 Y5 F3000", "G1 Z0.5"]


def test_relative_file_only_from_start(app):
    app.upload("rel.nc", b"G91\nG0 X5 Y5\nG1 X5 Y0 F1000\nG0 X5 Y0\nG1 X5 Y0\n")
    r = app.start_job({"layers": ["L0"], "start_path": 1})
    assert "only be plotted from the start" in r["error"]


def test_svg_after_gcode_is_normal_again(app):
    app.upload("test.gcode", GCODE)
    out = app.upload("a.svg", b'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" '
                              b'viewBox="0 0 10 10"><line x1="0" y1="0" x2="10" y2="10" stroke="#000"/></svg>')
    assert not out["doc"].get("gcode") and app.gcode is None
