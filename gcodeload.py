"""Reading finished G-code files (e.g. from vpype-gcode) for sending them unchanged.

The lines go to the plotter 1:1 (only comments, empty lines and a few commands that would
break streaming are removed). For the preview, the limit check and resuming, the file is
also interpreted: where the pen goes, and which pen-down strokes it draws.

Every stroke gets a "chunk" of lines: the travel to it, the pen going down, the drawing and
the pen going up again. A plot can resume at any chunk: Nib restores units, absolute mode and
the feed, lifts the pen with the file's own pen-up command and continues with the chunk.
"""
from __future__ import annotations

import math
import re

import gcode as G

EXTENSIONS = (".gcode", ".gco", ".gc", ".nc", ".ngc", ".tap", ".cnc")
MAX_LINE = 120                      # GRBL's receive buffer holds 127 characters per line
_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_COMMENT = re.compile(r"\([^)]*\)|;.*$")


def is_gcode_name(name):
    return name.lower().endswith(EXTENSIONS)


class GcodeFile:
    def __init__(self):
        self.lines = []             # lines to send, comments removed
        self.strokes = []           # pen-down strokes in sheet coordinates (mm), file order
        self.chunk_start = []       # per stroke: index into lines where its chunk begins
        self.pen_up_line = []       # per stroke: line that lifted the pen before it (or None)
        self.state_at = []          # per stroke: (units "G20"/"G21", feed or None) at chunk start
        self.z_values = set()       # Z positions used by the file (file units converted to mm)
        self.resumable = True       # False if the file uses relative moves (G91)
        self.pen_by = ""            # how pen up/down was recognised: "z", "m3", "g0g1"
        self.warnings = []

    def chunk_of(self, line_index):
        """Stroke index whose chunk contains the given line."""
        lo, hi = 0, len(self.chunk_start)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.chunk_start[mid] <= line_index:
                lo = mid + 1
            else:
                hi = mid
        return max(0, lo - 1)

    def resume_lines(self, si):
        """Lines that bring the plotter into the right state for continuing at stroke si."""
        if si <= 0:
            return []
        units, feed = self.state_at[si]
        out = [units, "G90"]
        if self.pen_up_line[si] is not None:
            out.append(self.pen_up_line[si])
        if feed is not None:
            out.append(f"F{feed:g}")
        return out


def _words(line):
    out = []
    for letter, num in _WORD.findall(line):
        try:
            out.append((letter.upper(), float(num)))
        except ValueError:
            pass
    return out


def _arc(x0, y0, x1, y1, i, j, cw, step=0.5):
    """Points of a G2 (cw) / G3 arc from (x0, y0) to (x1, y1), centre (x0+i, y0+j)."""
    cx, cy = x0 + i, y0 + j
    r = math.hypot(i, j)
    a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    sweep = a1 - a0
    if cw and sweep >= 0:
        sweep -= 2 * math.pi
    elif not cw and sweep <= 0:
        sweep += 2 * math.pi
    n = max(2, min(720, int(abs(sweep) * r / step) + 1))
    return [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
            for k in range(1, n + 1)]


def load_gcode(data: bytes, machine) -> GcodeFile:
    """machine = Nib's machine settings (pen heights, axis directions)."""
    text = data.decode("utf-8-sig", errors="replace")
    res = GcodeFile()
    dropped = {}
    raw = []
    for n, line in enumerate(text.splitlines(), 1):
        s = _COMMENT.sub("", line).strip()
        if not s or s == "%":
            continue
        up = s.upper()
        if s.startswith("$"):
            dropped["$ commands (settings, homing)"] = dropped.get("$ commands (settings, homing)", 0) + 1
            continue
        if re.search(r"\bM0*[016]\b", up):
            dropped["program pauses / tool changes (M0, M1, M6)"] = \
                dropped.get("program pauses / tool changes (M0, M1, M6)", 0) + 1
            continue
        if len(s) > MAX_LINE:
            raise ValueError(f"Line {n} of the G-code file is {len(s)} characters long – "
                             f"the plotter accepts at most {MAX_LINE}.")
        raw.append(s)
    for what, cnt in dropped.items():
        res.warnings.append(f"Removed {cnt} line{'s' if cnt > 1 else ''} with {what}.")
    if not raw:
        raise ValueError("The G-code file contains no commands.")

    parsed = [_words(s) for s in raw]
    has_z = any(w == "Z" for ws in parsed for w, _ in ws)
    has_m3 = any(w == "M" and v in (3, 4, 5) for ws in parsed for w, v in ws)
    res.pen_by = "z" if has_z else "m3" if has_m3 else "g0g1"
    if res.pen_by == "m3":
        res.warnings.append("Pen up/down in the preview is taken from M3/M5 (servo).")
    elif res.pen_by == "g0g1":
        res.warnings.append("The file has no Z moves: in the preview, G1 moves count as drawing "
                            "and G0 moves as travel.")
    if any(w == "G" and v in (28, 30, 92) or (w == "G" and v == 10) for ws in parsed for w, v in ws):
        res.warnings.append("The file contains G28/G30/G92/G10 (homing or changing the origin) – "
                            "check that this is intended, Nib's origin may not apply then.")

    z_up, z_down = float(machine["z_up"]), float(machine["z_down"])
    x = y = z = 0.0
    scale = 1.0                         # file units -> mm
    units = "G21"
    absolute = True
    motion = 0
    feed = None
    pen = False
    cur = None                          # stroke being drawn (machine coordinates, mm)
    last_end_line = None                # line that ended the previous stroke
    end_state = ("G21", None)           # units and feed right after that line
    strokes_m = []

    def close(at_line):
        nonlocal cur, last_end_line, end_state
        if cur is not None:
            strokes_m.append(cur)
            cur = None
            last_end_line = at_line
            end_state = (units, feed)

    for li, (s, ws) in enumerate(zip(raw, parsed)):
        res.lines.append(s)
        g = [v for w, v in ws if w == "G"]
        vals = {w: v for w, v in ws if w != "G"}
        for v in g:
            if v in (20, 21):
                scale = 25.4 if v == 20 else 1.0
                units = f"G{int(v)}"
            elif v == 90:
                absolute = True
            elif v == 91:
                absolute = False
                res.resumable = False
            elif v in (0, 1, 2, 3):
                motion = int(v)
        if "F" in vals:
            feed = vals["F"]
        nx, ny, nz = x, y, z
        if "X" in vals:
            nx = vals["X"] * scale if absolute else x + vals["X"] * scale
        if "Y" in vals:
            ny = vals["Y"] * scale if absolute else y + vals["Y"] * scale
        if "Z" in vals:
            nz = vals["Z"] * scale if absolute else z + vals["Z"] * scale
            res.z_values.add(round(nz, 4))

        # pen state after this line
        was = pen
        if res.pen_by == "z":
            pen = abs(nz - z_down) < abs(nz - z_up)
        elif res.pen_by == "m3":
            m = vals.get("M")
            if m in (3, 4):
                pen = vals.get("S", 1) > 0
            elif m == 5:
                pen = False
            elif "S" in vals and m is None and was:
                pen = vals["S"] > 0
        elif "X" in vals or "Y" in vals:          # no pen commands: G1/G2/G3 draw, G0 travels
            pen = motion in (1, 2, 3)

        moved = (nx, ny) != (x, y)
        if pen and not was:                       # pen goes down (or a G1 run starts)
            if last_end_line is None:             # first stroke: its chunk includes the setup lines
                res.chunk_start.append(0)
                res.pen_up_line.append(None)
                res.state_at.append(("G21", None))
            elif res.pen_by == "g0g1":            # the G0 that ended the last stroke is the travel here
                res.chunk_start.append(last_end_line)
                res.pen_up_line.append(None)
                res.state_at.append(end_state)
            else:                                 # chunk starts after the line that lifted the pen
                res.chunk_start.append(last_end_line + 1)
                res.pen_up_line.append(raw[last_end_line])
                res.state_at.append(end_state)
            cur = [(x, y)]
        if pen and moved and cur is not None:
            if motion in (2, 3) and ("I" in vals or "J" in vals):
                cur += _arc(x, y, nx, ny, vals.get("I", 0) * scale, vals.get("J", 0) * scale, motion == 2)
            else:
                cur.append((nx, ny))
        if was and not pen:                       # pen goes up
            close(li)
        x, y, z = nx, ny, nz
    close(len(raw) - 1)

    if not strokes_m:
        raise ValueError("The G-code file contains no drawing moves (pen down and move).")
    if any(w == "G" and v in (2, 3) for ws in parsed for w, v in ws) and \
            any(w == "R" for ws in parsed for w, _ in ws):
        res.warnings.append("Arcs given with R are shown as straight lines in the preview.")
    if not res.resumable:
        res.warnings.append("The file uses relative moves (G91): it can only be plotted from the start.")

    for st in strokes_m:
        pts = [G.from_machine(px, py, machine) for px, py in st]
        if len(pts) == 1:
            pts.append(pts[0])                    # a dot: pen down and up in one place
        res.strokes.append(pts)
    return res
