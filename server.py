"""Nib – local web server for the GRBL pen plotter.

Start:  python server.py           (opens the browser at http://127.0.0.1:8765)
        python server.py --lan     (also reachable from other devices in the network, see USAGE.md)
"""
from __future__ import annotations

import copy
import errno
import faulthandler
import getpass
import hashlib
import hmac
import io
import json
import math
import mimetypes
import os
import re
import secrets
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

import access
import gcode as G
import hatch as H
import gcodeload as GL
import optimize as O
import vpypebridge as VP
from notify import notify
from grbl import Job, Machine, list_ports
from svgload import load_svg

VERSION = "1.4.0"   # shown in Nib.app's "Get Info"; bump for every release

HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # as Nib.exe: the interface is inside the exe, settings live next to the exe
    RES = getattr(sys, "_MEIPASS", HERE)
    if sys.platform == "darwin":
        # inside Nib.app the program folder is read-only or moved by macOS: keep user files apart
        DATA = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Nib")
        os.makedirs(DATA, exist_ok=True)
    elif sys.platform.startswith("linux"):
        # the program folder may be read-only (/opt, AppImage): user files go to ~/.config/Nib
        DATA = os.path.join(os.environ.get("XDG_CONFIG_HOME")
                            or os.path.join(os.path.expanduser("~"), ".config"), "Nib")
        os.makedirs(DATA, exist_ok=True)
    else:
        DATA = os.path.dirname(os.path.abspath(sys.executable))
else:
    RES = DATA = HERE
WEB = os.path.join(RES, "web")
SETTINGS_FILE = os.path.join(DATA, "settings.json")
JOBSTATE_FILE = os.path.join(DATA, "job_state.json")
MEMORY_FILE = os.path.join(DATA, "file_memory.json")   # settings per SVG file, see App._restore
ACCESS_FILE = os.path.join(DATA, "access.json")         # password for access from the network
MEMORY_MAX = 1000                                     # files remembered (the oldest are dropped)
PORT = 8765

# Access token for the API. Any web page open in the user's browser can send requests to
# 127.0.0.1, so every /api/ call must carry this token. It is created fresh at every start
# and only handed out inside index.html, which other sites can't read (same-origin policy;
# DNS rebinding is stopped by the Host check in Handler._allowed_host).
TOKEN = secrets.token_urlsafe(32)
TOKEN_PLACEHOLDER = b"__NIB_TOKEN__"

DEFAULTS = {
    "connection": {"port": "COM3", "baud": 115200},
    "machine": {
        "feed_draw": 6000, "feed_travel": 12000,
        "z_up": 0.5, "z_down": 5.0, "z_feed": 6000,
        "pen_down_delay": 0.0, "pen_up_delay": 0.0,
        "invert_x": False, "invert_y": False, "swap_xy": False,
        "jog_feed": 11000,
        "limits_on": True, "max_x": 420.0, "max_y": 297.0,
        "edge": 2.0,        # distance kept from the frame at the power-on corner, see edge_distance()
    },
    "paper": {"name": "A3 quer", "w": 420.0, "h": 297.0},
    "place": {"x": 10.0, "y": 10.0, "scale": 1.0, "rotate": 0},
    "optimize": {"group": "auto", "preset": "standard", "vpype_file": "Fast.vpy",
                 "simplify": 0.02, "merge_tol": 0.1, "min_len": 0.0,
                 "dedupe": True, "sort": True, "merge": True, "curve_step": 0.3},
    "job": {"pen_change": True, "go_home": True, "reverse": False, "notify": True},
}


def deep_merge(base, upd):
    out = copy.deepcopy(base)
    for k, v in (upd or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def edge_distance(m):
    """Distance (mm) kept from the frame at the power-on corner. The plotter has no limit switches:
    the carriage is pushed against the frame before switching on, so 0/0 touches it."""
    try:
        return min(max(float(m.get("edge", 0)), 0.0), 50.0)
    except (TypeError, ValueError):
        return 0.0


def home_point(m, machine):
    """Machine home in machine coordinates: the power-on corner plus the edge distance."""
    e = edge_distance(m)
    x, y = G.to_machine(e, e, m)
    if machine.status()["fw_soft_limits"]:
        x, y = max(x, 0.0), max(y, 0.0)      # the firmware counts from 0 upwards
    return x, y


def allowed_area(m, machine=None, wco_xy=None):
    """Allowed area in sheet coordinates (x0, y0, x1, y1), measured from the origin.

    If the plotter's firmware limits are known ($130/$131 with $20=1), only those apply.
    Without homing they count from the power-on position (machine coordinate 0..max) and
    are converted via the origin offset (WCO) – so the origin may be anywhere.
    Otherwise (e.g. simulator, swapped axes): 0..max_x / 0..max_y from the origin.
    """
    ux, uy = float(m["max_x"]), float(m["max_y"])
    if machine is not None and machine.connected and not (
            m.get("invert_x") or m.get("invert_y") or m.get("swap_xy")):
        st = machine.status()
        wco = st.get("wco")
        if wco:
            # the work area (setting) is the usable size from machine home, which lies the edge
            # distance away from the power-on corner. The firmware limit counts from that corner;
            # the smaller value wins.
            e = edge_distance(m)
            fx, fy = st.get("fw_max") or (None, None)
            mx = min(ux + e, fx) if (st.get("fw_soft_limits") and fx) else ux + e
            my = min(uy + e, fy) if (st.get("fw_soft_limits") and fy) else uy + e
            wx, wy = (wco_xy if wco_xy is not None else wco[:2])
            return e - wx, e - wy, mx - wx, my - wy
    return 0.0, 0.0, ux, uy


SPEED_NAMES = {"feed_draw": "Drawing", "feed_travel": "Travel", "jog_feed": "Jog", "z_feed": "Z"}


def speed_limits(fw):
    """(max X/Y, max Z) in mm/min from $110/$111/$112, or (None, None)."""
    if not fw or not (fw.get(110) and fw.get(111)):
        return None, None
    return min(fw[110], fw[111]), fw.get(112)


def clamp_speeds(m, fw):
    """Cap speeds at the firmware maximum. Returns the changed fields."""
    vxy, vz = speed_limits(fw)
    changed = []
    if not vxy:
        return changed
    for k in ("feed_draw", "feed_travel", "jog_feed", "z_feed"):
        lim = vz if k == "z_feed" else vxy
        if lim and float(m.get(k, 0)) > lim:
            m[k] = lim
            changed.append(f"{SPEED_NAMES[k]} {lim:g} mm/min")
    return changed


def gcode_place(bbox):
    """A G-code file is never moved or scaled: its sheet position is where its coordinates are."""
    return {"x": bbox[0], "y": bbox[1], "scale": 1.0, "rotate": 0}


def check_limits(bbox, place, m, machine=None, wco_xy=None):
    """Error message if the placed design leaves the allowed area, otherwise None."""
    if not m.get("limits_on", True):
        return None
    w, h = G.placed_size(bbox, place)
    x, y = float(place.get("x", 0)), float(place.get("y", 0))
    ax0, ay0, ax1, ay1 = allowed_area(m, machine, wco_xy)
    eps = 0.01
    if x < ax0 - eps or y < ay0 - eps or x + w > ax1 + eps or y + h > ay1 + eps:
        return (f"The design is outside the machine limits (allowed X {ax0:.1f} to {ax1:.1f}, "
                f"Y {ay0:.1f} to {ay1:.1f} mm from origin; it covers X {x:.1f}–{x + w:.1f}, "
                f"Y {y:.1f}–{y + h:.1f} mm). Move or shrink it, or check the origin.")
    return None


FILL_DEFAULT = {"mode": "off", "spacing": 0.4, "angle": 45, "outline": True, "join": True}
FILL_MODES = ("off", "hatch", "cross")


def fill_config(opts, key):
    """Hatch settings of one layer (by its group key), checked and with defaults filled in."""
    c = dict(FILL_DEFAULT)
    c.update((opts.get("fill") or {}).get(str(key)) or {})
    if c["mode"] not in FILL_MODES:
        c["mode"] = "off"
    try:
        c["spacing"] = min(20.0, max(0.05, float(c["spacing"])))
        c["angle"] = float(c["angle"]) % 180
    except (TypeError, ValueError):
        c["spacing"], c["angle"] = FILL_DEFAULT["spacing"], FILL_DEFAULT["angle"]
    c["outline"] = bool(c["outline"])
    c["join"] = bool(c["join"])
    return c


def _comparable_opts(o):
    """Options that change the plotted paths – for recognising a resume point.
    (Sublayer visibility, the scale used for hatching and inactive fills don't count.)"""
    o = {k: v for k, v in (o or {}).items() if k not in ("hidden", "fill_scale")}
    fills = {k: v for k, v in (o.get("fill") or {}).items() if (v or {}).get("mode", "off") != "off"}
    if fills:
        o["fill"] = fills
    else:
        o.pop("fill", None)
    return o


def _color_name(hexcol, names):
    """Name a color layer, e.g. 'hatch Y' -> 'Y (#f5d000)'."""
    top = sorted(names.items(), key=lambda kv: -kv[1])
    if top and top[0][0] not in ("No layer",) and not top[0][0].startswith("Group "):
        label = top[0][0]
        if len(top) > 1:
            label += f" +{len(top) - 1}"
        if hexcol.lower() in label.lower():        # e.g. "1 Yellow (#f5d000)" – don't repeat it
            return label
        return f"{label}  {hexcol}"
    return f"Color {hexcol}"


class App:
    def __init__(self):
        self.settings = deep_merge(DEFAULTS, load_json(SETTINGS_FILE, {}))
        self.machine = Machine()
        self.machine.on_fw = self._fw_received
        self.machine.on_ready = lambda: threading.Thread(target=self.set_home_origin, daemon=True).start()
        self.job: Job | None = None
        self.raw = None           # LoadResult
        self.gcode = None         # GcodeFile when a G-code file is loaded (then raw is None)
        self.file_name = ""
        self.file_hash = ""
        self.doc = None           # processed layers
        self.doc_lock = threading.Lock()
        self.doc_rev = 0          # counts every change of doc, so other open pages notice it
        self.hidden = set()       # hidden sublayers "L<i>/<name>"
        self._opt_cache = {}      # (mode, layer, options) -> [(sublayer, path)], all sublayers together
        self._all_cache = {}      # id(tagged) -> (tagged, rounded flat paths) for the JSON reply
        self._hatch_cache = {}    # (fill index, spacing, angle, cross) -> hatch lines
        self.is_test = False      # the hatch test strip is loaded instead of a file
        self._stash = None        # the file that was loaded before the test strip
        self._last_save = 0.0
        self._memory = None       # file_memory.json, loaded on first use
        self.restored = None      # what upload() took from the memory, for the reply

    def _fw_received(self, fw):
        """Take the work area from the plotter firmware ($130/$131)."""
        fx, fy = fw.get(130), fw.get(131)
        m = self.settings["machine"]
        # only shrink: a smaller, self-measured work area is kept. The paper size (e.g. 420 x 297)
        # stays as entered even if the edge distance takes the last millimetre: allowed_area()
        # applies the firmware limit anyway.
        nx, ny = min(m["max_x"], fx), min(m["max_y"], fy)
        if (m["max_x"], m["max_y"]) != (nx, ny):
            m["max_x"], m["max_y"] = nx, ny
            self.save_settings()
        self.machine._log("info", f"Work area reported by firmware: {fx:g} × {fy:g} mm"
                          + (" – soft limits on, measured from the power-on position"
                             if fw.get(20) else ""))
        vxy, vz = speed_limits(fw)
        if vxy:
            self.machine._log("info", f"Max speed reported by firmware: X/Y {vxy:g} mm/min, Z {vz:g} mm/min")
        changed = clamp_speeds(m, fw)
        if changed:
            self.save_settings()
            self.machine._log("warn", "Capped at firmware maximum: " + ", ".join(changed))

    # ------------------------------------------------------------ document
    def upload(self, name, data: bytes, test=False):
        if not test and GL.is_gcode_name(name):
            return self.load_gcode(name, data)
        res = load_svg(io.BytesIO(data), float(self.settings["optimize"]["curve_step"]))
        with self.doc_lock:
            if not test:
                self._stash = None           # a new file replaces whatever was set aside
            self.is_test = test
            self.gcode = None
            self.raw = res
            self.file_name = name
            self.file_hash = hashlib.sha1(data).hexdigest()
            self.hidden = set()
            self._opt_cache = {}
            self._all_cache = {}
            self._hatch_cache = {}
            xs = [x for pl in res.polylines for x, _ in pl.pts] or [0]
            ys = [y for pl in res.polylines for _, y in pl.pts] or [0]
            self._bbox = [min(xs), min(ys), max(xs), max(ys)]
            self.restored = None if test else self._restore(name)
        out = self.process(self.settings["optimize"])
        if self.restored and isinstance(out, dict) and out.get("doc"):
            out["memory"] = self.restored
        return out

    def load_gcode(self, name, data: bytes):
        """A finished G-code file: one layer whose paths are the file's pen-down strokes.
        Optimization, hatching and placement don't apply; the file's lines are sent as they are."""
        t0 = time.time()
        try:
            gf = GL.load_gcode(data, self.settings["machine"])
        except ValueError as e:
            return {"error": str(e)}
        paths = gf.strokes
        xs = [x for p in paths for x, _ in p]
        ys = [y for p in paths for _, y in p]
        bbox = [min(xs), min(ys), max(xs), max(ys)]
        layer = {"id": "L0", "name": "G-code", "color": "#000000", "count": len(paths),
                 "points": sum(len(p) for p in paths), "paths": paths, "subs": [],
                 **O.stats(paths, start=(bbox[0], bbox[1])),
                 "subnames": [""], "tagged": [("", p) for p in paths],
                 "key": "gcode", "fills": 0, "fill": dict(FILL_DEFAULT)}
        with self.doc_lock:
            self._stash = None
            self.is_test = False
            self.raw = None
            self.gcode = gf
            self.file_name = name
            self.file_hash = hashlib.sha1(data).hexdigest()
            self.hidden = set()
            self._opt_cache, self._all_cache, self._hatch_cache = {}, {}, {}
            self._bbox = bbox
            self.restored = None
            self.doc = {"name": name, "hash": self.file_hash, "bbox": bbox, "test": False,
                        "layers": [layer], "mode": "gcode", "warnings": list(gf.warnings),
                        "opts": {"gcode": True}, "hidden": [], "width_mm": None, "height_mm": None,
                        "gcode": True, "resumable": gf.resumable}
            self.doc_rev += 1
        return self.doc_json(time.time() - t0)

    def process(self, opts, hidden=None, light=False):
        """Lay out the document. light=True (used when only showing/hiding sublayers):
        the reply carries layer stats but no path data – the client filters its own copy."""
        opts = {k: v for k, v in opts.items() if k not in ("hidden", "light")}
        self.settings["optimize"] = deep_merge(self.settings["optimize"], opts)
        self.save_settings()
        opts = self.settings["optimize"]
        if hidden is not None:
            self.hidden = set(hidden)
        if self.gcode is not None:
            return self.doc_json(light=light)      # nothing to lay out: the file stays as it is
        if self.raw is None:
            return {"error": "No file loaded"}
        t0 = time.time()
        polys = self.raw.polylines
        mode = opts.get("group", "auto")
        if mode == "auto":
            ncol = len({p.color for p in polys})
            nlay = len({p.layer for p in polys})
            # by pen colour (one colour = one pen, its Illustrator layers become sublayers);
            # only files with very many colours (e.g. traced photos) go by layer
            mode = "color" if ncol <= 12 or nlay <= 1 else "layer"
        keyof = lambda layer, color: layer if mode == "layer" else (color if mode == "color" else "Alle")
        fscale = float(opts.get("fill_scale") or 1.0) or 1.0
        fcfg = {}                                    # group key -> hatch settings

        def cfg(key):
            if key not in fcfg:
                fcfg[key] = fill_config(opts, key)
            return fcfg[key]

        # hatch lines of filled shapes become ordinary paths of their layer
        extra = []                                   # Polyline-like (pts, layer, color, sub)
        nfills = {}
        for fi, f in enumerate(getattr(self.raw, "fills", [])):
            key = keyof(f.layer, f.color)
            nfills[key] = nfills.get(key, 0) + 1
            c = cfg(key)
            if c["mode"] == "off":
                continue
            # spacing is given on paper: undo the placement scale
            hk = (fi, round(c["spacing"] / fscale, 5), c["angle"], c["mode"], c["join"])
            lines = self._hatch_cache.get(hk)
            if lines is None:
                lines = H.hatch_shape(f.rings, c["spacing"] / fscale, c["angle"], c["mode"] == "cross",
                                      f.rule, join=c["join"])
                self._hatch_cache[hk] = lines
            extra += [(pl, f.layer, f.color, f.sub) for pl in lines]

        def all_paths():
            for p in polys:
                if p.fill_of >= 0:
                    c = cfg(keyof(p.layer, p.color))
                    if c["mode"] != "off" and not c["outline"]:
                        continue                     # edge of a hatched shape, outline off
                yield p.pts, p.layer, p.color, getattr(p, "sub", "")
            yield from extra

        groups = {}
        # layer order (and so the ids L0, L1, …) comes from the file alone, so hatch
        # settings – e.g. dropping outlines – never shift layers around
        order = list(dict.fromkeys([keyof(p.layer, p.color) for p in polys]
                                   + [keyof(f.layer, f.color) for f in getattr(self.raw, "fills", [])]))
        for pts, p_layer, p_color, p_sub in all_paths():
            key = keyof(p_layer, p_color)
            # sublayer: Illustrator sublayer; for color layers the Illustrator layer,
            # for Illustrator layers the color
            sub = p_sub or (p_color if mode == "layer" else p_layer)
            if key not in groups:
                groups[key] = {"paths": [], "colors": {}, "subs": {}, "names": {}}
                if key not in order:
                    order.append(key)
            gi = order.index(key)
            groups[key]["subs"][sub] = groups[key]["subs"].get(sub, 0) + 1
            # all paths (hidden ones too) go into the joint optimization
            groups[key]["paths"].append(pts)
            groups[key].setdefault("tags", []).append(sub)
            if f"L{gi}/{sub}" in self.hidden:
                continue
            groups[key]["colors"][p_color] = groups[key]["colors"].get(p_color, 0) + 1
            groups[key].setdefault("names", {})
            nm = p_layer.rstrip("0123456789 ").strip() or p_layer
            groups[key]["names"][nm] = groups[key]["names"].get(nm, 0) + 1
            groups[key].setdefault("full", set()).add(p_layer)

        bbox = self._bbox

        layers = []
        okey = json.dumps({k: v for k, v in opts.items() if k not in ("fill", "fill_scale")}, sort_keys=True)
        cache = {}
        warnings = list(self.raw.warnings)
        # optimization mode "vpype": all layers go through vpype in one run (it starts slowly)
        vtagged = vck = None
        if opts.get("preset") == "vpype":
            got = self._run_vpype(groups, order, mode, okey, cfg, fscale, warnings)
            if got is not None:
                vtagged, vck = got
        for i, key in enumerate(order):
            g = groups.get(key)
            if g is None:
                continue                             # nothing left to draw (e.g. outline off, fill off)
            lid = f"L{i}"
            visible = tuple(s for s in g["subs"] if f"{lid}/{s}" not in self.hidden)
            start = (bbox[0], bbox[1])
            # optimize once with ALL sublayers together (independent of hiding);
            # hiding only filters afterwards – the order of the rest stays the same.
            c = cfg(key)
            if vtagged is not None:
                ck, tagged = vck(key), vtagged[key]
            else:
                ck = (mode, key, okey, json.dumps(c, sort_keys=True) + (f"@{fscale:g}" if c["mode"] != "off" else ""))
                tagged = self._opt_cache.get(ck)
                if tagged is None:
                    tagged = O.optimize_tagged(g["paths"], g["tags"], opts, start=start)
            cache[ck] = tagged
            vis = set(visible)
            paths = [p for t, p in tagged if t in vis]
            hidden_here = len(visible) < len(g["subs"])
            if not paths and not hidden_here:
                continue
            st = O.stats(paths, start=(bbox[0], bbox[1]))
            color = (max(g["colors"].items(), key=lambda kv: kv[1])[0] if g["colors"]
                     else (key if mode == "color" else "#000000"))
            subs = ([{"name": s, "count": n, "hidden": f"{lid}/{s}" in self.hidden} for s, n in g["subs"].items()]
                    if len(g["subs"]) > 1 else [])
            names = g["names"] or {s: 1 for s in g["subs"]}
            if len(g.get("full", ())) == 1:          # exactly one Illustrator layer -> show its full name
                names = {next(iter(g["full"])): 1}
            layers.append({
                "id": lid, "name": str(key) if mode != "color" else _color_name(key, names),
                "color": color, "count": len(paths), "points": sum(len(p) for p in paths),
                "paths": paths, "subs": subs, **st,
                # all paths in plot order with their sublayer, so the client can hide sublayers itself
                "subnames": list(g["subs"]), "tagged": tagged,
                # hatch fill: group key the settings belong to, number of filled shapes
                "key": str(key), "fills": nfills.get(key, 0), "fill": c,
            })
        self._opt_cache = cache
        hidden_now = sorted(h for h in self.hidden if any(
            f"{l['id']}/{s['name']}" == h for l in layers for s in l["subs"]))
        with self.doc_lock:
            self.doc = {"name": self.file_name, "hash": self.file_hash, "bbox": bbox, "test": self.is_test,
                        "layers": layers, "mode": mode, "warnings": warnings,
                        "opts": copy.deepcopy(opts) | ({"hidden": hidden_now} if hidden_now else {}),
                        "hidden": hidden_now,
                        "width_mm": self.raw.width_mm, "height_mm": self.raw.height_mm}
            self.doc_rev += 1
        self.remember(optimize=copy.deepcopy(opts), hidden=hidden_now)
        return self.doc_json(time.time() - t0, light=light)

    def _run_vpype(self, groups, order, mode, okey, cfg, fscale, warnings):
        """All layers through the chosen vpype pipeline, every Nib layer + sublayer as its own
        vpype layer. Returns ({group key: [(sublayer, path)]}, cache key function), or None if
        vpype can't be used – then the standard optimization applies and a note says why."""
        def fail(msg):
            warnings.append(f"{msg} – used the standard optimization instead.")
            self.machine._log("warn", warnings[-1])
            return None
        try:
            pipe = VP.pipeline_file(DATA, self.settings["optimize"].get("vpype_file", ""))
            phash = VP.file_hash(pipe)
        except (OSError, ValueError) as e:
            return fail(f"vpype pipeline not usable ({e})")
        keys = [k for k in order if k in groups]

        def ck(key):
            c = cfg(key)
            return ("vpype", mode, key, okey, phash,
                    json.dumps(c, sort_keys=True) + (f"@{fscale:g}" if c["mode"] != "off" else ""))
        hit = {k: self._opt_cache.get(ck(k)) for k in keys}
        if all(v is not None for v in hit.values()):
            return hit, ck
        ids, vlayers = {}, []
        for k in keys:
            by_sub = {}
            for p, t in zip(groups[k]["paths"], groups[k]["tags"]):
                by_sub.setdefault(t, []).append(p)
            for sub, ps in by_sub.items():
                ids[(k, sub)] = len(ids) + 1
                vlayers.append((ids[(k, sub)], ps))
        try:
            res = VP.run(vlayers, pipe)
        except RuntimeError as e:
            return fail(str(e))
        # sublayers one after the other (vpype sorts each of its layers on its own)
        out = {k: [(sub, p) for sub in groups[k]["subs"] for p in res.get(ids.get((k, sub)), [])]
               for k in keys}
        return out, ck

    def doc_json(self, took=0.0, light=False):
        """Full reply: every path of a layer (hidden sublayers too) as 'all' plus 'tags'
        (index into 'subnames'); the visible 'paths' are derived from it on the client."""
        with self.doc_lock:
            d, rev = self.doc, self.doc_rev
        if d is None:
            return {"doc": None, "rev": rev}
        layers = []
        for l in d["layers"]:
            base = {k: v for k, v in l.items() if k not in ("paths", "tagged")}
            if not light:
                ix = {n: i for i, n in enumerate(l["subnames"])}
                base["all"] = self._flat_all(l["tagged"])
                base["tags"] = [ix[t] for t, _ in l["tagged"]]
            layers.append(base)
        return {"doc": {k: v for k, v in d.items() if k != "layers"} | {"layers": layers},
                "took": round(took, 2), "resume": self.resume_info(), "rev": rev}

    def _flat_all(self, tagged):
        """Paths as flat [x0, y0, x1, y1, …] rounded to 0.01 mm – computed once per
        optimization result (rounding a million coordinates one by one takes ~0.5 s)."""
        hit = self._all_cache.get(id(tagged))
        if hit and hit[0] is tagged:
            return hit[1]
        lens = [2 * len(p) for _, p in tagged]
        flat = np.fromiter((c for _, p in tagged for pt in p for c in pt), dtype=float, count=sum(lens))
        vals = np.round(flat, 2).tolist()
        out, o = [], 0
        for n in lens:
            out.append(vals[o:o + n])
            o += n
        if len(self._all_cache) > 40:
            self._all_cache.clear()
        self._all_cache[id(tagged)] = (tagged, out)
        return out

    def load_hatch_test(self, b):
        """Load the hatch test strip as the drawing, like opening an SVG. The file loaded
        before is set aside and comes back with close_hatch_test()."""
        angle, cross, join = hatch_test_options(b)
        if not self.is_test and self.raw is not None:
            self._stash = (self.raw, self.file_name, self.file_hash, set(self.hidden), self._bbox)
        name = (f"Hatch test strip – {'cross' if cross else 'hatch'} {angle:g}°"
                + ("" if join else ", single lines"))
        return self.upload(name, H.test_strip_svg(angle, cross, join).encode(), test=True)

    def close_hatch_test(self):
        """Back to the file that was loaded before the test strip (or to no file)."""
        if not self.is_test:
            return self.doc_json()
        with self.doc_lock:
            self.is_test = False
            self._opt_cache, self._all_cache, self._hatch_cache = {}, {}, {}
            if self._stash is None:
                self.raw = self.doc = None
                self.file_name = self.file_hash = ""
                self.doc_rev += 1
                return {"doc": None, "rev": self.doc_rev}
            self.raw, self.file_name, self.file_hash, self.hidden, self._bbox = self._stash
            self._stash = None
        return self.with_layer_memory(self.process(self.settings["optimize"]))

    def with_layer_memory(self, out):
        """Add the file's remembered layer order and ticks to a reply, for a page that shows a
        file it already had (reloaded page, back from the test strip) – applied quietly."""
        e = None if self.is_test else self._mem().get(self.file_hash)
        if e and isinstance(out, dict) and out.get("doc"):
            out["memory"] = {"quiet": True, "order": e.get("order"), "done": e.get("done") or {}}
        return out

    # ------------------------------------------------------ file memory
    # Everything that belongs to one SVG file – placement, optimization and hatch settings,
    # hidden sublayers, layer order and ticks, plot direction, and which layers were plotted –
    # is kept per file (by content hash) in file_memory.json, with no expiry. Loading the file
    # again, even a year later, brings all of it back. A file that was changed since (new
    # export) is recognised by its name: its settings come back, its progress doesn't.
    def _mem(self):
        if self._memory is None:
            m = load_json(MEMORY_FILE, {})
            files = m.get("files") if isinstance(m, dict) else None
            self._memory = files if isinstance(files, dict) else {}
        return self._memory

    def _mem_save(self):
        files = self._mem()
        if len(files) > MEMORY_MAX:
            for h, _ in sorted(files.items(), key=lambda kv: kv[1].get("ts", 0))[:len(files) - MEMORY_MAX]:
                del files[h]
        try:
            save_json(MEMORY_FILE, {"version": 1, "files": files})
        except Exception:
            traceback.print_exc()

    def _restore(self, name):
        """Take the remembered settings of a file that was just loaded (called by upload)."""
        files = self._mem()
        e, match = files.get(self.file_hash), "file"
        if e is None:
            same = [v for v in files.values() if v.get("name") == name]
            if not same:
                return None
            e, match = copy.deepcopy(max(same, key=lambda v: v.get("ts", 0))), "name"
            e.pop("done", None)                  # the drawing changed: earlier progress doesn't apply
            e["ts"] = time.time()
            files[self.file_hash] = e
            self._mem_save()
        if isinstance(e.get("optimize"), dict):
            self.settings["optimize"] = deep_merge(self.settings["optimize"], e["optimize"])
        self.hidden = set(e.get("hidden") or [])
        return {"match": match, "saved": e.get("saved", ""), "place": e.get("place"),
                "order": e.get("order"), "reverse": e.get("reverse"), "done": e.get("done") or {}}

    def remember(self, **fields):
        """Store settings of the loaded file (not of the hatch test strip)."""
        if self.raw is None or self.is_test or not self.file_hash:
            return
        e = self._mem().setdefault(self.file_hash, {})
        new = {k: copy.deepcopy(v) for k, v in fields.items() if e.get(k) != v}
        if not new and e.get("name") == self.file_name:
            return
        e.update(new)
        e["name"] = self.file_name
        e["saved"] = time.strftime("%d.%m.%Y %H:%M")
        e["ts"] = time.time()
        self._mem_save()

    def done_marks(self):
        """{layer key: date} of the layers of the loaded file that were plotted to the end."""
        if self.raw is None or self.is_test:
            return {}
        return (self._mem().get(self.file_hash) or {}).get("done") or {}

    def clear_done(self):
        e = self._mem().get(self.file_hash)
        if e and e.get("done") and not self.is_test:
            e["done"] = {}
            self._mem_save()

    def _mark_done(self, job, finished):
        """Note the layers this job has drawn to the end (at every pen change and at the end)."""
        if not self.doc or self.is_test or self.doc.get("hash") != self.file_hash:
            return
        idx = set(job.layer_secs)
        if finished:
            idx |= set(range(job.start_layer, len(job.layer_ids)))
        keys = {l["id"]: l["key"] for l in self.doc["layers"]}
        before = self.done_marks()
        done = dict(before)
        today = time.strftime("%d.%m.%Y")
        for i in idx:
            k = keys.get(job.layer_ids[i]) if i < len(job.layer_ids) else None
            if k is not None and i not in getattr(job, "_marked", ()):
                done[k] = today
        job._marked = idx
        if done != before:
            self.remember(done=done)

    def origin_is_home(self):
        x, y = home_point(self.settings["machine"], self.machine)
        return math.hypot(self.machine.wco[0] - x, self.machine.wco[1] - y) < 0.02

    def set_home_origin(self, timeout=10):
        """After connecting: machine home becomes the origin, without moving anything.
        An origin that is still in the plotter (only Nib was restarted) is kept."""
        M = self.machine
        end = time.time() + timeout
        while not (M.wco_known and M.idle_and_empty()):
            if time.time() > end or not M.connected:
                return
            time.sleep(0.05)
        x, y = home_point(self.settings["machine"], M)
        if not M.no_origin():
            if self.origin_is_home():
                M.zero_set = True
            return
        M.queue_lines([f"G92 X{M.mpos[0] - x:.3f} Y{M.mpos[1] - y:.3f}"], "origin")
        M._log("info", "Origin set to machine home. If the sheet lies somewhere else, use “Set origin”.")

    # ---------------------------------------------------------- settings
    def save_settings(self):
        try:
            save_json(SETTINGS_FILE, self.settings)
        except Exception:
            traceback.print_exc()

    @staticmethod
    def path_key(p):
        """Fingerprint of a line: start, end, point count (independent of its number)."""
        r = lambda v: round(v, 2)
        return [r(p[0][0]), r(p[0][1]), r(p[-1][0]), r(p[-1][1]), len(p)]

    def resume_info(self):
        st = load_json(JOBSTATE_FILE, None)
        if not st or not self.doc or st.get("finished"):
            return None
        if st.get("hash") != self.doc["hash"]:
            return None
        if st.get("sort_v", 1) != O.SORT_VERSION:
            return None          # saved by a Nib that sorted differently: the order doesn't match
        if "path_key" not in st:
            # old state without fingerprint: only with exactly the same settings
            return st if st.get("opts") == self.doc["opts"] else None
        if _comparable_opts(st.get("opts")) != _comparable_opts(self.doc["opts"]):
            return None
        by_id = {l["id"]: l for l in self.doc["layers"]}
        ids = st.get("layer_ids") or []
        if not ids or st.get("layer", 0) >= len(ids) or ids[st["layer"]] not in by_id:
            return None
        paths = by_id[ids[st["layer"]]]["paths"]
        key = st["path_key"]
        hit = next((i for i, p in enumerate(paths) if p and self.path_key(p) == key), None)
        if hit is None:
            return None          # the line no longer exists (e.g. hidden)
        out = dict(st)
        out["moved"] = hit != st.get("path")
        out["path"] = hit
        return out

    def save_progress(self, job, force=False, finished=False):
        if not force and time.time() - self._last_save < 2:
            return
        self._last_save = time.time()
        try:
            self._mark_done(job, finished)
        except Exception:
            traceback.print_exc()
        li, pi = job.resume_point()
        key = None
        try:
            lid = job.layer_ids[li]
            lp = next(l for l in self.doc["layers"] if l["id"] == lid)["paths"]
            if 0 <= pi < len(lp):
                key = self.path_key(lp[pi])
        except Exception:
            pass
        try:
            save_json(JOBSTATE_FILE, {
                "path_key": key, "sort_v": O.SORT_VERSION,
                "hash": self.doc["hash"], "opts": self.doc["opts"], "name": self.doc["name"],
                "layer_ids": job.layer_ids, "layer": li, "path": pi,
                "layer_name": job.layers[li]["name"] if li < len(job.layers) else "",
                "place": job.place, "origin": self.machine.wco[:2], "reverse": getattr(job, "reverse", False), "finished": finished, "time": time.strftime("%d.%m.%Y %H:%M"),
            })
        except Exception:
            traceback.print_exc()

    # ------------------------------------------------------------------ Job
    def start_job(self, body):
        if self.job and self.job.state in ("running", "paused", "pen_change"):
            return {"error": "A plot is already running"}
        if not self.machine.connected:
            return {"error": "Plotter not connected"}
        if self.doc is None:
            return {"error": "No file loaded"}
        if body.get("rev") is not None and body["rev"] != self.doc_rev:
            return {"error": "The drawing was changed on another device – reload this page (F5) first"}
        m = self.settings["machine"]
        place = body.get("place", self.settings["place"])
        by_id = {l["id"]: l for l in self.doc["layers"]}
        ids = [i for i in body.get("layers", []) if i in by_id and by_id[i]["count"]]
        if not ids:
            return {"error": "No layer selected"}
        layers = [by_id[i] for i in ids]
        sl = int(body.get("start_layer", 0))
        sp = body.get("start_path")
        sp = None if sp is None else int(sp)
        gf = self.gcode

        if gf is not None:
            # a G-code file: its coordinates are fixed, its lines go to the plotter unchanged
            place = gcode_place(self.doc["bbox"])
            reverse = False
            err = check_limits(self.doc["bbox"], place, m, self.machine)
            for z in sorted(gf.z_values):
                err = err or self.machine.z_check(z)
            if err:
                return {"error": err}
            if sp and not gf.resumable:
                return {"error": "This G-code file uses relative moves (G91), so it can only be "
                                 "plotted from the start."}

            def build_layer(li, start):
                si = start or 0
                out = [(line, (0, si)) for line in gf.resume_lines(si)]
                out += [(gf.lines[j], (0, gf.chunk_of(j))) for j in range(gf.chunk_start[si], len(gf.lines))]
                return out

            def header():
                return []

            def footer(home):
                return []

            change_moves = None
        else:
            err = (check_limits(self.doc["bbox"], place, m, self.machine)
                   or self.machine.z_check(m["z_up"]) or self.machine.z_check(m["z_down"]))
            if err:
                return {"error": err}
            placer = G.make_placer(self.doc["bbox"], place)

            reverse = bool(body.get("reverse", False))

            def build_layer(li, sp):
                b = G.GcodeBuilder(m)
                b.layer(li, layers[li]["paths"], placer, sp, reverse)
                return b.lines

            def header():
                b = G.GcodeBuilder(m)
                b.header()
                return b.lines

            def footer(home):
                b = G.GcodeBuilder(m)
                b.footer(home and self.settings["job"]["go_home"])
                return b.lines

            def change_moves():
                b = G.GcodeBuilder(m)
                b.footer(True)          # pen up, go to origin
                return b.lines

        meta = [{"id": l["id"], "name": l["name"], "color": l["color"], "count": l["count"]}
                for l in layers]
        job = Job(self.machine, meta, build_layer, header, footer, sl, sp,
                  pen_change=bool(self.settings["job"]["pen_change"]),
                  # save immediately when there are no confirmed lines (start, pen change)
                  on_progress=lambda j: self.save_progress(j, force=not j.recent),
                  change_moves=change_moves)
        job.layer_ids = ids
        job.place = place
        job.reverse = reverse
        job.file_name = self.doc["name"]
        job.paths = [l["paths"] for l in layers]
        job.mset = dict(m)
        job.lost0 = self.machine.lost_acks_total
        try:                                   # the client's time estimate at the start, for the summary
            job.estimate = float(body["estimate"]) if body.get("estimate") is not None else None
        except (TypeError, ValueError):
            job.estimate = None
        self.job = job
        self.settings["place"] = place
        self.save_settings()
        job.start()
        self.machine._log("info", f"Plot started: {self.doc['name']} – {len(layers)} layer(s)"
                          + (" – reverse" if reverse else "")
                          + (f", from layer {sl + 1} path {sp + 1}" if sp is not None else ""))
        threading.Thread(target=self._watch_job, args=(job,), daemon=True).start()
        return {"ok": True}

    def _watch_job(self, job):
        last = job.state
        while job.state in ("running", "paused", "pen_change"):
            if job.state == "pen_change" and last != "pen_change" and self.settings["job"].get("notify", True):
                nl = job.layers[job.layer_idx] if job.layer_idx < len(job.layers) else {}
                notify("Nib – change pen", f"Layer {job.layer_idx + 1} of {len(job.layers)}: "
                                           f"{str(nl.get('name', '')).split('  ')[0]}. Continue in Nib when ready.")
            last = job.state
            time.sleep(0.5)
        try:
            sm = self.plot_summary(job)
        except Exception:
            traceback.print_exc()
            sm = None
        self.save_progress(job, force=True, finished=(job.state == "done"))
        if self.settings["job"].get("notify", True) and sm:
            title = "Nib – plot complete" if job.state == "done" else "Nib – plot stopped"
            notify(title, f"{sm['file']}: {sm['draw_m']:.1f} m of line in {_hms(sm['plot_secs'])}"
                          + (f" (estimate {_hms(sm['estimate'])})" if sm.get("estimate") else "")
                          + ("" if job.state == "done" else f" – {job.message}"))
        job.summary = sm                           # last: the page shows it once it's there

    def plot_summary(self, job):
        """What a finished (or stopped) plot did: line length per pen and in total, times,
        and the estimate from the start."""
        scale = float((getattr(job, "place", None) or {}).get("scale", 1.0))
        by_id = {l["id"]: l for l in (self.doc or {}).get("layers", [])}
        done = job.state == "done"
        rows = []
        for i, lid in enumerate(job.layer_ids):
            l = by_id.get(lid)
            if l is None or i < job.start_layer or (not done and i > job.layer_idx):
                continue
            n = len(l["paths"])
            sp = job.start_path if i == job.start_layer else None
            if getattr(job, "reverse", False):
                lo, hi = 0, (n - 1 if sp is None else min(sp, n - 1))
            else:
                lo, hi = (0 if sp is None else sp), n - 1
            if not done and i == job.layer_idx:
                if not job.recent and job._next_layer == i:
                    continue                       # stopped during the pen change before this layer
                if getattr(job, "reverse", False):
                    lo = max(lo, job.path_idx)
                else:
                    hi = min(hi, job.path_idx)
            if hi < lo:
                continue
            draw = sum(O.path_length(p) for p in l["paths"][lo:hi + 1]) * scale
            secs = job.layer_secs.get(i)
            if secs is None and not done and i == job.layer_idx and job.pen_change:
                secs = job.elapsed() - job.layer_el0
            rows.append({"name": str(l["name"]).split("  ")[0], "color": l["color"],
                         "draw_m": round(draw / 1000, 3), "paths": hi - lo + 1,
                         "secs": None if secs is None else round(secs, 1)})
        return {
            "file": getattr(job, "file_name", ""), "state": job.state, "message": job.message,
            "pens": rows, "draw_m": round(sum(r["draw_m"] for r in rows), 3),
            "paths": sum(r["paths"] for r in rows),
            "plot_secs": round(job.elapsed(), 1),                     # without pen changes and pauses
            "wall_secs": round((job.t_end or time.time()) - job.t_start, 1),   # from start to end, everything
            "estimate": getattr(job, "estimate", None),
            "errors": job.errors, "lost_acks": self.machine.lost_acks_total - getattr(job, "lost0", 0),
            "ended": time.strftime("%H:%M"),
        }

    def view_info(self):
        """What the page for phones and tablets (view.html) shows – no paths, no settings."""
        st, job = self.machine.status(), self.job
        out = {"connected": st["connected"], "machine": st["state"], "file": self.file_name, "job": None,
               "pos": st["wpos"], "zero_set": st["zero_set"],
               "no_origin": st["no_origin"]}
        if job is None:
            return out
        li = min(job.layer_idx, len(job.layers) - 1)
        elapsed = job.elapsed()
        frac, left = plot_progress(job, elapsed)
        sm = getattr(job, "summary", None)
        out["file"] = job.file_name if job.state in ("running", "paused", "pen_change") else (
            self.file_name or job.file_name)
        out["job"] = {
            "file": job.file_name, "state": job.state, "message": job.message, "layer": li,
            "layers": [{"name": str(l["name"]).split("  ")[0], "color": l["color"]} for l in job.layers],
            "frac": frac, "left": left, "elapsed": elapsed, "errors": job.errors,
            "ended": sm["ended"] if sm else "", "draw_m": sm["draw_m"] if sm else None}
        return out

    def job_info(self):
        if not self.job:
            return None
        info = self.job.info()
        info["layers"] = self.job.layers
        info["layer_ids"] = self.job.layer_ids
        info["reverse"] = getattr(self.job, "reverse", False)
        info["summary"] = getattr(self.job, "summary", None)
        return info


def _layer_weights(paths, scale, m):
    """Rough plot time (s) up to the end of each path, starting with 0: length, travel, pen lifts."""
    fd, ft = max(float(m["feed_draw"]), 1) / 60, max(float(m["feed_travel"]), 1) / 60
    lift = (2 * abs(float(m["z_down"]) - float(m["z_up"])) / (max(float(m["z_feed"]), 1) / 60)
            + float(m.get("pen_up_delay", 0)) + float(m.get("pen_down_delay", 0)) + 0.05)
    out, prev = np.zeros(len(paths) + 1), None
    for i, p in enumerate(paths):
        t = O.path_length(p) * scale / fd + lift
        if prev is not None:
            t += math.dist(prev, p[0]) * scale / ft
        prev = p[-1]
        out[i + 1] = t
    return np.cumsum(out)


def plot_progress(job, elapsed):
    """(part done 0..1, seconds left) of a job. The time left starts from the estimate made when
    the plot began and follows the measured speed more and more."""
    cums = getattr(job, "weights", None)
    if cums is None:
        scale = float((job.place or {}).get("scale", 1.0))
        cums = job.weights = [_layer_weights(p, scale, job.mset) for p in job.paths]

    def drawn(li, path):
        """Share of layer li (s) that lies before the given path."""
        c = cums[li]
        if job.reverse:
            return float(c[-1] if path is None else c[-1] - c[min(len(c) - 1, max(0, path + 1))])
        return float(0 if path is None else c[min(len(c) - 1, max(0, path))])

    total = sum(float(c[-1]) for c in cums)
    if job.state == "done" or total <= 0:
        return 1.0, 0.0
    start = sum(float(c[-1]) for c in cums[:job.start_layer]) + drawn(job.start_layer, job.start_path)
    done = sum(float(c[-1]) for c in cums[:job.layer_idx]) + drawn(job.layer_idx, job.path_idx)
    factor = job.estimate / (total - start) if job.estimate and total > start else 1.15
    since = done - start
    if elapsed > 45 and since > 30:
        w = min(1.0, since / 240)
        factor = factor * (1 - w) + elapsed / since * w
    return min(1.0, done / total), max(0.0, total - done) * factor


APP = App()

# heartbeat of the browser page: when the last window closes, Nib exits.
LIFE = {"last_poll": 0.0, "bye_at": 0.0, "seen": False}
BYE_GRACE = 5        # s after closing (reloading the page checks in again before that)
NO_POLL_LIMIT = 180  # s without a heartbeat (crash; background tabs poll only rarely)


class Handler(BaseHTTPRequestHandler):
    server_version = f"Nib/{VERSION}"
    timeout = 60              # s without any data before a connection is dropped

    def log_message(self, *a):
        pass

    def end_headers(self):
        # no framing by other sites (clickjacking), no MIME sniffing
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    # ------------------------------------------------------------ access check
    # Two ways in: this computer's own browser, as always without a password – and, only with
    # --lan, any other device after signing in (see access.py).
    def _own_origins(self):
        port = self.server.server_address[1]
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _is_local(self):
        """This computer's own browser. The Host must be our own address, too: a different name
        means DNS rebinding – a foreign site pointing its own domain at 127.0.0.1 to read
        Nib's pages."""
        host = (self.headers.get("Host") or "").lower()
        return access.is_this_computer(self.client_address[0]) and f"http://{host}" in self._own_origins()

    def _origin_ok(self):
        """If the browser names an origin, it must be Nib's own page."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if self._is_local():
            return origin in self._own_origins()
        return origin.lower() == "http://" + (self.headers.get("Host") or "").lower()

    def _allowed_api(self, query):
        """API calls need the token (header, or ?token= for navigator.sendBeacon)."""
        if not self._origin_ok():
            return False
        sent = self.headers.get("X-Nib-Token") or (parse_qs(query).get("token") or [""])[0]
        return hmac.compare_digest(sent.encode(), TOKEN.encode())

    _deny_seen = {}           # (method, path, reason, origin, host) -> [time last printed, repeats since]
    _deny_lock = threading.Lock()

    def _deny(self, why):
        # a stale browser tab can knock several times a second: print each kind of
        # refusal at most every 10 s, with the number of repeats in between
        origin, host = self.headers.get("Origin"), self.headers.get("Host")
        key = (self.command, urlparse(self.path).path, why, origin, host)
        now = time.time()
        with Handler._deny_lock:
            seen = Handler._deny_seen.setdefault(key, [0.0, 0])
            show = now - seen[0] >= 10
            repeats = seen[1]
            seen[:] = [now, 0] if show else [seen[0], seen[1] + 1]
        if show:
            more = f" – {repeats} more since the last message" if repeats else ""
            print(f"Blocked request {key[0]} {key[1]}: {why} (Origin: {origin}, Host: {host}){more}")
        self._drain()
        data = json.dumps({"error": "Forbidden"}).encode()
        self.send_response(403)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _drain(self):
        """Read a (small) request body that won't be used before answering: answering while
        the client is still sending makes Windows reset the connection, and the client sees
        an error instead of the reply."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 1 << 20:
                self.rfile.read(n)
            elif n:
                self.close_connection = True
        except (ValueError, OSError):
            self.close_connection = True

    def _check(self, url):
        """True if the request may proceed; otherwise it has been answered."""
        if not self._is_local():
            data = getattr(self.server, "access", None)
            if data is None:
                self._deny("wrong Host")
                return False
            if access.is_internet(self.client_address[0]):
                self._deny("from the internet")
                return False
            if url.path == "/login":
                if self.command == "POST":
                    self._login(data)
                    return False
                return True
            if not access.signed_in(data, self.headers.get("Cookie")):
                if self.command == "GET" and url.path in ("/", "/view"):
                    self._redirect("/login" + ("?next=/view" if url.path == "/view" else ""))
                    return False
                if not (self.command == "GET" and re.fullmatch(r"/style\.css|/fonts/[\w-]+\.woff2", url.path)):
                    self._deny("not signed in")
                    return False
        if url.path.startswith("/api/") and not self._allowed_api(url.query):
            self._deny("missing/invalid token or foreign Origin")
            return False
        return True

    def _redirect(self, to, cookie=None):
        self.send_response(303)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _login(self, data):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 4096 or not self._origin_ok():
            self._deny("bad sign-in request")
            return
        form = parse_qs(self._body().decode("utf-8", "replace"))
        view = (form.get("next") or [""])[0] == "/view"
        addr = self.client_address[0]
        res = access.check_password(data, (form.get("password") or [""])[0], addr)
        if res == "ok":
            self._redirect("/view" if view else "/", access.new_cookie(data))
            return
        print(f"Sign-in refused ({res}) from {addr}")
        self._redirect(f"/login?error={res}" + ("&next=/view" if view else ""))

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        url = urlparse(self.path)
        if not self._check(url):
            return
        path = url.path
        try:
            if path == "/api/status":
                LIFE["last_poll"], LIFE["seen"] = time.time(), True
                try:
                    since = int((parse_qs(url.query).get("log") or ["0"])[0])
                except ValueError:
                    since = 0
                return self._json({"machine": APP.machine.status() | {"origin_home": APP.origin_is_home()},
                                   "job": APP.job_info(),
                                   "area": allowed_area(APP.settings["machine"], APP.machine),
                                   "mset": APP.settings["machine"],
                                   "vmax": speed_limits(APP.machine.fw),
                                   "done": APP.done_marks(), "rev": APP.doc_rev,
                                   "log": APP.machine.log_since(since)})
            if path == "/api/view":
                return self._json(APP.view_info())
            if path == "/api/ports":
                return self._json({"ports": list_ports()})
            if path == "/api/settings":
                return self._json(APP.settings)
            if path == "/api/defaults":
                return self._json(DEFAULTS)
            if path == "/api/vpype":
                exe = VP.find_vpype()
                try:
                    names = VP.pipelines(DATA)
                except OSError:
                    names = []
                return self._json({"found": bool(exe), "path": exe or "", "pipelines": names,
                                   "folder": os.path.join(DATA, "vpype")})
            if path == "/api/doc":
                return self._json(APP.with_layer_memory(APP.doc_json()))
            return self._static(path)
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": str(e)}, 500)

    def _static(self, path):
        path = {"/": "/index.html", "/view": "/view.html", "/login": "/login.html"}.get(path, path)
        fp = os.path.normpath(os.path.join(WEB, path.lstrip("/")))
        if not fp.startswith(WEB) or not os.path.isfile(fp):
            self.send_error(404)
            return
        with open(fp, "rb") as f:
            data = f.read()
        if path in ("/index.html", "/view.html"):
            data = data.replace(TOKEN_PLACEHOLDER, TOKEN.encode())
        self.send_response(200)
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        url = urlparse(self.path)
        if not self._check(url):
            return
        path = url.path
        try:
            if path == "/api/upload":
                name = unquote(self.headers.get("X-Filename", "file.svg"))
                return self._json(APP.upload(name, self._body()))
            # JSON only: browsers can't send that cross-site without a CORS preflight,
            # which this server never approves
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._drain()
                return self._json({"error": "Expected Content-Type: application/json"}, 415)
            body = json.loads(self._body() or b"{}")
            return self._json(self.route(path, body))
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def route(self, path, b):
        M = APP.machine
        S = APP.settings
        mset = S["machine"]
        busy = APP.job and APP.job.state in ("running", "paused", "pen_change")

        if path == "/api/bye":
            LIFE["bye_at"] = time.time()
            return {"ok": True}
        if path == "/api/settings":
            APP.settings = deep_merge(S, b)
            changed = clamp_speeds(APP.settings["machine"], M.fw)
            if changed:
                M._log("warn", "Capped at firmware maximum: " + ", ".join(changed))
            APP.save_settings()
            return APP.settings
        if path == "/api/memory":
            if busy:
                return {"ok": False}
            if b.get("clear_done"):
                APP.clear_done()
            else:
                APP.remember(**{k: b[k] for k in ("place", "order", "reverse") if k in b})
            return {"ok": True, "done": APP.done_marks()}
        if path == "/api/process":
            return APP.process(b, b.get("hidden"), light=bool(b.get("light")))
        if path == "/api/hatch_test/load":
            if busy:
                return {"error": "Not possible while plotting"}
            return APP.load_hatch_test(b)
        if path == "/api/hatch_test/close":
            if busy:
                return {"error": "Not possible while plotting"}
            return APP.close_hatch_test()
        if path == "/api/connect":
            S["connection"] = {"port": b["port"], "baud": int(b.get("baud", 115200))}
            APP.save_settings()
            try:
                M.connect(b["port"], b.get("baud", 115200))
            except Exception as e:
                M.disconnect()
                if sys.platform.startswith("linux") and (getattr(e, "errno", None) == 13
                                                         or "Permission denied" in str(e)):
                    return {"error": f"Connection failed: no permission for {b['port']}. Add your user to "
                                     "the 'dialout' group (sudo usermod -aG dialout $USER), then log out "
                                     "and back in."}
                return {"error": f"Connection failed: {e}. Is the UUNA software or a second Nib still running?"}
            return {"ok": True}
        if path == "/api/disconnect":
            M.disconnect()
            return {"ok": True}
        if path == "/api/vpype/open":
            # show the pipeline folder in the file manager (Nib runs on this computer)
            folder = VP.pipeline_dir(DATA)
            if not self._is_local():
                return {"error": f"The folder is on the computer Nib runs on: {folder}"}
            try:
                if sys.platform == "win32":
                    os.startfile(folder)
                else:
                    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
            except OSError as e:
                return {"error": f"Couldn't open the folder {folder} ({e})"}
            return {"ok": True}

        if not M.connected:
            return {"error": "Plotter not connected"}

        # real-time commands always work
        if path == "/api/feedhold":
            M.realtime(b"!")
            return {"ok": True}
        if path == "/api/job/pause":
            APP.job and APP.job.pause()
            return {"ok": True}
        if path == "/api/job/resume":
            APP.job and APP.job.resume()
            return {"ok": True}
        if path == "/api/job/stop":
            if APP.job:
                APP.job.abort(mset["z_up"], mset["z_feed"])
            return {"ok": True}
        if path == "/api/reset":
            M.soft_reset_keep_origin(mset["z_up"], mset["z_feed"])
            return {"ok": True}
        if path == "/api/job/start":
            return APP.start_job(b)

        # during a pen change, jogging, moving the pen and resetting the origin are allowed
        changing = APP.job and APP.job.state == "pen_change"
        if busy and not (changing and path in (
                "/api/jog", "/api/jog/cancel", "/api/pen", "/api/zero", "/api/goto_zero")):
            return {"error": "Not possible while plotting"}

        if path == "/api/command":
            for line in str(b.get("gcode", "")).replace(";", "\n").splitlines():
                if line.strip():
                    M.send(line)
            return {"ok": True}
        if path == "/api/jog":
            dx, dy = float(b.get("x", 0)), float(b.get("y", 0))
            if mset.get("limits_on", True) and (dx or dy):
                # current position in sheet coordinates, clamp the target to the work area
                wx, wy = M.status()["wpos"][:2]
                cx, cy = G.from_machine(wx, wy, mset)
                ax0, ay0, ax1, ay1 = allowed_area(mset, M)
                # if already outside, only allow moves back into the area
                tx = min(max(cx + dx, min(ax0, cx)), max(ax1, cx))
                ty = min(max(cy + dy, min(ay0, cy)), max(ay1, cy))
                if abs(tx - (cx + dx)) > 1e-6 or abs(ty - (cy + dy)) > 1e-6:
                    M._log("warn", f"Jog stopped at the limit (allowed X {ax0:.1f}–{ax1:.1f}, "
                                   f"Y {ay0:.1f}–{ay1:.1f} mm from origin)")
                dx, dy = tx - cx, ty - cy
            mx, my = G.to_machine(dx, dy, mset)
            parts = []
            if mx:
                parts.append(f"X{mx:.3f}")
            if my:
                parts.append(f"Y{my:.3f}")
            if b.get("z"):
                dz = float(b["z"])
                zl = M.z_limits() if mset.get("limits_on", True) else None
                if zl:
                    cz = M.status()["wpos"][2]
                    tz = min(max(cz + dz, min(zl[0], cz)), max(zl[1], cz))
                    if abs(tz - (cz + dz)) > 1e-6:
                        M._log("warn", f"Z stopped at the limit (allowed {zl[0]:.2f} to {zl[1]:.2f} mm)")
                    dz = tz - cz
                if abs(dz) > 1e-6:
                    parts.append(f"Z{dz:.3f}")
            if parts:
                M.send(f"$J=G21G91{''.join(parts)}F{int(mset['jog_feed'])}", tag=None)
            return {"ok": True}
        if path == "/api/jog/cancel":
            M.realtime(b"\x85")
            return {"ok": True}
        if path == "/api/pen":
            z = mset["z_down"] if b.get("down") else mset["z_up"]
            err = M.z_check(z)
            if err:
                return {"error": err}
            M.send(f"G90 G1 Z{z} F{int(mset['z_feed'])}", tag=None)
            return {"ok": True}
        if path == "/api/zero":
            if changing and mset.get("limits_on", True):
                # the plot must still fit the work area with the new origin
                st = M.status()
                err = check_limits(APP.doc["bbox"], APP.job.place, mset, M, wco_xy=st["mpos"][:2])
                if err:
                    return {"error": "Can't set the origin here – " + err}
            M.send("G92 X0 Y0", tag="console")
            if changing:
                M._log("info", "Origin reset during pen change")
            M.zero_set = True
            return {"ok": True}
        if path in ("/api/goto_zero", "/api/goto_machine_zero"):
            # raise the pen (configured height if valid, otherwise all the way up)
            lift = (f"G90 G1 Z{mset['z_up']} F{int(mset['z_feed'])}" if M.z_check(mset["z_up"]) is None
                    else f"G90 G53 G1 Z0 F{int(mset['z_feed'])}")
            for _ in range(40):              # just connected: the origin is reported within seconds
                if M.wco_known or not M.connected:
                    break
                time.sleep(0.1)
            # after switching on, the house and "Machine home" lead to the same point, which
            # becomes the origin. During a plot's pen change the origin is never touched.
            first = M.no_origin() and not changing
            if path == "/api/goto_zero" and not first:
                move = f"G1 X0 Y0 F{int(mset['feed_travel'])}"
            else:
                # G53 = machine coordinates -> power-on corner, the origin stays unchanged
                hx, hy = home_point(mset, M)
                move = f"G53 G1 X{hx:g} Y{hy:g} F{int(mset['feed_travel'])}"
                M._log("info", f"Moving to machine home ({edge_distance(mset):g} mm from the power-on corner)"
                               + (" – it becomes the origin" if first else ""))
            M.queue_lines([lift, move], None)
            if first:
                M.queue_lines(["G4 P0.01"], None)            # wait until the move has finished
                M.queue_lines(["G92 X0 Y0"], "origin")
            return {"ok": True}
        if path == "/api/unlock":
            if M.state.startswith("Alarm"):
                # this firmware requires a reset after an alarm ("Reset to continue").
                # the origin is kept.
                M._log("info", "Clearing alarm (reset, origin is kept)…")
                M.soft_reset_keep_origin(mset["z_up"], mset["z_feed"])
            else:
                M.send("$X")
            return {"ok": True}
        if path == "/api/frame":
            if APP.doc is None:
                return {"error": "No file loaded"}
            place = b.get("place", S["place"])
            err = check_limits(APP.doc["bbox"], place, mset, M) or M.z_check(mset["z_up"])
            if err:
                return {"error": err}
            M.queue_lines(G.frame_gcode(APP.doc["bbox"], place, mset), None)
            M._log("info", "Tracing the frame (pen up)")
            return {"ok": True}
        return {"error": f"Unknown command {path}"}


def hatch_test_options(b):
    """(angle, cross, join) of a hatch test request (JSON body or query string)."""
    try:
        angle = float(b.get("angle", 45)) % 180
    except (TypeError, ValueError):
        angle = 45.0
    join = b.get("join", True)
    return angle, b.get("mode") == "cross", join not in (False, "false", "0")


def _hms(sec):
    sec = int(round(sec or 0))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _job_busy():
    return bool(APP.job and APP.job.state in ("running", "paused", "pen_change"))


def watchdog(srv):
    """Shuts the server down when no browser window is open any more – never during a plot."""
    told = False
    while True:
        time.sleep(1)
        if _job_busy():
            if LIFE["bye_at"] and LIFE["last_poll"] < LIFE["bye_at"] and not told:
                print("Browser closed – the plot continues, Nib exits afterwards.")
                told = True
            continue
        now = time.time()
        closed = LIFE["bye_at"] and LIFE["last_poll"] < LIFE["bye_at"] and now - LIFE["bye_at"] > BYE_GRACE
        lost = LIFE["seen"] and now - LIFE["last_poll"] > NO_POLL_LIMIT
        if closed or lost:
            print("Browser closed – Nib is exiting.")
            srv.shutdown()
            return


class _Server(ThreadingHTTPServer):
    # bind the port exclusively: on Windows SO_REUSEADDR would otherwise let a second
    # Nib bind the same port – requests then end up at the wrong program.
    # (elsewhere SO_REUSEADDR only allows a restart right after Nib was closed)
    allow_reuse_address = sys.platform != "win32"
    access = None             # password data (access.load) while reachable from the network

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)    # IPv4 as well
        port = self.server_address[1]
        if port and self.allow_reuse_address:
            # macOS lets "all addresses" and "127.0.0.1" share a port: look for a running Nib first
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    raise OSError(errno.EADDRINUSE, f"Port {port} is already in use – is Nib already running?")
        # not HTTPServer.server_bind(): its name lookup can take half a minute on macOS
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


class _LanServer(_Server):
    # IPv6 too: some routers hand out only IPv6 addresses for the names of devices at home
    address_family = socket.AF_INET6


def make_server(port=PORT, fallback=False, lan=None):
    """Create the HTTP server. With fallback=True a free port is used if the port is taken.
    lan = password data (access.load): also reachable from other devices in the network."""
    if lan:
        try:
            srv = _LanServer(("::", port), Handler)
        except OSError as e:
            if e.errno in (errno.EADDRINUSE, errno.EACCES):
                raise
            srv = _Server(("0.0.0.0", port), Handler)      # IPv6 switched off on this computer
        srv.access = lan
        return srv
    try:
        return _Server(("127.0.0.1", port), Handler)
    except OSError:
        if not fallback:
            raise
        return _Server(("127.0.0.1", 0), Handler)


def ask_password():
    """python server.py --set-password"""
    print("Password for using Nib from other devices in your network (nothing is shown while you type).")
    pw = getpass.getpass("New password: ")
    if pw != getpass.getpass("Repeat it: "):
        sys.exit("The two entries differ – nothing was changed.")
    try:
        access.set_password(ACCESS_FILE, pw)
    except ValueError as e:
        sys.exit(f"{e} Nothing was changed.")
    print("Password saved. It applies from the next start with --lan; every device has to sign in again.")


def main():
    # a crash inside a library (e.g. the serial port) otherwise ends Nib without any message
    faulthandler.enable()
    if hasattr(signal, "SIGUSR1"):
        # "kill -USR1 <pid>" writes what every thread is doing into the log (for a hang)
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    if "--set-password" in sys.argv:
        ask_password()
        return
    no_browser = "--no-browser" in sys.argv
    port = PORT
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    lan = None
    if "--lan" in sys.argv:
        lan = access.load(ACCESS_FILE)
        if lan is None:
            print("No password set, so Nib stays reachable from this computer only. "
                  "Set one with:  python server.py --set-password")
    srv = make_server(port, lan=lan)
    url = f"http://127.0.0.1:{port}/"
    print(f"{time.strftime('%d.%m.%Y %H:%M:%S')}  Nib running at {url}  (Ctrl+C to quit)")
    if lan:
        print(f"In the network: http://{socket.gethostname()}:{port}/  (phones and tablets: /view)")
    if not no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    if "--keep-running" not in sys.argv and "--lan" not in sys.argv:
        threading.Thread(target=watchdog, args=(srv,), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        APP.machine.disconnect()


if __name__ == "__main__":
    main()
