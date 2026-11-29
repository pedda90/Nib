"""Reading finished G-code files: strokes for the preview, chunks for resuming.

Run with:  python -m pytest tests
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gcodeload as GL  # noqa: E402

M = {"z_up": 0.5, "z_down": 5.0, "invert_x": False, "invert_y": False, "swap_xy": False}

# like Nib's own G-code: pen on Z, G1 for everything
Z_FILE = b"""; made by hand
G21
G90
G1 Z0.5 F6000
G1 X10 Y10 F12000
G1 Z5 F6000
G1 X20 Y10 F6000
G1 X20 Y20
G1 Z0.5 F6000
G1 X50 Y50 F12000 (travel)
G1 Z5 F6000
G1 X60 Y50 F6000
G1 Z0.5 F6000
"""

# like vpype-gcode's default profile: no Z, G0 travels, G1 draws
G0G1_FILE = b"""G21
G90
G0 X10 Y10
G1 X20 Y10 F3000
G1 X20 Y20
G0 X50 Y50
G1 X60 Y50
"""

# servo pen: M3 S… down, M5 up
M3_FILE = b"""G21
G90
M5
G0 X10 Y10
M3 S1000
G1 X20 Y10 F3000
M5
G0 X30 Y30
M3 S1000
G4 P0.2
M5
"""


def test_z_file_strokes_and_chunks():
    f = GL.load_gcode(Z_FILE, M)
    assert f.pen_by == "z"
    assert f.strokes == [[(10, 10), (20, 10), (20, 20)], [(50, 50), (60, 50)]]
    assert f.lines[0] == "G21"                                   # comment line removed
    assert f.lines[8] == "G1 X50 Y50 F12000"                     # inline comment removed
    assert f.chunk_start == [0, 8]                               # chunk 2 starts after the pen-up
    assert f.resume_lines(1) == ["G21", "G90", "G1 Z0.5 F6000", "F6000"]
    assert f.chunk_of(9) == 1 and f.chunk_of(3) == 0
    assert f.z_values == {0.5, 5.0}
    assert f.resumable


def test_g0g1_file():
    f = GL.load_gcode(G0G1_FILE, M)
    assert f.pen_by == "g0g1"
    assert f.strokes == [[(10, 10), (20, 10), (20, 20)], [(50, 50), (60, 50)]]
    assert f.chunk_start == [0, 5]                               # starts at the G0 travel
    assert f.resume_lines(1) == ["G21", "G90", "F3000"]
    assert any("G1 moves count as drawing" in w for w in f.warnings)


def test_feed_only_line_doesnt_split_a_g0g1_stroke():
    f = GL.load_gcode(b"G0 X0 Y0\nG1 X10 Y0 F1000\nG1 F2000\nG1 X10 Y10\n", M)
    assert f.strokes == [[(0, 0), (10, 0), (10, 10)]]


def test_m3_file_and_dot():
    f = GL.load_gcode(M3_FILE, M)
    assert f.pen_by == "m3"
    assert f.strokes == [[(10, 10), (20, 10)], [(30, 30), (30, 30)]]   # second one is a dot
    assert f.resume_lines(1)[2] == "M5"


def test_arc_is_flattened():
    f = GL.load_gcode(b"G0 X10 Y0\nG3 X-10 Y0 I-10 J0 F1000\n", M)
    pts = f.strokes[0]
    assert len(pts) > 10
    assert max(y for _, y in pts) == pytest.approx(10, abs=0.05)  # counter-clockwise goes over the top


def test_inches_and_axis_settings():
    f = GL.load_gcode(b"G20\nG0 X1 Y1\nG1 X2 Y1\n", {**M, "invert_y": True})
    assert f.strokes[0][0] == pytest.approx((25.4, -25.4))


def test_relative_moves_not_resumable():
    f = GL.load_gcode(b"G91\nG0 X10 Y10\nG1 X5 Y0\nG0 X5 Y5\nG1 X0 Y5\n", M)
    assert not f.resumable
    assert f.strokes[1] == [(20, 15), (20, 20)]


def test_unsafe_lines_removed_long_line_rejected():
    f = GL.load_gcode(b"$H\nG0 X0 Y0\nM0\nG1 X5 Y5\nM30\n", M)
    assert f.lines == ["G0 X0 Y0", "G1 X5 Y5", "M30"]
    assert len(f.warnings) >= 2
    with pytest.raises(ValueError, match="characters long"):
        GL.load_gcode(b"G1 X" + b"1" * 200 + b"\n", M)
    with pytest.raises(ValueError, match="no drawing moves"):
        GL.load_gcode(b"G21\nG90\nG0 X10 Y10\n", M)
