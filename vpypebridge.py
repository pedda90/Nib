"""Optimization with vpype (https://github.com/abey79/vpype), if it is installed.

vpype isn't part of Nib: it runs as a separate program. Nib hands over all lines in one SVG
(one vpype layer per Nib layer and sublayer, coordinates in mm), vpype runs the chosen
pipeline file (.vpy, a list of vpype commands) and writes an SVG, which Nib reads back.
The pipelines live in a folder next to Nib's settings; two are created on first use.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

TIMEOUT = 600                       # s – large hatching files can take a while
INK = "{http://www.inkscape.org/namespaces/inkscape}"
SVG = "{http://www.w3.org/2000/svg}"

PRESETS = {
    "Fast.vpy": (
        "# Nib pipeline: quick clean-up\n"
        "# Joins lines whose ends touch and sorts them to shorten pen-up travel.\n"
        "linemerge --tolerance 0.1mm\n"
        "linesort\n"),
    "Thorough.vpy": (
        "# Nib pipeline: slower, shorter plots\n"
        "# Joins touching lines, removes needless points, starts closed shapes where the\n"
        "# pen arrives and sorts with an extra 2-opt pass.\n"
        "linemerge --tolerance 0.1mm\n"
        "linesimplify --tolerance 0.02mm\n"
        "reloop\n"
        "linesort --two-opt\n"),
}


def find_vpype():
    """Path of the vpype program, or None. NIB_VPYPE overrides the search."""
    env = os.environ.get("NIB_VPYPE")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("vpype")
    if found:
        return found
    exe = "vpype.exe" if sys.platform == "win32" else "vpype"
    # pipx and uv put programs into ~/.local/bin; apps started from the macOS Finder (or a Linux
    # desktop) don't get the PATH of the terminal, so look in the usual places directly
    dirs = [os.path.join(os.path.expanduser("~"), ".local", "bin")]
    if sys.platform != "win32":
        dirs += ["/opt/homebrew/bin", "/usr/local/bin"]
    for d in dirs:
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return None


def pipeline_dir(data_dir):
    """Folder with the .vpy pipelines; created with the presets on first use."""
    d = os.path.join(data_dir, "vpype")
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        for name, text in PRESETS.items():
            with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    return d


def pipelines(data_dir):
    d = pipeline_dir(data_dir)
    return sorted((f for f in os.listdir(d) if f.lower().endswith(".vpy")), key=str.lower)


def pipeline_file(data_dir, name):
    """Full path of a pipeline by its file name (only files inside the folder)."""
    names = pipelines(data_dir)
    if not names:
        raise ValueError("There is no vpype pipeline (.vpy file) in " + pipeline_dir(data_dir))
    if name not in names:
        name = "Fast.vpy" if "Fast.vpy" in names else names[0]
    return os.path.join(pipeline_dir(data_dir), name)


def file_hash(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def _write_svg(path, layers):
    """layers: [(vpype layer id, [polyline in mm])]. One Inkscape layer per id."""
    xs = [x for _, ps in layers for p in ps for x, _ in p] or [0]
    ys = [y for _, ps in layers for p in ps for _, y in p] or [0]
    w, h = max(max(xs), 1) + 10, max(max(ys), 1) + 10
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
           f'width="{w:.3f}mm" height="{h:.3f}mm" viewBox="0 0 {w:.3f} {h:.3f}">']
    for lid, ps in layers:
        out.append(f'<g inkscape:groupmode="layer" inkscape:label="{lid}" id="layer{lid}">')
        for p in ps:
            pts = " ".join(f"{x:.4f},{y:.4f}" for x, y in p)
            out.append(f'<polyline points="{pts}" fill="none" stroke="#000"/>')
        out.append("</g>")
    out.append("</svg>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


def _length_mm(v):
    m = re.fullmatch(r"\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*(mm|cm|in|px|pt)?\s*", v or "")
    if not m:
        return None
    k = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72, "px": 25.4 / 96, None: 25.4 / 96}[m.group(2)]
    return float(m.group(1)) * k


def _points(s):
    nums = [float(n) for n in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s or "")]
    return list(zip(nums[0::2], nums[1::2]))


def read_svg(path):
    """vpype's output -> {layer id: [polyline in mm]} in the order vpype wrote them."""
    root = ET.parse(path).getroot()
    vb = [float(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if v]
    wmm = _length_mm(root.get("width"))
    k = wmm / vb[2] if len(vb) == 4 and wmm and vb[2] else 25.4 / 96
    out = {}
    for g in root.iter(SVG + "g"):
        label = g.get(INK + "label") or ""
        if not label.isdigit():
            continue
        paths = out.setdefault(int(label), [])
        for el in g:
            tag = el.tag.replace(SVG, "")
            if tag == "line":
                pts = [(float(el.get("x1", 0)), float(el.get("y1", 0))),
                       (float(el.get("x2", 0)), float(el.get("y2", 0)))]
            elif tag in ("polyline", "polygon"):
                pts = _points(el.get("points"))
                if tag == "polygon" and pts:
                    pts.append(pts[0])
            elif tag == "path":
                pts = _path_points(el.get("d", ""))
            else:
                continue
            if len(pts) >= 2:
                paths.append([(x * k, y * k) for x, y in pts])
    return out


def _path_points(d):
    """Straight-line path data as vpype writes it (M/L/Z, absolute)."""
    pts, start = [], None
    for cmd, args in re.findall(r"([MLZmlz])([^MLZmlz]*)", d):
        xy = _points(args)
        if cmd in "Mm":
            start = xy[0] if xy else start
            pts += xy
        elif cmd in "Ll":
            pts += xy
        elif cmd in "Zz" and start is not None:
            pts.append(start)
    return pts


def run(layers, pipeline, exe=None):
    """Run a pipeline. layers: [(vpype layer id, [polyline in mm])].
    Returns {layer id: [polyline in mm]}; raises RuntimeError with vpype's message."""
    exe = exe or find_vpype()
    if not exe:
        raise RuntimeError("vpype is not installed (or not found on the PATH).")
    with tempfile.TemporaryDirectory(prefix="nib-vpype-") as tmp:
        src, dst = os.path.join(tmp, "in.svg"), os.path.join(tmp, "out.svg")
        _write_svg(src, layers)
        try:
            r = subprocess.run([exe, "read", "--no-crop", src, "-I", pipeline, "write", dst],
                               capture_output=True, text=True, timeout=TIMEOUT,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"vpype took longer than {TIMEOUT // 60} minutes.") from None
        except OSError as e:
            raise RuntimeError(f"vpype could not be started ({e}).") from None
        if r.returncode != 0 or not os.path.isfile(dst):
            msg = [l for l in (r.stderr or r.stdout or "").splitlines() if l.strip()]
            raise RuntimeError("vpype: " + (msg[-1].strip() if msg else f"failed (exit code {r.returncode})"))
        return read_svg(dst)
