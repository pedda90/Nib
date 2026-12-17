"use strict";
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let S = null;            // settings (server)
let doc = null;          // loaded document
let order = [];          // [{id, on}]
let st = null;           // last machine status
let job = null;          // last job status
let logSeq = 0;
let resumeInfo = null;
let doneMarks = {};      // {layer key: date} – layers of this file that were plotted to the end
let startSel = null;     // {id, path} – start point (original path index)
let pickMode = false;
let jogStep = 10;
const view = { s: 1, ox: 0, oy: 0 };
let serverArea = null;   // allowed area from the server (incl. firmware limits)
const area = () => serverArea || [0, 0, S.machine.max_x, S.machine.max_y];

// ------------------------------------------------------------------ helpers
// access token for the local API (inserted into index.html by the server at every start)
const TOKEN = document.querySelector('meta[name="nib-token"]').content;
const AUTH = { "X-Nib-Token": TOKEN };
let forbidden = false;     // the server no longer accepts this page's token (see onForbidden)
const withToken = (path) => `${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(TOKEN)}`;

// several devices can have Nib open: the server counts every change of the drawing
let docRev = null;         // the count this page shows
let docLoading = 0;        // requests under way that change the drawing
const changesDoc = (path) => /^\/api\/(process|hatch_test)/.test(path);
function tookRev(j) { if (j && typeof j.rev === "number") docRev = Math.max(docRev || 0, j.rev); }

async function api(path, body) {
  if (changesDoc(path)) docLoading++;
  try {
    const r = await fetch(path, body === undefined ? { headers: AUTH } : {
      method: "POST", headers: { ...AUTH, "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (r.status === 403) {
      onForbidden();
      return { error: "Forbidden" };
    }
    const j = await r.json();
    if (j && j.error) logLocal("err", j.error);
    tookRev(j);
    return j;
  } catch (e) {
    logLocal("err", "Can't reach the Nib server – is it still running?");
    return { error: String(e) };
  } finally {
    if (changesDoc(path)) docLoading--;
  }
}
const getPath = (o, p) => p.split(".").reduce((a, k) => (a ? a[k] : undefined), o);
function setPath(o, p, v) {
  const ks = p.split("."); let a = o;
  ks.slice(0, -1).forEach((k) => (a = a[k] = a[k] || {}));
  a[ks[ks.length - 1]] = v;
}
function nested(p, v) { const o = {}; setPath(o, p, v); return o; }
const fmtNum = (v, d = 0) => Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
function fmtTime(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
const jobActive = () => job && ["running", "paused", "pen_change"].includes(job.state);
const connected = () => st && st.connected;

/* Number fields accept "1.5" as well as "1,5". Browsers' own number fields take only the decimal
   separator of the system language, so they become text fields with a decimal keyboard; a comma
   turns into a dot while typing, so every parseFloat(el.value) keeps working. Arrow up/down step
   by the field's step (within min/max) like in a number field. */
function decimalize(root) {
  const els = root.matches && root.matches("input[type=number]") ? [root] : root.querySelectorAll("input[type=number]");
  els.forEach((el) => {
    el.type = "text"; el.inputMode = "decimal"; el.dataset.num = "";
    el.autocomplete = "off"; el.spellcheck = false;
  });
}
document.addEventListener("input", (e) => {
  const el = e.target;
  if (!(el instanceof HTMLInputElement) || !("num" in el.dataset)) return;
  const clean = el.value.replace(/,/g, ".").replace(/[^0-9.\-]/g, "");
  if (clean !== el.value) {
    const pos = Math.max(0, (el.selectionStart || 0) - (el.value.length - clean.length));
    el.value = clean;
    el.setSelectionRange(pos, pos);
  }
}, true);
document.addEventListener("keydown", (e) => {
  const el = e.target;
  if (e.key === "Enter" && el instanceof HTMLInputElement && "num" in el.dataset) { el.blur(); return; }   // done editing
  if (!(el instanceof HTMLInputElement) || !("num" in el.dataset) || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
  e.preventDefault();
  const step = parseFloat(el.getAttribute("step")) || 1;
  const dec = Math.max((String(step).split(".")[1] || "").length, (el.value.split(".")[1] || "").length);
  let v = parseFloat(el.value);
  if (isNaN(v)) v = 0;
  v += e.key === "ArrowUp" ? step : -step;
  const lo = parseFloat(el.getAttribute("min")), hi = parseFloat(el.getAttribute("max"));
  if (!isNaN(lo)) v = Math.max(lo, v);
  if (!isNaN(hi)) v = Math.min(hi, v);
  el.value = String(+v.toFixed(Math.min(dec, 6)));
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}, true);
decimalize(document);
new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1) decimalize(n); })))
  .observe(document.body, { childList: true, subtree: true });

let saveTimer = null;
function saveSettings(partial) {
  clearTimeout(saveTimer);
  pendingSave = deepMerge(pendingSave, partial);
  saveTimer = setTimeout(() => { api("/api/settings", pendingSave); pendingSave = {}; }, 300);
  remember();
}
let pendingSave = {};
const stable = (o) => JSON.stringify(Object.keys(o).sort().map((k) => [k, o[k]]));
const saveTimer_active = () => Object.keys(pendingSave).length > 0;
let lastVmax = "";
function applySpeedLimits(v) {
  const key = JSON.stringify(v || null);
  if (key === lastVmax) return;
  lastVmax = key;
  const [vxy, vz] = v || [null, null];
  for (const k of ["feed_draw", "feed_travel", "jog_feed", "z_feed"]) {
    const el = $(`[data-set="machine.${k}"]`);
    const lim = k === "z_feed" ? vz : vxy;
    if (lim) { el.max = lim; el.title = `max ${lim} mm/min (plotter firmware)`; }
    else { el.removeAttribute("max"); el.title = ""; }
  }
  $("#speedHint").textContent = vxy ? `Plotter maximum: X/Y ${fmtNum(vxy)} mm/min, Z ${fmtNum(vz)} mm/min` : "";
}
function deepMerge(a, b) {
  const o = { ...a };
  for (const k in b) o[k] = (b[k] && typeof b[k] === "object" && !Array.isArray(b[k])) ? deepMerge(o[k] || {}, b[k]) : b[k];
  return o;
}

// ------------------------------------------------------------ placement
// identical to gcode.py make_placer()
function placedSize() {
  const b = doc.bbox, p = S.place;
  let w = b[2] - b[0], h = b[3] - b[1];
  if (((p.rotate | 0) % 180) === 90) [w, h] = [h, w];
  return [w * p.scale, h * p.scale];
}
function makePlacer() {
  const [minx, miny, maxx, maxy] = doc.bbox;
  const w = maxx - minx, h = maxy - miny;
  const { x: ox, y: oy, scale: s } = S.place;
  const r = ((S.place.rotate | 0) % 360 + 360) % 360;
  return (x, y) => {
    let u = x - minx, v = y - miny;
    if (r === 90) [u, v] = [h - v, u];
    else if (r === 180) [u, v] = [w - u, h - v];
    else if (r === 270) [u, v] = [v, w - u];
    return [ox + u * s, oy + v * s];
  };
}
function machineToPaper(x, y) {
  const m = S.machine;
  if (m.invert_x) x = -x;
  if (m.invert_y) y = -y;
  if (m.swap_xy) [x, y] = [y, x];
  return [x, y];
}

// ---------------------------------------------------------------- time
/* Time model like the controller's motion planner: trapezoidal speed profiles with
   acceleration, corner speeds from the junction deviation and a full stop for every pen
   lift. Short hatching strokes are dominated by accelerating and lifting, not by the feed.
   The plain model is then scaled by a factor learned from real plots (timeFactor), and
   while plotting by the measured speed of the current layer. */
const ACCEL_DEFAULT = { xy: 1000, z: 500, jd: 0.01 };   // mm/s², mm (used if the firmware does not report them)
function accel() {
  const a = (st && st.accel) || {};
  return { xy: a.xy || ACCEL_DEFAULT.xy, z: a.z || ACCEL_DEFAULT.z, jd: a.jd || ACCEL_DEFAULT.jd };
}
function blockTime(L, v0, v1, vn, a) {
  const da = (vn * vn - v0 * v0) / (2 * a), dd = (vn * vn - v1 * v1) / (2 * a);
  if (da + dd <= L) return (vn - v0) / a + (vn - v1) / a + (L - da - dd) / vn;
  const vp = Math.sqrt(Math.max((2 * a * L + v0 * v0 + v1 * v1) / 2, v0 * v0, v1 * v1));
  return Math.max(0, vp - v0) / a + Math.max(0, vp - v1) / a;
}
let _segL = new Float64Array(256), _segX = new Float64Array(256), _segY = new Float64Array(256), _vj = new Float64Array(257);
function polyTime(p, s, v, a, jd) {         // p = [x0,y0,x1,y1,…] in design units, s = scale
  const n = p.length / 2 - 1;
  if (n <= 0) return 0;
  if (n + 1 > _vj.length) {
    const k = 2 * n + 2;
    _segL = new Float64Array(k); _segX = new Float64Array(k); _segY = new Float64Array(k); _vj = new Float64Array(k + 1);
  }
  let m = 0;
  for (let i = 0; i < n; i++) {
    const dx = (p[2 * i + 2] - p[2 * i]) * s, dy = (p[2 * i + 3] - p[2 * i + 1]) * s, L = Math.sqrt(dx * dx + dy * dy);
    if (L > 1e-9) { _segL[m] = L; _segX[m] = dx / L; _segY[m] = dy / L; m++; }
  }
  if (!m) return 0;
  const k0 = a * jd;
  _vj[0] = 0; _vj[m] = 0;
  for (let i = 1; i < m; i++) {
    const c = -(_segX[i - 1] * _segX[i] + _segY[i - 1] * _segY[i]);
    if (c > 0.999999) _vj[i] = 0;
    else if (c < -0.999999) _vj[i] = v;
    else { const h = Math.sqrt(0.5 * (1 - c)); _vj[i] = Math.min(v, Math.sqrt(k0 * h / (1 - h))); }
  }
  for (let i = m - 1; i > 0; i--) _vj[i] = Math.min(_vj[i], Math.sqrt(_vj[i + 1] * _vj[i + 1] + 2 * a * _segL[i]));
  for (let i = 1; i < m; i++) _vj[i] = Math.min(_vj[i], Math.sqrt(_vj[i - 1] * _vj[i - 1] + 2 * a * _segL[i - 1]));
  let t = 0;
  for (let i = 0; i < m; i++) t += blockTime(_segL[i], _vj[i], _vj[i + 1], v, a);
  return t;
}
/* Cumulative model seconds of a layer: cum[i] = time before path i starts, cum[n] = whole layer
   (travel to the path, pen down, drawing, pen up). The time of every single path is cached
   (hiding a sublayer only re-adds them up); the sum is cached per path list and settings. */
let _ptKey = "", _pt = new WeakMap();
function layerCum(l) {
  const m = S.machine, s = S.place.scale, A = accel();
  const key = [m.feed_draw, m.feed_travel, m.z_feed, m.z_up, m.z_down, m.pen_up_delay, m.pen_down_delay,
    s, A.xy, A.z, A.jd].join("|");
  if (l._tk === key && l._cumOf === l.paths && l._cum) return l._cum;
  if (_ptKey !== key) { _ptKey = key; _pt = new WeakMap(); }
  const fd = Math.max(m.feed_draw, 1) / 60, ft = Math.max(m.feed_travel, 1) / 60, zf = Math.max(m.z_feed, 1) / 60;
  const dz = Math.abs(m.z_down - m.z_up);
  const lift = 2 * (dz > 0 ? blockTime(dz, 0, 0, zf, A.z) : 0) + (+m.pen_up_delay || 0) + (+m.pen_down_delay || 0);
  const paths = l.paths || [];
  const cum = new Float64Array(paths.length + 1);
  const tr = [0, 0, 0, 0];
  let t = 0, lx = null, ly = null;
  for (let i = 0; i < paths.length; i++) {
    const p = paths[i];
    cum[i] = t;
    if (lx !== null) { tr[0] = lx; tr[1] = ly; tr[2] = p[0]; tr[3] = p[1]; t += polyTime(tr, s, ft, A.xy, A.jd); }
    let pt = _pt.get(p);
    if (pt === undefined) { pt = polyTime(p, s, fd, A.xy, A.jd); _pt.set(p, pt); }
    t += lift + pt;
    lx = p[p.length - 2]; ly = p[p.length - 1];
  }
  cum[paths.length] = t;
  l._tk = key; l._cum = cum; l._cumOf = l.paths;
  return cum;
}
function timeFactor() {
  let f = 1;
  try { f = +localStorage.getItem("timeFactor") || 1; } catch { /* no storage */ }
  return Math.min(4, Math.max(0.25, f));
}
function learnTimeFactor(r) {          // r = measured / model of a finished layer
  const f = Math.min(4, Math.max(0.25, timeFactor() * 0.6 + r * 0.4));
  try { localStorage.setItem("timeFactor", String(f)); } catch { /* no storage */ }
}
function layerSeconds(l) {
  const c = layerCum(l);
  return c[c.length - 1] * timeFactor();
}

// --------------------------------------------------------------- Theme
// preview colors come from the CSS variables (light/dark)
let TC = {};
function readTheme() {
  const cs = getComputedStyle(document.documentElement);
  for (const k of ["accent", "accent-text", "text", "muted", "faint", "bad", "ok", "paper", "grid", "table", "panel"])
    TC[k] = cs.getPropertyValue("--" + k).trim();
  TC.dark = cs.getPropertyValue("color-scheme").trim() === "dark";
}
const THEMES = ["system", "light", "dark"];
const THEME_ICON = { system: "#i-auto", light: "#i-sun", dark: "#i-moon" };
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  $("#btnTheme use").setAttribute("href", THEME_ICON[t] || THEME_ICON.system);
  $("#btnTheme").title = `Theme: ${t} (click to change)`;
  readTheme(); scheduleDraw();
}
let theme = "system";
try { theme = localStorage.getItem("theme") || "system"; } catch (e) { /* ignore */ }
$("#btnTheme").onclick = () => {
  theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
  try { localStorage.setItem("theme", theme); } catch (e) { /* ignore */ }
  applyTheme(theme);
};
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { readTheme(); scheduleDraw(); });

// collapsible sections (state is remembered)
(function folds() {
  let F = {};
  try { F = JSON.parse(localStorage.getItem("folds")) || {}; } catch (e) { F = {}; }
  const DEFAULT_CLOSED = { secMachine: true, secOpt: true, secHatch: true };
  $$("section.fold").forEach((sec) => {
    const closed = sec.id in F ? F[sec.id] : !!DEFAULT_CLOSED[sec.id];
    sec.classList.toggle("closed", closed);
    sec.querySelector("h2").onclick = () => {
      F[sec.id] = sec.classList.toggle("closed");
      scheduleDraw();
      try { localStorage.setItem("folds", JSON.stringify(F)); } catch (e) { /* ignore */ }
    };
  });
})();

// --------------------------------------------------------------- Canvas
const cv = $("#cv"), ctx = cv.getContext("2d");
let drawQueued = false;
function scheduleDraw() { if (!drawQueued) { drawQueued = true; requestAnimationFrame(draw); } }
function resizeCanvas() {
  const r = cv.getBoundingClientRect(), d = devicePixelRatio || 1;
  cv.width = Math.round(r.width * d); cv.height = Math.round(r.height * d);
  scheduleDraw();
}
function fitView() {
  const r = cv.getBoundingClientRect();
  const pw = S.paper.w, ph = S.paper.h, pad = 30;
  view.s = Math.min((r.width - 2 * pad) / pw, (r.height - 2 * pad) / ph);
  view.ox = (r.width - pw * view.s) / 2; view.oy = (r.height - ph * view.s) / 2;
  scheduleDraw();
}
const toScreen = (x, y) => [x * view.s + view.ox, y * view.s + view.oy];
const toPaper = (sx, sy) => [(sx - view.ox) / view.s, (sy - view.oy) / view.s];

const isReverse = () => !!(S && S.job && S.job.reverse) && !(doc && doc.gcode);   // G-code: always forwards
const enabledIds = () => order.filter((o) => o.on).map((o) => o.id);

/* What is already on paper? Returns a function idx -> true/false (or null = no display).
   During/after a plot: the plot's progress. Otherwise: the chosen start point
   (everything before it counts as already plotted). */
function doneFn(layerId) {
  const showJob = job && job.layer_ids && (jobActive() || (["aborted", "done"].includes(job.state) && !startSel));
  if (showJob) {
    const i = job.layer_ids.indexOf(layerId);
    if (i < 0) return null;
    if (job.state === "done" || i < job.layer) return () => true;
    if (i > job.layer) return () => false;
    return job.reverse ? (idx) => idx > job.path : (idx) => idx < job.path;
  }
  if (startSel) {
    const ids = enabledIds(), pos = ids.indexOf(startSel.id), i = ids.indexOf(layerId);
    if (pos < 0 || i < 0) return null;
    if (i < pos) return () => true;
    if (i > pos) return () => false;
    return isReverse() ? (idx) => idx > startSel.path : (idx) => idx < startSel.path;
  }
  return null;
}

/* Ink like on paper: the transparent part multiplies with what is
   underneath (a colour filter, overlaps get darker), the opaque part covers it.
   Fineliner ≈ 10 % opaque, gel/paint pens ≈ 95 % – then the plot order matters. */
const INK_OPACITY = { fineliner: 0.1, opaque: 0.95 };
const inkView = { ink: "fineliner", penW: 0.3 };
try { Object.assign(inkView, JSON.parse(localStorage.getItem("inkView")) || {}); } catch (e) { /* ignore */ }
// pen width: always two decimals (0.01 mm steps)
const penW2 = (v) => Math.round(Math.min(3, Math.max(0.01, v)) * 100) / 100;
inkView.penW = penW2(+inkView.penW || 0.3);
$("#ink").value = inkView.ink; $("#penW").value = inkView.penW.toFixed(2);
function saveInkView() {
  inkView.ink = $("#ink").value;
  inkView.penW = penW2(parseFloat($("#penW").value) || 0.3);
  $("#penW").value = inkView.penW.toFixed(2);
  try { localStorage.setItem("inkView", JSON.stringify(inkView)); } catch (e) { /* ignore */ }
  scheduleDraw();
}
$("#ink").onchange = saveInkView;
// paper colour (preview only); empty = the theme's paper white
const paperColor = () => (S && S.paper && S.paper.color) || TC.paper;
function luma(c) {
  let h = String(c || "").trim().replace("#", "");
  if (h.length === 3) h = [...h].map((x) => x + x).join("");
  if (!/^[0-9a-f]{6}/i.test(h)) return 1;
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
// how much a pen covers: a pen lighter than the paper (white gel pen on black paper)
// can only show if it is opaque, whatever ink type is selected
function inkOpacity(color) {
  const op = INK_OPACITY[inkView.ink] ?? 0.1;
  return luma(color) > luma(paperColor()) + 0.08 ? Math.max(op, 0.95) : op;
}
// the sheet: paper colour and the 10/50 mm grid, for a view with scale s and offset ox/oy
function drawSheet(g, s, ox, oy) {
  const pw = S.paper.w * s, ph = S.paper.h * s;
  g.fillStyle = paperColor(); g.fillRect(ox, oy, pw, ph);
  const dark = luma(paperColor()) < 0.45;
  for (const [step, alpha] of [[10, 1], [50, 2.2]]) {
    g.strokeStyle = dark ? "rgba(255,255,255,.07)" : TC.grid; g.globalAlpha = Math.min(1, alpha);
    g.lineWidth = alpha > 1 ? 1.2 : 1; g.beginPath();
    for (let x = step; x < S.paper.w; x += step) { const sx = Math.round(x * s + ox) + .5; g.moveTo(sx, oy); g.lineTo(sx, oy + ph); }
    for (let y = step; y < S.paper.h; y += step) { const sy = Math.round(y * s + oy) + .5; g.moveTo(ox, sy); g.lineTo(ox + pw, sy); }
    g.stroke();
  }
  g.globalAlpha = 1;
}
$("#penW").onchange = saveInkView;
/* Preview cache. Drawing tens of thousands of paths is the expensive part, so:
   - every pen colour is drawn once into its own offscreen canvases, flat colour on
     transparent: "dn" = finished (or all) paths, "td" = paths still to come. Showing,
     hiding or reordering colours only re-composites these images; hiding a sublayer
     redraws only its own colour.
   - the composites "cv" (ink) and "tc" (faded preview of what is still to come) are
     multiplied onto the sheet like ink: multiply with the colour, then a little opaque
     cover (INK_OPACITY) – the order of the colours matters for opaque pens.
   - transparent pens darken where strokes of the same colour overlap: their "dn" is drawn
     stroke by stroke, multiplied (strokeEach). Opaque pens and "td" are drawn in one go.
   - lines up to 1.5 px wide are drawn as 1 px hairlines: the canvas draws those about
     seven times faster and at that size they look the same. Big files then skip the
     overlaps too, as they are too small to see.
   - while plotting, the colour in progress is left out of the composite: each newly
     finished path is drawn into its "dn" and erased from its "td" (< 1 ms) and both are
     put on screen directly, so the preview follows the pen live.
   Panning/zooming moves/scales the cached images right away and redraws them sharp once
   the movement stops. */
let docVersion = 0;
const viewOff = new Set();     // colours hidden in the preview only (while plotting)
const mkCanvas = () => document.createElement("canvas");
const LC = new Map();          // layer id -> { base, vs, dn, td, hasTd, mark }
const lc = { cv: mkCanvas(), ci: mkCanvas(), ciKey: "", others: [], key: "", vs: "", sharpen: false, cur: null,
  s: 1, ox: 0, oy: 0, px: 0, py: 0, timer: 0 };
const jobShown = () => job && job.layer_ids && (jobActive() || (["aborted", "done"].includes(job.state) && !startSel));
// progress mark of the shown plot: layer in progress (-1 = all done) and path
const jobMark = () => jobShown() ? { layer: job.state === "done" ? -1 : job.layer, path: job.path } : null;
function pathTo(path2d, p, place) {
  let [x, y] = toScreen(...place(p[0], p[1]));
  path2d.moveTo(x, y);
  for (let i = 2; i < p.length; i += 2) { [x, y] = toScreen(...place(p[i], p[i + 1])); path2d.lineTo(x, y); }
  return [x, y];
}
function strokeWidth() {
  const lw = Math.max(0.5, inkView.penW * view.s);       // true pen width
  return lw < 1.5 ? Math.min(lw, 1) : lw;                 // hairline: much faster
}
function prepCanvas(c, d) {
  if (c.width !== cv.width || c.height !== cv.height) { c.width = cv.width; c.height = cv.height; }
  const g = c.getContext("2d");
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.globalCompositeOperation = "source-over"; g.globalAlpha = 1;
  g.clearRect(0, 0, c.width, c.height);
  g.setTransform(d, 0, 0, d, 0, 0);
  g.lineCap = "round"; g.lineJoin = "round";
  return g;
}
// ink a flat-coloured image onto g (identity transform): colour filter + a little cover
function inkImage(g, img, alpha, op, dx = 0, dy = 0, w = img.width, h = img.height) {
  g.globalCompositeOperation = "multiply"; g.globalAlpha = alpha; g.drawImage(img, dx, dy, w, h);
  if (op > 0.02) { g.globalCompositeOperation = "source-over"; g.globalAlpha = alpha * op; g.drawImage(img, dx, dy, w, h); }
  g.globalCompositeOperation = "source-over"; g.globalAlpha = 1;
}
// which paths of a layer count as finished, and a key for that state
function doneState(l) {
  const fn = doneFn(l.id);
  if (fn === null) return { key: "all", fn: null };
  if (jobShown()) {
    const i = job.layer_ids.indexOf(l.id), mk = jobMark();
    if (mk.layer < 0 || i < mk.layer) return { key: "all", fn: null };
    if (i > mk.layer) return { key: "none", fn };
    return { key: `cur|${job.id}|${job.reverse}`, fn, cur: true };
  }
  return { key: `sel|${startSel.id}|${startSel.path}|${isReverse()}`, fn };
}
/* A stroke that crosses or retraces itself is one stroke() call, so it wouldn't get darker
   there. selfPieces cuts it where it runs into itself: [{ pts, a, b }], a/b = the piece starts/
   ends at a real pen end or sharp turn (round) instead of a cut (straight). w = pen width in
   the units of p. Returns null if the path doesn't touch itself (by far the most common). */
const pieceCache = new WeakMap();      // path -> { w, pieces }
function selfPieces(p, w) {
  const c = pieceCache.get(p);
  if (c && c.w === w) return c.pieces;
  const pieces = findPieces(p, w);
  pieceCache.set(p, { w, pieces });
  return pieces;
}
function findPieces(p, w) {
  const n = p.length;
  if (n < 6) return null;
  // without turning by at least 110° in total a line can't come back to itself
  const sharp = new Set();
  let turn = 0, total = 0, pa = null;
  for (let i = 2; i < n; i += 2) {
    const dx = p[i] - p[i - 2], dy = p[i + 1] - p[i - 1], len = Math.hypot(dx, dy);
    if (!len) continue;
    total += len;
    const a = Math.atan2(dy, dx);
    if (pa !== null) {
      let t = Math.abs(a - pa); if (t > Math.PI) t = 2 * Math.PI - t;
      turn += t;
      if (t > 1.95) sharp.add(i - 2);   // folds back on itself right at this point
    }
    pa = a;
  }
  if (turn < 1.92) return null;
  // walk along the line in steps of half a pen width; a grid finds earlier points nearby
  const step = w / 2, near2 = (0.9 * w) ** 2, gap = 1.6 * w;
  const closed = Math.hypot(p[0] - p[n - 2], p[1] - p[n - 1]) < w / 2;
  const cellKey = (x, y) => Math.floor(x / w) * 1048576 + Math.floor(y / w);
  const out = [];
  let grid = new Map(), cur = [p[0], p[1]], round = true, first = true;
  const cut = (x, y, isSharp) => {
    out.push({ pts: cur, a: round, b: isSharp });
    cur = [x, y]; round = isSharp; grid = new Map(); first = false;
  };
  const hits = (x, y, at) => {
    for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) {
      const cell = grid.get(cellKey(x + i * w, y + j * w));
      if (!cell) continue;
      for (let k = 0; k < cell.length; k += 3) {
        if (at - cell[k + 2] <= gap || (cell[k] - x) ** 2 + (cell[k + 1] - y) ** 2 >= near2) continue;
        if (closed && first && cell[k + 2] < gap && total - at < gap) continue;   // just closes the shape
        return true;
      }
    }
    return false;
  };
  let at = 0;
  for (let i = 2; i < n; i += 2) {
    const x0 = p[i - 2], y0 = p[i - 1], dx = p[i] - x0, dy = p[i + 1] - y0, len = Math.hypot(dx, dy);
    if (!len) continue;
    if (sharp.has(i - 2) && cur.length > 2) cut(x0, y0, true);
    const m = Math.max(1, Math.ceil(len / step));
    let lx = x0, ly = y0;
    for (let k = 1; k <= m; k++) {
      const x = x0 + dx * k / m, y = y0 + dy * k / m, pos = at + len * k / m;
      if (hits(x, y, pos)) {
        if (lx !== cur[cur.length - 2] || ly !== cur[cur.length - 1]) cur.push(lx, ly);
        if (cur.length > 2) cut(lx, ly, false);
      }
      const key = cellKey(x, y), cell = grid.get(key);
      if (cell) cell.push(x, y, pos); else grid.set(key, [x, y, pos]);
      lx = x; ly = y;
    }
    cur.push(p[i], p[i + 1]);
    at += len;
  }
  if (!out.length) return null;
  out.push({ pts: cur, a: round, b: true });
  return out;
}
// round pen end for a piece drawn with straight ends (x, y = end, fx, fy = its neighbour)
function halfDisc(g, x, y, fx, fy, r) {
  const a = Math.atan2(y - fy, x - fx);
  g.beginPath(); g.arc(x, y, r, a - Math.PI / 2, a + Math.PI / 2); g.fill();
}
// draw paths one by one, multiplied: overlaps get darker like with a real fineliner
function strokeEach(g, paths, place, lw, d) {
  const W = g.canvas.width / d + lw, H = g.canvas.height / d + lw;
  const w = inkView.penW / (S.place.scale || 1);          // pen width in the units of the paths
  g.globalCompositeOperation = "multiply"; g.lineWidth = lw; g.fillStyle = g.strokeStyle;
  const line = (p) => {                                   // null = outside the view
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    const q = new Array(p.length);
    for (let i = 0; i < p.length; i += 2) {
      const [x, y] = toScreen(...place(p[i], p[i + 1]));
      q[i] = x; q[i + 1] = y;
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
    }
    if (x1 < -lw || y1 < -lw || x0 > W || y0 > H) return null;
    g.beginPath(); g.moveTo(q[0], q[1]);
    for (let i = 2; i < q.length; i += 2) g.lineTo(q[i], q[i + 1]);
    return q;
  };
  for (const p of paths) {
    if (!line(p)) continue;
    const pieces = lw >= 1.5 ? selfPieces(p, w) : null;
    if (!pieces) { g.stroke(); continue; }
    for (const { pts, a, b } of pieces) {
      const q = line(pts), n = pts.length;
      if (!q) continue;
      g.lineCap = a && b ? "round" : "butt"; g.stroke();
      if (a && !b) halfDisc(g, q[0], q[1], q[2], q[3], lw / 2);
      if (b && !a) halfDisc(g, q[n - 2], q[n - 1], q[n - 4], q[n - 3], lw / 2);
    }
    g.lineCap = "round";
  }
  g.globalCompositeOperation = "source-over";
}
const transparentInk = (l) => inkOpacity(l.color) < 0.5;
function renderLayer(l, ds, d, base, vs) {
  let e = LC.get(l.id);
  if (!e) { e = { dn: mkCanvas(), td: mkCanvas() }; LC.set(l.id, e); }
  const place = makePlacer();
  const pDone = new Path2D(), pTodo = new Path2D();
  let nTodo = 0;
  const lw = strokeWidth();
  const each = transparentInk(l) && (lw >= 1.5 || l.paths.length <= 3000), done = [];
  l.paths.forEach((p, idx) => {
    if (ds.fn === null || ds.fn(idx)) { if (each) done.push(p); else pathTo(pDone, p, place); }
    else { pathTo(pTodo, p, place); nTodo++; }
  });
  const g = prepCanvas(e.dn, d);
  g.lineWidth = lw; g.strokeStyle = l.color;
  if (each) strokeEach(g, done, place, lw, d); else g.stroke(pDone);
  if (nTodo) {
    const t = prepCanvas(e.td, d);
    t.lineWidth = lw; t.strokeStyle = l.color; t.stroke(pTodo);
  } else if (e.td.width) { e.td.width = 0; }
  Object.assign(e, { base, vs, each, hasTd: nTodo > 0, mark: jobMark() });
  return e;
}
function travelPath(place) {
  const travel = new Path2D();
  let last = null;
  for (const o of order) {
    if (!o.on) continue;
    const l = doc.layers.find((x) => x.id === o.id);
    if (!l) continue;
    for (const p of l.paths) {
      const [x, y] = toScreen(...place(p[0], p[1]));
      if (last) { travel.moveTo(last[0], last[1]); travel.lineTo(x, y); }
      last = toScreen(...place(p[p.length - 2], p[p.length - 1]));
    }
  }
  return travel;
}
function ensureCache(d) {
  const vsNow = [view.s, view.ox, view.oy, S.place.x, S.place.y].join(",");
  const common = [cv.width, cv.height, S.place.scale, S.place.rotate, inkView.penW].join(",");
  const mk = jobMark();
  const curId = mk && mk.layer >= 0 ? job.layer_ids[mk.layer] : null;
  const want = [];
  let dirty = false;
  for (const o of order) {
    const l = doc.layers.find((x) => x.id === o.id);
    if (!l || !o.on || viewOff.has(l.id)) continue;
    const ds = doneState(l);
    const base = [common, l._pv, l.color, transparentInk(l), ds.key].join("|");
    const e = LC.get(l.id);
    if (!e || e.base !== base) dirty = true;
    want.push([l, ds, base]);
  }
  // layers can only be mixed when drawn for the same view: if anything has to be redrawn
  // (or the view settled after a move), redraw all of them for the current view
  const vs = (dirty || lc.sharpen || !lc.vs) ? vsNow : lc.vs;
  let drew = false;
  for (const [l, ds, base] of want) {
    const e = LC.get(l.id);
    if (!e || e.base !== base || e.vs !== vs) { renderLayer(l, ds, d, base, vs); drew = true; }
  }
  if (drew || !lc.vs) Object.assign(lc, { vs, s: view.s, ox: view.ox, oy: view.oy, px: S.place.x, py: S.place.y });
  lc.sharpen = false;
  const showTravel = $("#showTravel").checked;
  const key = [vs, want.map(([l, , base]) => l.id + "@" + base).join(","), inkView.ink, showTravel, TC.accent,
    curId, paperColor(), TC.grid, S.paper.w, S.paper.h].join("|");
  if (key === lc.key) return;
  // composite: the sheet (paper colour + grid) with all colours except the one in progress
  // inked onto it – first the faded preview of what is still to come, then what is done.
  // Outside the sheet it stays transparent (ink that sticks out shows on the table).
  lc.others = want.filter(([l]) => l.id !== curId).map(([l]) => l);
  lc.travel = showTravel;
  composeInk(prepCanvas(lc.cv, d), true);
  lc.key = key; lc.cur = want.some(([l]) => l.id === curId) ? curId : null;
}
// ink the cached colours onto c – with the sheet underneath, or on transparent (used while
// the design is dragged: then the ink moves but the sheet has to stay where it is)
function composeInk(c, withSheet) {
  if (withSheet) drawSheet(c, lc.s, lc.ox, lc.oy);
  c.save(); c.setTransform(1, 0, 0, 1, 0, 0);
  for (const l of lc.others) { const e = LC.get(l.id); if (e.hasTd) inkImage(c, e.td, 0.18, inkOpacity(l.color)); }
  for (const l of lc.others) inkImage(c, LC.get(l.id).dn, 1, inkOpacity(l.color));
  c.restore();
  if (lc.travel && withSheet) {             // (travel lines follow the current placement)
    c.strokeStyle = TC.accent; c.globalAlpha = .55; c.lineWidth = 0.7; c.setLineDash([3, 3]);
    c.stroke(travelPath(makePlacer())); c.setLineDash([]); c.globalAlpha = 1;
  }
}
// plotting: draw newly finished paths of the colour in progress (no full redraw)
function addDonePaths(d) {
  const mk = jobMark();
  const e = lc.cur && LC.get(lc.cur);
  if (!mk || !e || !e.mark || mk.layer !== e.mark.layer || mk.path === e.mark.path) return;
  const l = doc.layers.find((x) => x.id === lc.cur);
  if (!l) return;
  const rev = job.reverse, old = e.mark;
  if (rev ? mk.path > old.path : mk.path < old.path) { e.base = ""; return; }   // went backwards
  const [i0, i1] = rev ? [mk.path + 1, old.path + 1] : [old.path, mk.path];    // newly finished
  const place = makePlacer();
  const add = new Path2D(), fresh = l.paths.slice(Math.max(0, i0), Math.max(0, i1));
  for (const p of fresh) pathTo(add, p, place);
  const lw = strokeWidth();
  const g = e.dn.getContext("2d");
  g.setTransform(d, 0, 0, d, 0, 0); g.lineCap = "round"; g.lineJoin = "round";
  g.globalCompositeOperation = "source-over"; g.globalAlpha = 1;
  g.lineWidth = lw; g.strokeStyle = l.color;
  if (e.each) strokeEach(g, fresh, place, lw, d); else g.stroke(add);
  if (e.hasTd) {                                   // erase it from the faded preview
    const t = e.td.getContext("2d");
    t.setTransform(d, 0, 0, d, 0, 0); t.lineCap = "round"; t.lineJoin = "round";
    t.globalCompositeOperation = "destination-out"; t.globalAlpha = 1;
    t.lineWidth = lw + 1.5; t.stroke(add);
    t.globalCompositeOperation = "source-over";
  }
  e.mark = mk;
}
function blitLayers(d) {
  ensureCache(d);
  const f = view.s / lc.s;
  const tx = view.ox - lc.ox * f + (S.place.x - lc.px) * view.s;
  const ty = view.oy - lc.oy * f + (S.place.y - lc.py) * view.s;
  if (f === 1 && tx === 0 && ty === 0) addDonePaths(d);   // cache matches the view
  const W = lc.cv.width * f, H = lc.cv.height * f, X = tx * d, Y = ty * d;
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalCompositeOperation = "source-over";
  if (S.place.x !== lc.px || S.place.y !== lc.py) {
    // design is being dragged: move only the ink, the sheet drawn underneath stays put
    if (lc.ciKey !== lc.key) { composeInk(prepCanvas(lc.ci, d), false); lc.ciKey = lc.key; }
    ctx.drawImage(lc.ci, X, Y, W, H);
  } else ctx.drawImage(lc.cv, X, Y, W, H);
  const e = lc.cur && LC.get(lc.cur);
  if (e) {                                          // colour in progress, live
    const op = inkOpacity((doc.layers.find((x) => x.id === lc.cur) || {}).color);
    if (e.hasTd) inkImage(ctx, e.td, 0.18, op, X, Y, W, H);
    inkImage(ctx, e.dn, 1, op, X, Y, W, H);
  }
  ctx.restore();
  if (f !== 1 || tx !== 0 || ty !== 0) {           // moved/zoomed: redraw sharp once it settles
    clearTimeout(lc.timer);
    lc.timer = setTimeout(() => { lc.sharpen = true; scheduleDraw(); }, 140);
  }
}

function draw() {
  drawQueued = false;
  if (!S) return;
  const d = devicePixelRatio || 1;
  ctx.setTransform(d, 0, 0, d, 0, 0);
  const W = cv.width / d, H = cv.height / d;
  // opaque table colour (the layer cache is multiplied on top, so nothing may stay transparent)
  ctx.globalCompositeOperation = "source-over"; ctx.globalAlpha = 1;
  ctx.fillStyle = TC.table; ctx.fillRect(0, 0, W, H);

  // sheet with a soft shadow
  const [px, py] = toScreen(0, 0);
  const pw = S.paper.w * view.s, ph = S.paper.h * view.s;
  ctx.save();
  ctx.shadowColor = TC.dark ? "rgba(0,0,0,.65)" : "rgba(60,40,10,.22)"; ctx.shadowBlur = 28; ctx.shadowOffsetY = 4;
  ctx.fillStyle = paperColor(); ctx.fillRect(px, py, pw, ph);
  ctx.restore();
  ctx.strokeStyle = "rgba(60,40,10,.12)"; ctx.lineWidth = 1; ctx.strokeRect(Math.round(px) + .5, Math.round(py) + .5, Math.round(pw), Math.round(ph));
  // grid: 10 mm fine, 50 mm a little stronger (with a file loaded, the layer cache brings its own)
  drawSheet(ctx, view.s, view.ox, view.oy);

  if (doc) {
    blitLayers(d);
    const place = makePlacer();
    drawMarker(place);
    // frame of the design
    const [w, h] = placedSize();
    const [bx, by] = toScreen(S.place.x, S.place.y);
    ctx.strokeStyle = "rgba(60,45,25,.45)"; ctx.lineWidth = 1; ctx.setLineDash([5, 4]);
    ctx.strokeRect(Math.round(bx) + .5, Math.round(by) + .5, w * view.s, h * view.s); ctx.setLineDash([]);
    // reference point for X/Y
    const [qx, qy] = toScreen(S.place.x + anchor[0] * w, S.place.y + anchor[1] * h);
    ctx.fillStyle = TC.accent; ctx.strokeStyle = TC.paper; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.rect(qx - 4, qy - 4, 8, 8); ctx.fill(); ctx.stroke();
    const out = ([x0, y0, x1, y1]) => S.place.x < x0 - 0.01 || S.place.y < y0 - 0.01 || S.place.x + w > x1 + 0.01 || S.place.y + h > y1 + 0.01;
    const msg = S.machine.limits_on && out(area()) ? "Outside the allowed area – the plot won't start"
      : out([0, 0, S.paper.w, S.paper.h]) ? "Design extends beyond the sheet" : "";
    if (msg) { ctx.fillStyle = TC.bad; ctx.font = "500 12px 'Plex Sans', sans-serif"; ctx.fillText(msg, bx, by - 7); }
  }

  // work area
  if (S.machine.limits_on) {
    const [x0, y0, x1, y1] = area();
    const [ax, ay] = toScreen(x0, y0);
    ctx.strokeStyle = TC.bad; ctx.globalAlpha = .55; ctx.lineWidth = 1; ctx.setLineDash([2, 4]);
    ctx.strokeRect(ax, ay, (x1 - x0) * view.s, (y1 - y0) * view.s); ctx.setLineDash([]); ctx.globalAlpha = 1;
  }

  // origin: corner mark at the sheet corner
  ctx.strokeStyle = TC.accent; ctx.lineWidth = 2; ctx.lineCap = "square"; ctx.beginPath();
  ctx.moveTo(px, py + 16); ctx.lineTo(px, py); ctx.lineTo(px + 16, py); ctx.stroke(); ctx.lineCap = "round";

  // plot head: crosshair ring; pen down = filled
  if (connected()) {
    const [x, y] = machineToPaper(st.wpos[0], st.wpos[1]);
    const [sx, sy] = toScreen(x, y);
    const down = Math.abs(st.wpos[2] - S.machine.z_down) < Math.abs(st.wpos[2] - S.machine.z_up);
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,.25)"; ctx.shadowBlur = 4;
    ctx.beginPath(); ctx.arc(sx, sy, 9, 0, Math.PI * 2);
    ctx.fillStyle = down ? TC.accent : "rgba(255,255,255,.55)"; ctx.fill();
    ctx.restore();
    ctx.strokeStyle = down ? TC.paper : "#2a2622"; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(sx, sy, 9, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(sx - 14, sy); ctx.lineTo(sx - 4, sy); ctx.moveTo(sx + 4, sy); ctx.lineTo(sx + 14, sy);
    ctx.moveTo(sx, sy - 14); ctx.lineTo(sx, sy - 4); ctx.moveTo(sx, sy + 4); ctx.lineTo(sx, sy + 14);
    ctx.strokeStyle = down ? TC.accent : "#2a2622"; ctx.stroke();
    ctx.beginPath(); ctx.arc(sx, sy, 1.6, 0, Math.PI * 2); ctx.fillStyle = down ? TC.paper : "#2a2622"; ctx.fill();
  }
}

// mark the start point (or resume point)
function markerPoint() {
  if (jobActive()) return null;
  const sel = startSel;
  if (!sel) return null;
  const l = doc.layers.find((x) => x.id === sel.id);
  const p = l && l.paths[sel.path];
  if (!p) return null;
  return { l, p, rev: isReverse() };
}
function drawMarker(place) {
  const m = markerPoint();
  if (!m) return;
  const { l, p, rev } = m;
  // highlight the chosen path in bold
  ctx.beginPath();
  let [x, y] = toScreen(...place(p[0], p[1])); ctx.moveTo(x, y);
  for (let i = 2; i < p.length; i += 2) { [x, y] = toScreen(...place(p[i], p[i + 1])); ctx.lineTo(x, y); }
  ctx.strokeStyle = TC.accent; ctx.lineWidth = Math.max(2.5, 0.8 * view.s); ctx.globalAlpha = 1; ctx.stroke();
  // where the pen starts (forward: path start, reverse: path end)
  const k = rev ? p.length - 2 : 0;
  const [sx, sy] = toScreen(...place(p[k], p[k + 1]));
  ctx.beginPath(); ctx.arc(sx, sy, 9, 0, Math.PI * 2);
  ctx.strokeStyle = TC.accent; ctx.lineWidth = 2.5; ctx.stroke();
  ctx.beginPath(); ctx.arc(sx, sy, 3, 0, Math.PI * 2); ctx.fillStyle = TC.accent; ctx.fill();
  const label = `Start · ${l.name.split("  ")[0]} · path ${fmtNum(startSel.path + 1)}${rev ? " (reverse)" : ""}`;
  ctx.font = "600 12px 'Plex Sans', sans-serif";
  const tw = ctx.measureText(label).width;
  ctx.fillStyle = TC.accent; ctx.beginPath(); ctx.roundRect(sx + 12, sy - 26, tw + 14, 20, 4); ctx.fill();
  ctx.fillStyle = "#fff"; ctx.fillText(label, sx + 19, sy - 12);
}

// find the path under the mouse pointer (enabled layers only)
function pickPath(sx, sy) {
  const place = makePlacer();
  let best = null, bd = Infinity;
  for (const o of order) {
    if (!o.on || viewOff.has(o.id)) continue;
    const l = doc.layers.find((x) => x.id === o.id);
    l.paths.forEach((p, idx) => {
      for (let i = 0; i < p.length; i += 2) {
        const [x, y] = toScreen(...place(p[i], p[i + 1]));
        const d = (x - sx) ** 2 + (y - sy) ** 2;
        if (d < bd) { bd = d; best = { id: l.id, path: idx }; }
      }
    });
  }
  return bd <= 30 * 30 ? best : null;
}
function setStartSel(sel) {
  startSel = sel;
  renderStartInfo(); scheduleDraw();
}
function renderStartInfo() {
  if (startSel && !enabledIds().includes(startSel.id)) startSel = null;
  const ids = enabledIds();
  const sel = $("#startLayer");
  if (startSel && doc) {
    const l = doc.layers.find((x) => x.id === startSel.id);
    $("#startInfo").textContent = `layer ${ids.indexOf(startSel.id) + 1} “${l.name.split("  ")[0]}”, path ${fmtNum(startSel.path + 1)} of ${fmtNum(l.count)}` + (isReverse() ? " – reverse" : "");
    sel.value = String(ids.indexOf(startSel.id));
    $("#startPath").value = startSel.path + 1;
  } else {
    $("#startInfo").textContent = isReverse() ? "the end (last path of the first layer)" : "the beginning";
    $("#startPath").value = "";
  }
}
$("#btnPick").onclick = () => {
  pickMode = !pickMode;
  $("#btnPick").classList.toggle("on", pickMode);
  cv.classList.toggle("picking", pickMode);
  if (pickMode) logLocal("info", "Click the path in the preview where the plot should start.");
};
$("#btnStartReset").onclick = () => setStartSel(null);
$("#startLayer").onchange = () => {
  const id = enabledIds()[+$("#startLayer").value];
  if (!id) return;
  const l = doc.layers.find((x) => x.id === id);
  setStartSel({ id, path: isReverse() ? l.count - 1 : 0 });
};
$("#startPath").onchange = () => {
  const ids = enabledIds(), id = ids[+$("#startLayer").value] || ids[0];
  if (!id) return;
  const l = doc.layers.find((x) => x.id === id);
  const n = Math.round(+$("#startPath").value);
  if (!(n >= 1)) { setStartSel(null); return; }
  setStartSel({ id, path: Math.min(n, l.count) - 1 });
};

// mouse: move the design / pan the view / zoom
let drag = null;
function overDesign(sx, sy) {
  if (!doc || jobActive() || doc.gcode) return false;   // G-code can't be moved
  const [x, y] = toPaper(sx, sy), [w, h] = placedSize();
  return x >= S.place.x && x <= S.place.x + w && y >= S.place.y && y <= S.place.y + h;
}
cv.addEventListener("mousedown", (e) => {
  const r = cv.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
  if (pickMode && e.button === 0 && doc) {
    const hit = pickPath(sx, sy);
    if (hit) {
      setStartSel(hit);
      pickMode = false; $("#btnPick").classList.remove("on"); cv.classList.remove("picking");
    } else logLocal("warn", "No path nearby – click closer to a line.");
    return;
  }
  if (e.button === 0 && overDesign(sx, sy)) drag = { mode: "design", sx, sy, x0: S.place.x, y0: S.place.y };
  else drag = { mode: "pan", sx, sy, ox: view.ox, oy: view.oy };
  cv.classList.add("dragging");
});
window.addEventListener("mousemove", (e) => {
  const r = cv.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
  if (!drag) { cv.classList.toggle("over-design", overDesign(sx, sy)); return; }
  if (drag.mode === "pan") { view.ox = drag.ox + sx - drag.sx; view.oy = drag.oy + sy - drag.sy; }
  else {
    let nx = drag.x0 + (sx - drag.sx) / view.s, ny = drag.y0 + (sy - drag.sy) / view.s;
    if (!e.altKey) { nx = Math.round(nx * 2) / 2; ny = Math.round(ny * 2) / 2; }
    S.place.x = nx; S.place.y = ny; updatePlaceInputs();
  }
  scheduleDraw();
});
window.addEventListener("mouseup", () => {
  if (drag && drag.mode === "design") saveSettings({ place: S.place });
  drag = null; cv.classList.remove("dragging");
});
cv.addEventListener("wheel", (e) => {
  e.preventDefault();
  const r = cv.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
  const f = Math.exp(-e.deltaY * 0.0015);
  const [x, y] = toPaper(sx, sy);
  view.s = Math.min(200, Math.max(0.2, view.s * f));
  view.ox = sx - x * view.s; view.oy = sy - y * view.s;
  scheduleDraw();
}, { passive: false });
new ResizeObserver(resizeCanvas).observe($("#canvasWrap"));
$("#btnFit").onclick = fitView;
$("#showTravel").onchange = scheduleDraw;

// ----------------------------------------------------------- settings
// optimization mode "off": the detail settings don't apply, so they are hidden
function syncOptPreset() {
  const off = S.optimize.preset === "off", vp = S.optimize.preset === "vpype";
  $("#optDetails").hidden = off || vp;
  $("#vpypeBox").hidden = !vp || !!(doc && doc.gcode);
  $("#optOffHint").hidden = !off || !!(doc && doc.gcode);   // G-code has its own hint
}

// vpype (optional, separate program): is it installed, which pipelines (.vpy) exist
let VPYPE = { found: false, pipelines: [], folder: "" };
async function loadVpype() {
  const j = await api("/api/vpype");
  if (j && !j.error) VPYPE = j;
  const opt = $('[data-opt="preset"] option[value="vpype"]');
  opt.textContent = VPYPE.found ? "vpype pipeline" : "vpype – not installed";
  opt.disabled = !VPYPE.found && S.optimize.preset !== "vpype";
  const sel = $("#vpypeFile");
  sel.innerHTML = VPYPE.pipelines.map((n) => `<option value="${esc(n)}">${esc(n.replace(/\.vpy$/i, ""))}</option>`).join("");
  sel.value = VPYPE.pipelines.includes(S.optimize.vpype_file) ? S.optimize.vpype_file : (VPYPE.pipelines[0] || "");
  $("#vpypeHint").textContent = VPYPE.found
    ? "The lines go through this vpype pipeline instead of Nib's own optimization. Pipelines are " +
      "text files with vpype commands (.vpy) in the folder; edit them or add your own, then “Recalculate”."
    : "vpype isn't installed, so the standard optimization is used. Install it with “uv tool install --python 3.13 vpype” " +
      "(details in USAGE.md), then restart Nib.";
}
$("#btnVpypeFolder").onclick = () => api("/api/vpype/open", {});
$("#btnVpypeReload").onclick = async () => { await loadVpype(); logLocal("info", `${VPYPE.pipelines.length} vpype pipeline(s) found.`); };

function bindSettings() {
  $$("[data-set]").forEach((el) => {
    const p = el.dataset.set, v = getPath(S, p);
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
    el.onchange = () => {
      const val = el.type === "checkbox" ? el.checked : parseFloat(el.value);
      if (el.type !== "checkbox" && !isFinite(val)) return;
      setPath(S, p, val); saveSettings(nested(p, val));
      renderLayers(); scheduleDraw();
    };
  });
  $$("[data-opt]").forEach((el) => {
    const k = el.dataset.opt, v = S.optimize[k];
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
    showOptDefault(el, k);
    el.onchange = () => {
      S.optimize[k] = el.type === "checkbox" ? el.checked : (el.tagName === "SELECT" ? el.value : parseFloat(el.value));
      showOptDefault(el, k);
      syncOptPreset();
      $("#btnProcess").classList.add("primary");
    };
  });
  syncOptPreset();
  // paper
  const key = `${S.paper.w}x${S.paper.h}`;
  const sel = $("#paper");
  sel.value = [...sel.options].some((o) => o.value === key) ? key : "custom";
  $("#customPaper").hidden = sel.value !== "custom";
  $("#paperW").value = S.paper.w; $("#paperH").value = S.paper.h;
  $("#paperColor").value = /^#[0-9a-f]{6}$/i.test(S.paper.color || "") ? S.paper.color : "#ffffff";
  $("#baud").value = String(S.connection.baud);
}
$("#paper").onchange = () => {
  const v = $("#paper").value;
  $("#customPaper").hidden = v !== "custom";
  if (v !== "custom") {
    const [w, h] = v.split("x").map(Number);
    S.paper = { ...S.paper, name: $("#paper").selectedOptions[0].text, w, h };
    $("#paperW").value = w; $("#paperH").value = h;
    saveSettings({ paper: S.paper }); fitView();
  }
};
["#paperW", "#paperH"].forEach((id) => $(id).onchange = () => {
  S.paper = { ...S.paper, name: "Custom", w: +$("#paperW").value || 100, h: +$("#paperH").value || 100 };
  saveSettings({ paper: S.paper }); fitView();
});
$("#paperColor").oninput = () => {
  const v = $("#paperColor").value.toLowerCase();
  S.paper = { ...S.paper, color: v === "#ffffff" ? "" : v };     // white = the theme's paper white
  scheduleDraw();
};
$("#paperColor").onchange = () => { $("#paperColor").oninput(); saveSettings({ paper: S.paper }); };

// --------------------------------------------------------------- placement
// reference point (3×3 grid): X/Y refer to this corner/center of the design.
// internally S.place.x/y is always the top-left corner.
let anchor = [0, 0];
try { const a = JSON.parse(localStorage.getItem("anchor")); if (Array.isArray(a) && a.length === 2) anchor = a; } catch (e) { /* ignore */ }
function anchorPoint() {
  const [w, h] = doc ? placedSize() : [0, 0];
  return [S.place.x + anchor[0] * w, S.place.y + anchor[1] * h];
}
// apply size/rotation changes so that the reference point stays put
function keepAnchor(fn) {
  const [ax, ay] = anchorPoint();
  fn();
  const [w, h] = doc ? placedSize() : [0, 0];
  S.place.x = ax - anchor[0] * w; S.place.y = ay - anchor[1] * h;
}
function renderAnchor() {
  $$("#anchor button").forEach((b) => b.classList.toggle("on", b.dataset.a === anchor.join(",")));
}
$$("#anchor button").forEach((b) => b.onclick = () => {
  anchor = b.dataset.a.split(",").map(Number);
  try { localStorage.setItem("anchor", JSON.stringify(anchor)); } catch (e) { /* ignore */ }
  renderAnchor(); updatePlaceInputs(); scheduleDraw();
});
renderAnchor();

function updatePlaceInputs() {
  const p = S.place;
  const [ax, ay] = anchorPoint();
  $("#plX").value = +ax.toFixed(1); $("#plY").value = +ay.toFixed(1);
  $("#plS").value = +(p.scale * 100).toFixed(2); $("#plR").value = String(p.rotate | 0);
  if (doc) { const [w, h] = placedSize(); $("#plW").value = +w.toFixed(1); $("#plH").value = +h.toFixed(1); }
  else { $("#plW").value = ""; $("#plH").value = ""; }
  renderDocInfo();
}

// file info above the preview; the line length follows the scale, like the per-layer lengths
function renderDocInfo() {
  if (!doc) return;
  const nl = doc.layers.length;
  const info = `${fmtNum(doc.bbox[2] - doc.bbox[0], 1)} × ${fmtNum(doc.bbox[3] - doc.bbox[1], 1)} mm · ${nl} layer${nl === 1 ? "" : "s"} · ` +
    `${fmtNum(doc.layers.reduce((a, l) => a + l.count, 0))} paths · ` +
    `${fmtNum(doc.layers.reduce((a, l) => a + l.draw_len, 0) * S.place.scale / 1000, 1)} m of line`;
  $("#docInfo").innerHTML = `<b>${esc(doc.name)}</b> · ${info}`;
  $("#docInfo").title = `${doc.name}\n${info}`;
}
function placeChanged() { updatePlaceInputs(); saveSettings({ place: S.place }); renderLayers(); scheduleDraw(); fillScaleChanged(); }
$("#plX").onchange = () => { const [w] = doc ? placedSize() : [0]; S.place.x = (+$("#plX").value || 0) - anchor[0] * w; placeChanged(); };
$("#plY").onchange = () => { const [, h] = doc ? placedSize() : [0, 0]; S.place.y = (+$("#plY").value || 0) - anchor[1] * h; placeChanged(); };
$("#plS").onchange = () => { const v = +$("#plS").value; if (v > 0) keepAnchor(() => { S.place.scale = v / 100; }); placeChanged(); };
$("#plR").onchange = () => { keepAnchor(() => { S.place.rotate = +$("#plR").value; }); placeChanged(); };
$("#plW").onchange = () => {
  if (!doc) return; const [w] = placedSize(); const v = +$("#plW").value;
  if (v > 0 && w > 0) keepAnchor(() => { S.place.scale *= v / w; }); placeChanged();
};
$("#plH").onchange = () => {
  if (!doc) return; const [, h] = placedSize(); const v = +$("#plH").value;
  if (v > 0 && h > 0) keepAnchor(() => { S.place.scale *= v / h; }); placeChanged();
};
$("#btnCenter").onclick = () => {
  if (!doc) return; const [w, h] = placedSize();
  S.place.x = (S.paper.w - w) / 2; S.place.y = (S.paper.h - h) / 2; placeChanged();
};
$("#btnFitPaper").onclick = () => {
  if (!doc) return; const m = 10; const [w, h] = placedSize();
  const f = Math.min((S.paper.w - 2 * m) / w, (S.paper.h - 2 * m) / h);
  S.place.scale *= f; const [w2, h2] = placedSize();
  S.place.x = (S.paper.w - w2) / 2; S.place.y = (S.paper.h - h2) / 2; placeChanged();
};
$("#btnOrig").onclick = () => {
  if (!doc) return; S.place = { x: doc.bbox[0], y: doc.bbox[1], scale: 1, rotate: 0 }; placeChanged();
};
$("#btnFrame").onclick = () => api("/api/frame", { place: S.place });

// --------------------------------------------------------------- file
$("#btnOpen").onclick = () => $("#file").click();
$("#file").onchange = () => { if ($("#file").files[0]) uploadFile($("#file").files[0]); $("#file").value = ""; };
const wrap = $("#canvasWrap");
window.addEventListener("dragover", (e) => { e.preventDefault(); $("#drop").classList.remove("hidden"); $("#drop").classList.add("active"); });
window.addEventListener("dragleave", (e) => { if (e.relatedTarget === null) { $("#drop").classList.remove("active"); if (doc) $("#drop").classList.add("hidden"); } });
window.addEventListener("drop", (e) => {
  e.preventDefault(); $("#drop").classList.remove("active");
  if (doc) $("#drop").classList.add("hidden");
  const f = e.dataTransfer.files[0];
  if (f) uploadFile(f);
});

async function uploadFile(f) {
  if (jobActive()) { logLocal("err", "You can't load a new file while plotting."); return; }
  if (!/\.(svg|gcode|gco|gc|nc|ngc|tap|cnc)$/i.test(f.name)) { logLocal("err", "Please choose an SVG or G-code file."); return; }
  $("#busy").hidden = false; $("#busy").textContent = `Processing “${f.name}”…`;
  docLoading++;
  try {
    const r = await fetch("/api/upload", { method: "POST", headers: { ...AUTH, "X-Filename": encodeURIComponent(f.name) }, body: f });
    if (r.status === 403) { onForbidden(); return; }
    const j = await r.json();
    if (j.error) { logLocal("err", j.error); return; }
    tookRev(j);
    const newFile = !doc || doc.hash !== j.doc.hash;
    setDoc(j, newFile);
    logLocal("info", `${f.name} loaded (${fmtNum(j.took, 1)} s)`);
  } catch (e) {
    logLocal("err", "Couldn't load the file: " + e);
  } finally { docLoading--; $("#busy").hidden = true; }
}

// show the optimization defaults next to the fields
let DEF = null;
function showOptDefault(el, k) {
  if (!DEF) return;
  const d = DEF.optimize[k];
  const lbl = el.closest("label");
  if (!lbl) return;
  let tag = lbl.querySelector(".def");
  if (!tag) { tag = document.createElement("small"); tag.className = "def"; lbl.appendChild(tag); }
  const opt = el.tagName === "SELECT" ? el.querySelector(`option[value="${d}"]`) : null;
  const txt = el.type === "checkbox" ? (d ? "on" : "off") + ")"
    : el.tagName === "SELECT" ? (opt ? opt.textContent : d)
    : String(d).replace(".", ",") + " mm";
  tag.textContent = el.type === "checkbox" ? `(default ${txt}` : `Default: ${txt}`;
  const cur = el.type === "checkbox" ? el.checked : el.tagName === "SELECT" ? el.value : parseFloat(el.value);
  tag.classList.toggle("changed", cur !== d);
}
$("#btnOptDefaults").onclick = () => {
  if (!DEF) return;
  S.optimize = { ...S.optimize, ...DEF.optimize };
  bindSettings();
  $("#btnProcess").classList.add("primary");
  logLocal("info", "Optimization reset to defaults – click “Recalculate” to apply.");
};

$("#btnProcess").onclick = async () => {
  if (!doc) return;
  $("#busy").hidden = false; $("#busy").textContent = "Recalculating…";
  const j = await api("/api/process", procOpts());
  $("#busy").hidden = true;
  $("#btnProcess").classList.remove("primary");
  if (j.doc) setDoc(j, false);
};

function setDoc(j, resetPlacement) {
  const prevOrder = order;
  doc = j.doc;
  resumeInfo = j.resume;
  if (!doc) return;
  derivePaths();
  // keep order/selection when the layers are the same
  const ids = doc.layers.map((l) => l.id);
  if (!resetPlacement && prevOrder.length && prevOrder.every((o) => ids.includes(o.id)) && prevOrder.length === ids.length) order = prevOrder;
  else order = ids.map((id) => ({ id, on: true }));
  if (resetPlacement) lastMemory = "";
  const mem = resetPlacement && !doc.test ? j.memory : null;
  if (doc.gcode) {
    // G-code: the coordinates in the file are the position – never moved or scaled
    S.place = { x: doc.bbox[0], y: doc.bbox[1], scale: 1, rotate: 0 };
  } else if (mem && mem.place) {
    S.place = mem.place;
  } else if (resumeInfo) {
    S.place = resumeInfo.place;
  } else if (resetPlacement) {
    // take the position from the file (Illustrator artboard = sheet)
    S.place = { x: doc.bbox[0], y: doc.bbox[1], scale: 1, rotate: 0 };
  }
  if (resetPlacement) {
    doneMarks = mem ? mem.done || {} : {};
    if (mem) applyMemory(mem); else $("#memoryBox").hidden = true;
  } else if (j.memory && j.memory.quiet && !doc.test) {
    // back from the hatch test strip: the file's layer order and ticks
    lastMemory = ""; doneMarks = j.memory.done || {}; applyMemory(j.memory, true);
  }
  saveSettings({ place: S.place });
  $("#drop").classList.add("hidden");
  const wn = doc.warnings.length;
  $("#warnings").textContent = wn ? `⚠ ${wn} note${wn > 1 ? "s" : ""}` : "";
  $("#warnings").title = doc.warnings.join("\n");
  $("#warnings").onclick = () => doc.warnings.forEach((w) => logLocal("warn", w));
  syncGcodeLock();
  updatePlaceInputs(); renderLayers(); renderResume(); scheduleDraw();
  fillScaleChanged(); hatchTestRefresh();
}

// a G-code file can't be placed, optimized or plotted in reverse: lock those controls
function syncGcodeLock() {
  const g = !!(doc && doc.gcode);
  $$("#secPlace input, #secPlace select, #secPlace button:not(#btnFrame), #secOpt .body input, #secOpt .body select, #secOpt .body button")
    .forEach((el) => { el.disabled = g; });
  $("#chkReverse").disabled = g;
  $("#placeHint").hidden = g; $("#gcodePlaceHint").hidden = !g;
  $("#gcodeOptHint").hidden = !g;
  syncOptPreset();
}
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// --------------------------------------------------------------- layers
function renderLayers() {
  const box = $("#layers");
  if (!doc) { box.textContent = "–"; $("#totalTime").textContent = ""; return; }
  box.classList.remove("muted");
  let total = 0, left = null;
  box.innerHTML = "";
  order.forEach((o, i) => {
    const l = doc.layers.find((x) => x.id === o.id);
    const secs = layerSeconds(l);
    if (o.on) total += secs;
    const row = document.createElement("div");
    row.className = "layer";
    if (job && job.layer_ids && jobActive()) {
      const ji = job.layer_ids.indexOf(o.id);
      if (ji === job.layer) row.classList.add("current");
      if (ji >= 0 && ji < job.layer) row.classList.add("done");
      if (jobT && ji >= 0) {
        left = jobT.totalLeft;
      }
    }
    // while plotting, the boxes of the colours being plotted only show/hide them in the preview
    const inJob = jobActive() && job.layer_ids && job.layer_ids.includes(o.id);
    // plot time of the layer: estimate; while plotting, what's left of it
    let tm = `≈ ${fmtTime(secs)}`, tmTip = "estimated plot time";
    if (inJob && jobT && jobT.perLeft) {
      const ji = job.layer_ids.indexOf(o.id);
      if (ji < job.layer) { tm = "done"; tmTip = "plotted"; }
      else if (ji === job.layer && job.state !== "pen_change") { tm = `${fmtTime(jobT.perLeft[ji])} left`; tmTip = "time left for this layer"; }
      else { tm = `≈ ${fmtTime(jobT.perLeft[ji])}`; }
    }
    const metres = fmtNum(l.draw_len * S.place.scale / 1000, 1);
    const shown = o.on && !(inJob && viewOff.has(o.id));
    row.innerHTML = `<input type="checkbox" ${shown ? "checked" : ""} ${jobActive() && !inJob ? "disabled" : ""}
      title="${inJob ? "Show/hide in the preview (doesn't change the plot)" : "Plot this colour"}">
      <span class="sw" style="background:${l.color}"></span>
      <span class="nm" title="${esc(l.name)}${doneMarks[l.key] ? ` – plotted on ${esc(doneMarks[l.key])}` : ""}">${doneMarks[l.key] ? '<span class="ok">✓</span>' : ""}${esc(l.name)}</span>
      <span class="meta" title="${tm} – ${tmTip}
${metres} m of line
${fmtNum(l.count)} paths (pen lifts)"><b>${tm}</b><br>${metres} m · ${fmtNum(l.count)}</span>
      <span class="mv"><button title="Move up"><svg class="ic"><use href="#i-up"/></svg></button><button title="Move down"><svg class="ic"><use href="#i-down"/></svg></button></span>`;
    row.querySelector("input").onchange = (e) => {
      if (inJob) { if (e.target.checked) viewOff.delete(o.id); else viewOff.add(o.id); }
      else o.on = e.target.checked;
      renderLayers(); scheduleDraw();
    };
    const [up, dn] = row.querySelectorAll(".mv button");
    up.disabled = i === 0 || jobActive(); dn.disabled = i === order.length - 1 || jobActive();
    up.onclick = () => { [order[i - 1], order[i]] = [order[i], order[i - 1]]; renderLayers(); scheduleDraw(); };
    dn.onclick = () => { [order[i + 1], order[i]] = [order[i], order[i + 1]]; renderLayers(); scheduleDraw(); };
    box.appendChild(row);
    // show/hide Illustrator layers within the pen color
    if (l.fills) box.appendChild(fillRow(l));
    (l.subs || []).forEach((sb) => {
      const sr = document.createElement("label");
      sr.className = "sublayer" + (o.on ? "" : " off");
      sr.innerHTML = `<input type="checkbox" ${sb.hidden ? "" : "checked"} ${jobActive() ? "disabled" : ""}>
        <span class="nm" title="${esc(sb.name)}">${esc(sb.name)}</span><span class="meta">${fmtNum(sb.count)}</span>`;
      sr.querySelector("input").onchange = (e) => toggleSub(l.id, sb.name, !e.target.checked);
      box.appendChild(sr);
    });
  });
  $("#totalTime").textContent = left !== null ? `≈ ${fmtTime(left)} left` : `≈ ${fmtTime(total)}`;
  // start selection
  const sel = $("#startLayer"), prev = sel.value;
  sel.innerHTML = order.filter((o) => o.on).map((o, i) => `<option value="${i}">${i + 1}. ${esc(doc.layers.find((x) => x.id === o.id).name)}</option>`).join("");
  if (prev && +prev < sel.options.length) sel.value = prev;
  renderStartInfo();
  remember();
}

// --------------------------------------------------------------- file memory
/* The server keeps the settings of every file it has seen (file_memory.json). Loading a
   file again restores them; layers that were already plotted to the end are unticked and
   marked with ✓, so a half-finished drawing simply continues with the next colour. */
let lastMemory = "", memTimer = null;
function remember() {
  if (!doc || doc.test || jobActive()) return;
  const body = { place: S.place, reverse: isReverse(),
    order: order.map((o) => ({ key: (doc.layers.find((l) => l.id === o.id) || {}).key, on: o.on })) };
  const s = JSON.stringify(body);
  if (s === lastMemory) return;
  clearTimeout(memTimer);
  memTimer = setTimeout(() => { lastMemory = s; api("/api/memory", body); }, 500);
}
function applyMemory(m, quiet) {
  const byKey = new Map(doc.layers.map((l) => [l.key, l.id]));
  if (Array.isArray(m.order)) {
    const seen = new Set(), saved = [];
    for (const o of m.order) {
      const id = byKey.get(o.key);
      if (id && !seen.has(id)) { seen.add(id); saved.push({ id, on: !!o.on }); }
    }
    order = saved.concat(order.filter((o) => !seen.has(o.id)));
  }
  if (quiet) return;
  if (typeof m.reverse === "boolean" && S.job.reverse !== m.reverse) {
    S.job.reverse = m.reverse; $("#chkReverse").checked = m.reverse; saveSettings({ job: { reverse: m.reverse } });
  }
  const name = (l) => esc(String(l.name).split("  ")[0]);
  const done = doc.layers.filter((l) => doneMarks[l.key]);
  const left = doc.layers.filter((l) => !doneMarks[l.key] && l.count);
  // half finished: carry on with what's left (plotted layers off, the rest on)
  if (done.length && left.length) for (const o of order) o.on = !done.some((l) => l.id === o.id);
  let html = `<b>Settings restored</b> from your last session with this file (${esc(m.saved)}).`;
  if (m.match === "name") html += "<br><small>The file has changed since then – check the placement and layers.</small>";
  if (done.length && left.length) html += `<br>Already plotted: ${done.map(name).join(", ")} – unticked, so the plot continues with ${left.map(name).join(", ")}.`;
  else if (done.length) html += `<br>All layers were plotted (${esc(done[0] ? doneMarks[done[0].key] : "")}).`;
  if (done.length) html += `<button>Plot everything again</button>`;
  const box = $("#memoryBox");
  box.innerHTML = html + `<button class="x" title="Close">×</button>`;
  box.hidden = false;
  box.querySelector(".x").onclick = () => { box.hidden = true; };
  const again = box.querySelector("button:not(.x)");
  if (again) again.onclick = async () => {
    await api("/api/memory", { clear_done: true });
    doneMarks = {};
    order.forEach((o) => { o.on = true; });
    box.hidden = true;
    renderLayers(); scheduleDraw();
    logLocal("info", "Plot marks cleared – all layers are ticked again.");
  };
  logLocal("info", `Settings of “${doc.name}” restored (${m.saved}).`);
}

// --------------------------------------------------------------- hatch fill
/* Filled shapes can be hatched per layer. The settings live in S.optimize.fill under the
   layer's group key (its colour or layer name); the server turns them into ordinary paths,
   so preview, time estimate and plot include the hatching. Spacing is set on paper, so the
   server also gets the placement scale (fill_scale). */
const fillOpen = new Set();          // group keys whose fill settings are expanded
const FILL_DEF = { mode: "off", spacing: 0.4, angle: 45, outline: true, join: true };
const TEST_SPACINGS = [0.2, 0.3, 0.4, 0.5, 0.6, 0.8];
const procOpts = () => ({ ...S.optimize, fill_scale: S.place.scale });
const fillOf = (l) => ({ ...FILL_DEF, ...(l.fill || {}), ...((S.optimize.fill || {})[l.key] || {}) });
const anyFill = () => doc && doc.layers.some((l) => l.fills && fillOf(l).mode !== "off");

let fillTimer = null, fillSeq = 0;
function refill(delay = 250) {
  clearTimeout(fillTimer);
  fillTimer = setTimeout(async () => {
    if (!doc) return;
    const seq = ++fillSeq;
    $("#busy").hidden = false; $("#busy").textContent = "Hatching…";
    const j = await api("/api/process", procOpts());
    if (seq !== fillSeq) return;               // a newer change is on its way
    $("#busy").hidden = true;
    if (j.doc) setDoc(j, false);
  }, delay);
}
function fillScaleChanged() {
  if (doc && anyFill() && Math.abs((doc.opts.fill_scale || 1) - S.place.scale) > 1e-6) refill(600);
}
function setFill(l, patch) {
  S.optimize.fill = S.optimize.fill || {};
  S.optimize.fill[l.key] = { ...fillOf(l), ...patch };
  refill();
}

function fillRow(l) {
  const f = fillOf(l), open = fillOpen.has(l.key), locked = jobActive();
  const sum = f.mode === "off" ? "off" : `${f.mode} ${f.spacing.toFixed(2)} mm · ${Math.round(f.angle)}°`;
  const box = document.createElement("div");
  box.className = "fill" + (open ? " open" : "");
  box.innerHTML = `<button class="filltog" title="Hatch the filled shapes of this layer">
      <svg class="ic"><use href="#i-hatch"/></svg><span class="fs">Fill: <b>${sum}</b></span>
      <span class="meta">${fmtNum(l.fills)} filled shape${l.fills > 1 ? "s" : ""}</span>
      <svg class="ic chev"><use href="#i-chev"/></svg></button>
    ${open ? `<div class="fillbox">
      <div class="seg fmode">${["off", "hatch", "cross"].map((m) => `<button data-m="${m}" class="${f.mode === m ? "on" : ""}">${m[0].toUpperCase() + m.slice(1)}</button>`).join("")}</div>
      <label class="frow"><span>Spacing</span><input type="range" class="fsp" min="0.1" max="2" step="0.05" value="${f.spacing}">
        <input type="number" class="fspn" min="0.05" max="20" step="0.05" value="${f.spacing.toFixed(2)}"><i>mm</i></label>
      <label class="frow"><span>Angle</span><input type="range" class="fan" min="0" max="175" step="5" value="${f.angle}">
        <input type="number" class="fann" min="0" max="179" step="5" value="${Math.round(f.angle)}"><i>°</i></label>
      <label class="chk"><input type="checkbox" class="fol" ${f.outline ? "checked" : ""}> Trace the outline too</label>
      <label class="chk" title="On: neighbouring lines are joined into zigzags (far fewer pen lifts, faster). Off: every line is drawn on its own with the pen lifted in between – cleaner line ends, slower."><input type="checkbox" class="fjo" ${f.join ? "checked" : ""}> Connect lines</label>
      <div class="ftest"><span>Test strip</span>
        <button class="quiet fplot" title="Loads the test strip as the drawing, with this layer's angle and settings (Hatch test section on the left). Close it there to get your file back."><svg class="ic"><use href="#i-hatch"/></svg>Load test</button></div>
      <div class="seg fpick">${TEST_SPACINGS.map((v) => `<button data-v="${v}" class="${Math.abs(v - f.spacing) < 1e-6 ? "on" : ""}" title="Use the spacing of this test square">${v.toFixed(1)}</button>`).join("")}</div>
      <p class="hint">Load the test strip, plot it on spare paper, then pick the square that looks right. Spacing is measured on paper, whatever the scale.</p>
    </div>` : ""}`;
  box.querySelector(".filltog").onclick = () => { if (open) fillOpen.delete(l.key); else fillOpen.add(l.key); renderLayers(); };
  if (!open) return box;
  box.querySelectorAll(".fillbox input, .fillbox button").forEach((el) => { el.disabled = locked; });
  const on = (m) => (m === "off" ? "hatch" : m);         // changing a value switches hatching on
  box.querySelectorAll(".fmode button").forEach((b) => (b.onclick = () => setFill(l, { mode: b.dataset.m })));
  const sp = box.querySelector(".fsp"), spn = box.querySelector(".fspn"), an = box.querySelector(".fan"), ann = box.querySelector(".fann");
  const num = (v, lo, hi) => { v = parseFloat(v); return isNaN(v) ? null : Math.min(hi, Math.max(lo, v)); };
  sp.oninput = () => { spn.value = (+sp.value).toFixed(2); };
  sp.onchange = () => setFill(l, { spacing: +sp.value, mode: on(f.mode) });
  spn.onchange = () => { const v = num(spn.value, 0.05, 20); if (v !== null) setFill(l, { spacing: v, mode: on(f.mode) }); };
  an.oninput = () => { ann.value = an.value; };
  an.onchange = () => setFill(l, { angle: +an.value });
  ann.onchange = () => { const v = num(ann.value, 0, 179); if (v !== null) setFill(l, { angle: v }); };
  box.querySelector(".fol").onchange = (e) => setFill(l, { outline: e.target.checked });
  box.querySelector(".fjo").onchange = (e) => setFill(l, { join: e.target.checked });
  box.querySelectorAll(".fpick button").forEach((b) => (b.onclick = () => setFill(l, { spacing: +b.dataset.v, mode: on(f.mode) })));
  box.querySelector(".fplot").onclick = () => hatchTestUse({ angle: f.angle, mode: f.mode, join: f.join });
  return box;
}

// "Hatch test" section on the left. "Load test strip" loads the strip as the drawing, exactly
// like opening an SVG (move it with the mouse, place it, plot it with Plot). The file that was
// loaded before is set aside on the server and comes back with "Close test strip".
let hatchTestUse = () => {};
let hatchTestRefresh = () => {};
(function hatchTestPanel() {
  let ht = { mode: "hatch", angle: 45, join: true };
  try { ht = { ...ht, ...(JSON.parse(localStorage.getItem("hatchTest")) || {}) }; } catch (e) { /* ignore */ }
  const save = () => { try { localStorage.setItem("hatchTest", JSON.stringify(ht)); } catch (e) { /* ignore */ } };
  const icon = '<svg class="ic"><use href="#i-hatch"/></svg>';
  const loaded = () => !!(doc && doc.test);
  let before = null;                  // placement of the file that was loaded before
  const show = () => {
    $$("#htMode button").forEach((b) => b.classList.toggle("on", b.dataset.m === ht.mode));
    $("#htAngle").value = ht.angle; $("#htJoin").checked = ht.join;
    $("#btnHatchLoad").innerHTML = `${icon}${loaded() ? "Close test strip" : "Load test strip"}`;
    $("#btnHatchLoad").classList.toggle("accent", loaded());
    $("#htWhere").textContent = loaded()
      ? "The test strip is loaded like a drawing: move it with the mouse or under Placement, then click Plot. Changes here update it."
      : "";
  };
  hatchTestRefresh = show;
  let seq = 0;
  const load = async () => {
    if (jobActive()) { logLocal("err", "Not possible while plotting."); return; }
    const first = !loaded(), my = ++seq;
    if (first) before = doc ? { ...S.place } : null;
    const j = await api("/api/hatch_test/load", { ...ht });
    if (my !== seq || !j.doc) return;
    if (first) {
      setDoc(j, true);
      // put it at the pen (like a file you then move where you want it)
      const [x, y] = connected() ? machineToPaper(st.wpos[0], st.wpos[1]) : [10, 10];
      S.place = { x, y, scale: 1, rotate: 0 };
      placeChanged();
    } else setDoc(j, false);
    show();
  };
  const close = async () => {
    if (jobActive()) { logLocal("err", "Not possible while plotting."); return; }
    ++seq;
    const j = await api("/api/hatch_test/close", {});
    if (j.doc) {
      setDoc(j, false);
      if (before) { S.place = before; placeChanged(); }
    } else if (!j.error) {
      doc = null; order = []; resumeInfo = null;
      $("#docInfo").textContent = "No file loaded"; $("#docInfo").title = "";
      $("#drop").classList.remove("hidden");
      updatePlaceInputs(); renderLayers(); renderResume(); scheduleDraw();
    }
    before = null; show();
  };
  let tm = null;
  const changed = (delay = 0) => { save(); show(); clearTimeout(tm); if (loaded()) tm = setTimeout(load, delay); };
  $$("#htMode button").forEach((b) => (b.onclick = () => { ht.mode = b.dataset.m; changed(); }));
  $("#htAngle").onchange = () => {
    const v = parseFloat($("#htAngle").value);
    if (!isNaN(v)) ht.angle = Math.min(179, Math.max(0, v));
    changed();
  };
  $("#htAngle").oninput = () => {                 // live while typing or using the arrows
    const v = parseFloat($("#htAngle").value);
    if (!isNaN(v) && v >= 0 && v <= 179) { ht.angle = v; changed(250); }
  };
  $("#htJoin").onchange = () => { ht.join = $("#htJoin").checked; changed(); };
  $("#btnHatchLoad").onclick = () => (loaded() ? close() : load());
  hatchTestUse = (opts) => {               // from a layer's Fill settings: same angle and options
    ht = { ...ht, ...opts, mode: opts.mode === "cross" ? "cross" : "hatch" };
    const sec = $("#secHatch");
    if (sec.classList.contains("closed")) sec.querySelector("h2").click();
    sec.scrollIntoView({ block: "nearest" });
    save(); show(); load();
  };
  show();
})();


/* Visible paths of every layer = all paths (in plot order) minus hidden sublayers.
   The server sends each layer's paths once with their sublayer, so showing/hiding a
   sublayer is instant here; the server only gets told in the background. */
function derivePaths() {
  doc._v = ++docVersion;                 // invalidates the layer cache
  const hidden = new Set(doc.hidden || []);
  for (const l of doc.layers) {
    if (!l.all) continue;
    const show = (l.subnames || []).map((n) => !hidden.has(`${l.id}/${n}`));
    const hk = show.map((v) => (v ? 1 : 0)).join("");
    if (l._hk !== hk || !l.paths) {      // only layers whose sublayer selection changed
      l._hk = hk;
      l.paths = show.every(Boolean) ? l.all : l.all.filter((_, i) => show[l.tags[i]]);
      l._pv = ++docVersion;
    }
    l.count = l.paths.length;
    (l.subs || []).forEach((sb) => { sb.hidden = hidden.has(`${l.id}/${sb.name}`); });
  }
}

let hideSeq = 0, hideSync = Promise.resolve();
function toggleSub(layerId, name, hide) {
  const key = `${layerId}/${name}`;
  const hidden = new Set(doc.hidden || []);
  if (hide) hidden.add(key); else hidden.delete(key);
  doc.hidden = [...hidden];
  startSel = null;
  derivePaths(); renderLayers(); renderStartInfo(); scheduleDraw();
  // tell the server (it lays out the job); only the newest answer counts
  const seq = ++hideSeq;
  hideSync = api("/api/process", { ...procOpts(), hidden: doc.hidden, light: true }).then((j) => {
    if (seq !== hideSeq || !j.doc) return;
    const byId = Object.fromEntries(doc.layers.map((l) => [l.id, l]));
    if (j.doc.layers.some((l) => !byId[l.id])) { api("/api/process", procOpts()).then((f) => f.doc && setDoc(f, false)); return; }
    for (const l of j.doc.layers) { const { subs, ...stats } = l; Object.assign(byId[l.id], stats); }
    doc.hidden = j.doc.hidden; doc.opts = j.doc.opts; resumeInfo = j.resume;
    derivePaths(); renderLayers(); renderResume();
  });
}

// --------------------------------------------------------------- Plot
async function startPlot(layerIds, startLayer, startPath, reverse) {
  if (!connected()) { logLocal("err", "Connect the plotter first."); return; }
  if (!doc) { logLocal("err", "Load a file first."); return; }
  await hideSync;          // the server must know the current sublayer selection
  layerIds = layerIds.filter((id) => (doc.layers.find((l) => l.id === id) || {}).count);
  if (!layerIds.length) { logLocal("err", "No layer selected."); return; }
  if (!(st && st.zero_set) && !confirm("Is the origin set?\n\nThe pen should sit at the top-left corner of the sheet, and “Set origin” should have been pressed there.\n\nStart anyway?")) return;
  const estimate = estimateFrom(layerIds, startLayer, startPath, !!reverse);
  const r = await api("/api/job/start", { layers: layerIds, start_layer: startLayer, start_path: startPath, place: S.place, reverse: !!reverse, estimate, rev: docRev });
  if (r.ok) { resumeInfo = null; startSel = null; renderResume(); renderStartInfo(); }
}
$("#btnStart").onclick = () => {
  const ids = enabledIds();
  // the origin is set automatically after connecting: check that it is the one of the interrupted plot
  const from = startSel && startSel.origin;
  if (from && connected() && Math.hypot(st.wco[0] - from[0], st.wco[1] - from[1]) > 0.05
    && !confirm("The origin is not where it was when this plot was interrupted.\n\nIf you continue, the rest may not line up with the lines already drawn. To fix it, jog to the old origin and press “Set origin”.\n\nContinue anyway?")) return;
  if (startSel) startPlot(ids, ids.indexOf(startSel.id), startSel.path, isReverse());
  else startPlot(ids, 0, null, isReverse());
};
$("#btnPause").onclick = () => {
  if (!job) return;
  if (job.state === "running") api("/api/job/pause", {});
  else if (job.state === "paused") api("/api/job/resume", {});
};
$("#btnStop").onclick = () => { if (jobActive() && confirm("Abort the plot?\n(You can resume from this point later.)")) api("/api/job/stop", {}); };
$("#btnEstop").onclick = () => { if (jobActive()) api("/api/job/stop", {}); else api("/api/reset", {}); };

function renderResume() {
  const box = $("#resumeBox");
  if (!resumeInfo || jobActive()) { box.hidden = true; return; }
  const r = resumeInfo;
  box.hidden = false;
  box.innerHTML = `The last plot of this file was interrupted (${esc(r.time)}):<br>
    <b>Layer ${r.layer + 1} “${esc(String(r.layer_name).split("  ")[0])}”, path ${fmtNum(r.path + 1)}</b>${r.reverse ? " (reverse)" : ""}.
    ${r.moved ? "<br><small>The line was found again – its number changed because sublayers were shown or hidden.</small>" : ""}
    <button class="primary"><svg class="ic"><use href="#i-pick"/></svg>Show &amp; resume here</button>`;
  box.querySelector("button").onclick = () => {
    const ids = doc.layers.map((l) => l.id);
    if (!r.layer_ids.every((id) => ids.includes(id))) { logLocal("err", "The layers no longer match the file."); return; }
    order = r.layer_ids.map((id) => ({ id, on: true })).concat(ids.filter((id) => !r.layer_ids.includes(id)).map((id) => ({ id, on: false })));
    S.place = r.place; updatePlaceInputs();
    S.job.reverse = !!r.reverse; $("#chkReverse").checked = S.job.reverse; saveSettings({ job: { reverse: S.job.reverse }, place: S.place });
    startSel = { id: r.layer_ids[r.layer], path: r.path, origin: r.origin };
    renderLayers(); scheduleDraw();
    logLocal("info", "Resume point set (marked in the preview). Plotted lines are solid, the rest is faded – press Plot to continue.");
  };
}

/* Remaining time of the running job. Model seconds (layerCum) are scaled by the learned
   factor; once the current layer has run for a while, its measured speed takes over. */
let jobT = null, learned = "";
function jobTimes() {
  const f = timeFactor(), rev = job.reverse;
  const start = job.start || [0, null];
  let tot = 0, done = 0, futRaw = 0, curLeftRaw = 0, curTotalRaw = 0, curDone = 0, curSince = 0;
  const per = [];
  job.layers.forEach((jl, i) => {
    const dl = doc && doc.layers.find((x) => x.id === jl.id);
    const cum = dl ? layerCum(dl) : null;
    const n = cum ? cum.length - 1 : 0, Tl = cum ? cum[n] : 0;
    const at = (p) => (p === null || p === undefined) ? (rev ? Tl : 0)
      : rev ? Tl - cum[Math.min(n, Math.max(0, p + 1))] : cum[Math.min(n, Math.max(0, p))];
    let d = i < job.layer || job.state === "done" ? Tl : i > job.layer ? 0 : at(job.path);
    if (i < start[0]) d = Tl;
    tot += Tl; done += d;
    per.push(Tl - d);
    if (i === job.layer && job.state !== "done") {
      curDone = d; curLeftRaw = Tl - d; curTotalRaw = Tl;
      curSince = d - (i === start[0] ? at(start[1]) : 0);
    } else if (i > job.layer) futRaw += Tl;
  });
  // measured speed of the current layer (time since the layer started vs. model)
  let rLive = null, w = 0;
  if (job.state !== "pen_change" && (job.layer_elapsed || 0) > 45 && curSince > 30) {
    rLive = job.layer_elapsed / curSince;
    w = Math.min(1, curSince / 240);
  }
  const rCur = rLive === null ? f : f * (1 - w) + rLive * w;
  const rFut = rLive === null ? f : f * (1 - w / 2) + rLive * (w / 2);
  // learn from a layer once it is finished (or the plot ends)
  if (rLive !== null && curSince > 120) jobTimes.last = { id: job.id, layer: job.layer, r: rLive };
  const lst = jobTimes.last;
  if (lst && lst.id === job.id && (job.layer !== lst.layer || !jobActive())) {
    const k = `${lst.id}|${lst.layer}`;
    if (learned !== k) { learned = k; learnTimeFactor(lst.r); }
    jobTimes.last = null;
  }
  void curDone;
  const penLeft = curLeftRaw * rCur;
  return { frac: tot ? done / tot : 0, penLeft, penTotal: curTotalRaw * rCur, totalLeft: penLeft + futRaw * rFut,
    perLeft: per.map((x, i) => x * (i === job.layer ? rCur : rFut)) };
}

// --------------------------------------------------------------- plot summary and notifications
/* When a plot this page watched ends, a summary pops up (line length per pen and in total,
   times with the estimate from the start); it stays available under Plot. A short sound marks
   the end and every pen change; the server shows a system notification at the same moments. */
let sumSeen = "", sumWatched = "", lastJobState = "";
function estimateFrom(ids, sl, sp, rev) {
  let t = 0;
  ids.forEach((id, i) => {
    if (i < sl) return;
    const l = doc.layers.find((x) => x.id === id);
    if (!l) return;
    const c = layerCum(l), n = c.length - 1, T = c[n];
    if (i === sl && sp !== null && sp !== undefined) t += rev ? c[Math.min(n, sp + 1)] : T - c[Math.min(n, Math.max(0, sp))];
    else t += T;
  });
  return t * timeFactor();
}
function chime(kind) {
  if (!(S.job && S.job.notify)) return;
  try {
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    const notes = kind === "done" ? [660, 880, 1320] : [880, 660];
    notes.forEach((f, i) => {
      const o = ac.createOscillator(), g = ac.createGain(), t = ac.currentTime + i * 0.16;
      o.frequency.value = f; o.type = "sine";
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.2, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.3);
      o.connect(g).connect(ac.destination); o.start(t); o.stop(t + 0.32);
    });
    setTimeout(() => ac.close(), 1500);
  } catch (e) { /* no audio */ }
}
function showSummary(sm) {
  if (!sm) return;
  const done = sm.state === "done";
  const est = sm.estimate ? ` <span>(estimate ${fmtTime(sm.estimate)})</span>` : "";
  const rows = sm.pens.map((p) => `<tr><td><span class="sw" style="background:${p.color}"></span>${esc(p.name)}</td>
    <td class="n">${fmtNum(p.draw_m, 1)} m</td><td class="n">${fmtNum(p.paths)}</td>
    <td class="n">${p.secs === null ? "–" : fmtTime(p.secs)}</td></tr>`).join("");
  const pauses = sm.wall_secs - sm.plot_secs;
  $("#sumBody").innerHTML = `<h3>${done ? "Plot complete" : "Plot stopped"}</h3>
    <div class="sub">${esc(sm.file)} · ended ${esc(sm.ended)}${done ? "" : ` · ${esc(sm.message)}`}</div>
    <div class="big">
      <div><b>${fmtTime(sm.plot_secs)}</b><span>plot time${est}</span></div>
      <div><b>${fmtNum(sm.draw_m, 1)} m</b><span>of line drawn</span></div>
      <div><b>${fmtNum(sm.paths)}</b><span>lines (pen lifts)</span></div>
      <div><b>${fmtTime(sm.wall_secs)}</b><span>start to end${pauses > 5 ? `, incl. ${fmtTime(pauses)} pen changes and pauses` : ""}</span></div>
    </div>
    ${sm.pens.length ? `<table><tr><th>Pen</th><th class="n">Line</th><th class="n">Lines</th><th class="n">Time</th></tr>${rows}</table>` : ""}
    ${sm.pens.length > 1 && sm.pens.some((p) => p.secs === null) ? `<p class="note">Times per pen are measured when the plot pauses between layers (pen change).</p>` : ""}
    ${sm.errors ? `<p class="note warn">${sm.errors} error${sm.errors > 1 ? "s" : ""} reported by the plotter – see the console.</p>` : ""}`;
  const dlg = $("#sumDlg");
  if (!dlg.open) dlg.showModal();
}
$("#btnSummary").onclick = () => job && showSummary(job.summary);
function watchJobEnd() {
  if (!job) { $("#btnSummary").hidden = true; return; }
  const id = String(job.id);
  if (jobActive()) sumWatched = id;                     // this page saw the plot running
  if (job.state === "pen_change" && lastJobState !== "pen_change" && sumWatched === id) chime("pen");
  lastJobState = job.state;
  const finished = (job.state === "done" || job.state === "aborted") && job.summary;
  $("#btnSummary").hidden = !finished;
  if (finished && sumWatched === id && sumSeen !== id) {
    sumSeen = id;
    if (job.state === "done") chime("done");
    showSummary(job.summary);
  }
}

function renderJob() {
  watchJobEnd();
  const active = jobActive();
  if (!active && viewOff.size) { viewOff.clear(); renderLayers(); scheduleDraw(); }
  // the resume hint only makes sense while no plot is running
  if (active) $("#resumeBox").hidden = true;
  else if (resumeInfo && $("#resumeBox").hidden) renderResume();
  $("#btnStart").disabled = active || !doc || !connected();
  $("#btnPause").disabled = !job || !["running", "paused"].includes(job.state);
  const paused = !!(job && job.state === "paused");
  if ($("#btnPause").dataset.p !== String(paused)) {
    $("#btnPause").dataset.p = String(paused);
    $("#btnPause").innerHTML = paused ? '<svg class="ic"><use href="#i-play"/></svg>Resume' : '<svg class="ic"><use href="#i-pause"/></svg>Pause';
  }
  $("#btnStop").disabled = !active;
  const pc = $("#penChange");
  if (job && job.state === "pen_change") {
    pc.hidden = false;
    const nl = job.layers[job.layer];
    const html = `${esc(job.message)}<br><small>If you stop now, the plot resumes later at layer ${job.layer + 1}${nl ? ` “${esc(nl.name)}”` : ""}, path 1.</small><button class="primary"><svg class="ic"><use href="#i-play"/></svg>Continue – pen changed</button>`;
    if (pc.dataset.html !== html) { pc.innerHTML = html; pc.dataset.html = html; }
    pc.querySelector("button").onclick = () => api("/api/job/resume", {});
  } else { pc.hidden = true; pc.dataset.html = ""; }

  if (!job) { jobT = null; $("#progText").textContent = "Ready"; $("#progBar").style.width = "0"; $("#sbJob").textContent = ""; return; }
  jobT = doc && jobActive() ? jobTimes() : null;
  const T = jobT || jobTimes();
  if (jobT) $("#totalTime").textContent = `≈ ${fmtTime(T.totalLeft)} left`;
  const efrac = T.frac, remain = T.totalLeft;
  $("#progBar").style.width = (efrac * 100).toFixed(1) + "%";
  const L = job.layers[Math.min(job.layer, job.layers.length - 1)];
  const parts = [];
  const stateName = { "running": "Plotting", "paused": "Paused", "pen_change": "Pen change" }[job.state] || "";
  if (job.state === "done") parts.push(`Done in ${fmtTime(job.elapsed)}`);
  else if (job.state === "aborted") parts.push(job.message);
  else {
    parts.push(`${stateName} · layer ${job.layer + 1}/${job.layers.length} “${L ? L.name : ""}”`);
    parts.push(`Path ${fmtNum(job.path + 1)}/${fmtNum(L ? L.count : 0)} · ${fmtNum(efrac * 100, 1)} %`);
    parts.push(`This pen: ~${fmtTime(T.penLeft)} left of ${fmtTime(T.penTotal)}`);
    parts.push(`Total: ~${fmtTime(remain)} left · ${fmtTime(job.elapsed)} elapsed`);
  }
  if (job.errors) parts.push(`${job.errors} error${job.errors > 1 ? "s" : ""} – see console`);
  $("#progText").innerHTML = parts.map(esc).join("<br>");
  $("#sbJob").textContent = jobActive() ? `${stateName} · ${fmtNum(efrac * 100, 1)} % · ~${fmtTime(remain)} left`
    : job.state === "done" ? `Done in ${fmtTime(job.elapsed)}` : "";
}

// --------------------------------------------------------------- control
$$("[data-jog]").forEach((b) => b.onclick = () => {
  const [dx, dy] = b.dataset.jog.split(",").map(Number);
  api("/api/jog", { x: dx * jogStep, y: dy * jogStep });
});
$$("[data-zjog]").forEach((b) => b.onclick = () => api("/api/jog", { z: +b.dataset.zjog }));
// take the current Z height as pen up/down
function takeZ(key, label) {
  if (!st || !st.connected) return;
  const z = Math.round(st.wpos[2] * 100) / 100;
  const other = key === "z_up" ? S.machine.z_down : S.machine.z_up;
  if (key === "z_up" ? z >= other : z <= other) {
    logLocal("warn", `Careful: “pen up” must be smaller than “pen down” (Z ${z} vs. ${other}).`);
  }
  S.machine[key] = z;
  saveSettings({ machine: { [key]: z } });
  bindSettings();
  logLocal("info", `${label} set to ${z} mm`);
}
$("#btnZasUp").onclick = () => takeZ("z_up", "Pen up");
$("#btnZasDown").onclick = () => takeZ("z_down", "Pen down");

function setJogStep(v) {
  if (!(v > 0)) return;
  jogStep = v;
  $("#jogCustom").value = v;
  $$("#jogStep [data-step]").forEach((x) => x.classList.toggle("on", +x.dataset.step === v));
  try { localStorage.setItem("jogStep", String(v)); } catch (e) { /* ignore */ }
}
$$("#jogStep [data-step]").forEach((b) => b.onclick = () => setJogStep(+b.dataset.step));
$("#jogCustom").onchange = () => setJogStep(parseFloat($("#jogCustom").value));
try { const v = parseFloat(localStorage.getItem("jogStep")); if (v > 0) setJogStep(v); } catch (e) { /* ignore */ }
$("#btnPenUp").onclick = () => api("/api/pen", { down: false });
$("#btnPenDown").onclick = () => api("/api/pen", { down: true });
$("#btnZero").onclick = async () => {
  const r = await api("/api/zero", {});
  if (r && r.error && job && job.state === "pen_change") alert(r.error);
};
$("#btnGoZero").onclick = () => api("/api/goto_zero", {});
$("#btnMachineZero").onclick = () => api("/api/goto_machine_zero", {});
$("#btnUnlock").onclick = () => api("/api/unlock", {});

// closing the window: save pending settings and tell the server (it then exits)
window.addEventListener("pagehide", () => {
  if (forbidden) return;          // stale page: the server would refuse it anyway
  if (saveTimer_active()) {
    clearTimeout(saveTimer);
    navigator.sendBeacon(withToken("/api/settings"), new Blob([JSON.stringify(pendingSave)], { type: "application/json" }));
    pendingSave = {};
  }
  navigator.sendBeacon(withToken("/api/bye"), new Blob(["{}"], { type: "application/json" }));
});

window.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  const map = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  // enabled when no plot is running – or during a pen change
  const free = !jobActive() || job.state === "pen_change";
  if (map[e.key] && connected() && free) {
    e.preventDefault(); api("/api/jog", { x: map[e.key][0] * jogStep, y: map[e.key][1] * jogStep });
  } else if (e.key === "PageUp" && free) { e.preventDefault(); api("/api/pen", { down: false }); }
  else if (e.key === "PageDown" && free) { e.preventDefault(); api("/api/pen", { down: true }); }
  else if (e.key === " ") {
    e.preventDefault();
    if (job && job.state === "running") api("/api/job/pause", {});
    else if (connected()) api("/api/jog/cancel", {});
  }
});

// connection
async function loadPorts() {
  const j = await api("/api/ports");
  const sel = $("#port");
  sel.innerHTML = (j.ports || []).map((p) => `<option value="${esc(p.port)}">${esc(p.port)} – ${esc(p.desc)}</option>`).join("");
  const want = S.connection.port;
  if ([...sel.options].some((o) => o.value === want)) sel.value = want;
}
$("#btnPorts").onclick = loadPorts;
$("#btnConnect").onclick = async () => {
  const b = $("#btnConnect");
  if (connected()) { await api("/api/disconnect", {}); return; }
  b.disabled = true; b.textContent = "Connecting…";
  await api("/api/connect", { port: $("#port").value, baud: +$("#baud").value });
  b.disabled = false;
};

// console
$("#cmdForm").onsubmit = (e) => {
  e.preventDefault();
  const v = $("#cmd").value.trim();
  if (v) api("/api/command", { gcode: v });
  $("#cmd").value = "";
};
function addLog(e) {
  if (e.k === "debug") return;          // internal diagnostics, handled automatically
  const box = $("#log");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
  const div = document.createElement("div");
  div.className = e.k;
  div.innerHTML = `<span class="t">${esc(e.t)}</span>${esc(e.m)}`;
  box.appendChild(div);
  while (box.childElementCount > 500) box.firstChild.remove();
  if (atBottom) box.scrollTop = box.scrollHeight;
}
function logLocal(k, m) { addLog({ k, m, t: new Date().toLocaleTimeString("en-GB") }); }

// --------------------------------------------------------------- Status
let lastJobKey = "";
// A 403 means the server was restarted and made a new token (e.g. after closing the
// console window, this tab stayed open). Reload once to get the new token; if that
// doesn't help, stop polling instead of knocking on the door forever.
function onForbidden() {
  if (forbidden) return;
  forbidden = true;
  let last = 0;
  try { last = Number(sessionStorage.getItem("nibReloadAt")) || 0; } catch (e) { /* storage blocked */ }
  if (Date.now() - last > 15000) {
    try { sessionStorage.setItem("nibReloadAt", String(Date.now())); } catch (e) { /* storage blocked */ }
    location.reload();
    return;
  }
  st = null; renderStatus();
  logLocal("err", "Nib was restarted and doesn't accept this page any more – please reload it (F5) or close this tab.");
}

async function poll() {
  if (forbidden) return;
  try {
    const r = await fetch(`/api/status?log=${logSeq}`, { headers: AUTH });
    if (r.status === 403) { onForbidden(); return; }
    const j = await r.json();
    // another device opened a file or changed the drawing: show that instead of the old one
    if (docRev !== null && j.rev > docRev && !docLoading) { location.reload(); return; }
    st = j.machine;
    serverArea = j.area;
    // take over settings the server changed (firmware limits)
    if (j.mset && stable(j.mset) !== stable(S.machine) && !saveTimer_active()) {
      S.machine = j.mset; bindSettings(); renderLayers();
    }
    applySpeedLimits(j.vmax);
    if (j.done && doc && !doc.test && JSON.stringify(j.done) !== JSON.stringify(doneMarks)) { doneMarks = j.done; renderLayers(); }
    const prevActive = jobActive();
    job = j.job;
    j.log.forEach((e) => { addLog(e); logSeq = Math.max(logSeq, e.n); });
    renderStatus();
    renderJob();
    const key = job ? `${job.state}|${job.layer}|${Math.floor(job.path / 50)}` : "";
    if (key !== lastJobKey) { lastJobKey = key; renderLayers(); }
    if (prevActive && !jobActive() && job && job.state === "aborted" && doc) {
      resumeInfo = { layer_ids: job.layer_ids, layer: job.resume[0], path: job.resume[1], place: S.place, origin: st && st.wco.slice(0, 2), reverse: job.reverse,
        layer_name: job.layers[job.resume[0]] ? job.layers[job.resume[0]].name : "", time: "just now" };
      renderResume();
    }
    scheduleDraw();
  } catch (e) {
    st = null; renderStatus();
  }
  setTimeout(poll, 300);
}
const HOME_HINT = "Before you switch the plotter on, push the carriage into the back left corner. Once connected, machine home and origin are set there automatically.";
const HOME_HINT_ON = "Was the carriage in the back left corner when you switched the plotter on? Then press the house: the pen moves a little away from the frame, and that point becomes the origin. If not, switch it off, push the carriage there and switch it on again.";
function renderStatus() {
  const pill = $("#statePill");
  const s = st && st.connected ? st.state : "Disconnected";
  const cls = !st || !st.connected ? "off" : /^Idle/.test(s) ? "idle" : /^(Run|Jog|Home)/.test(s) ? "run" : /^(Hold|Door)/.test(s) ? "hold" : /^Alarm/.test(s) ? "alarm" : "off";
  const names = { Idle: "Ready", Run: "Running", Jog: "Jogging", Hold: "Hold", Alarm: "Alarm", Door: "Door", Home: "Homing", Sleep: "Sleep", Check: "Check mode" };
  pill.className = "state " + cls;
  pill.textContent = names[s.split(":")[0]] || s;
  const on = st && st.connected;
  $("#posX").textContent = on ? st.wpos[0].toFixed(2) : "–";
  $("#posY").textContent = on ? st.wpos[1].toFixed(2) : "–";
  $("#posZ").textContent = on ? st.wpos[2].toFixed(2) : "–";
  const hint = !on ? HOME_HINT : st.no_origin && !jobActive() ? HOME_HINT_ON : "";
  $("#homeHint").hidden = !hint;
  if (hint && $("#homeHint").textContent !== hint) $("#homeHint").textContent = hint;
  const so = $("#sbOrigin");
  so.textContent = !on ? "" : !st.zero_set ? (st.no_origin ? "Origin not set" : "Origin kept from before") : st.origin_home ? "Origin: machine home" : "Origin set";
  so.classList.toggle("warn", !!(on && !st.zero_set));
  $("#btnZasUp").disabled = $("#btnZasDown").disabled = !on || jobActive();
  $("#btnConnect").textContent = on ? "Disconnect" : "Connect";
  $("#btnConnect").classList.toggle("primary", !on);
  $("#port").disabled = on; $("#baud").disabled = on;
  const ctl = on && !jobActive();
  $$(".panel.left button, #btnFrame, #cmdForm button").forEach((b) => b.disabled = !ctl);
  // during a pen change: jogging, pen up/down, setting the origin and going to the origin are allowed
  if (on && job && job.state === "pen_change")
    $$("[data-jog], [data-step], #jogCustom, #btnGoZero, #btnPenUp, #btnPenDown, #btnZero, [data-zjog]").forEach((b) => b.disabled = false);
  $("#btnUnlock").disabled = !on;
}

// --------------------------------------------------------------- Start
(async function init() {
  applyTheme(theme);
  // the server may just be restarting: keep trying instead of showing an empty page
  const load = async (path) => {
    for (;;) {
      const j = await api(path);
      if (!j.error || forbidden) return j;
      await new Promise((r) => setTimeout(r, 2000));
    }
  };
  S = await load("/api/settings");
  DEF = await load("/api/defaults");
  if (forbidden) return;
  bindSettings();
  await loadVpype();   // after bindSettings: fills the pipeline list and picks a valid entry
  updatePlaceInputs();
  await loadPorts();
  resizeCanvas(); fitView();
  const d = await api("/api/doc");
  if (d.doc) setDoc(d, false);
  poll();
})();

// --------------------------------------------------------------- resizing panels
(function layoutResize() {
  const DEFAULTS = { lw: 290, rw: 330, ch: 150 };
  const lay = $(".layout");
  let L = {};
  try { L = JSON.parse(localStorage.getItem("layout")) || {}; } catch (e) { L = {}; }
  const limits = (k) => k === "ch"
    ? [60, Math.max(80, $(".stage").clientHeight - 200)]
    : [200, Math.max(260, (window.innerWidth - (k === "lw" ? (L.rw || DEFAULTS.rw) : (L.lw || DEFAULTS.lw))) - 300)];
  function apply() {
    for (const k of ["lw", "rw", "ch"]) {
      const [lo, hi] = limits(k);
      const v = Math.round(Math.min(hi, Math.max(lo, L[k] || DEFAULTS[k])));
      lay.style.setProperty("--" + k, v + "px");
    }
  }
  function save() { try { localStorage.setItem("layout", JSON.stringify(L)); } catch (e) { /* ignore */ } }
  apply();
  window.addEventListener("resize", apply);
  $$(".gutter").forEach((g) => {
    const k = g.dataset.g;
    g.addEventListener("dblclick", () => { delete L[k]; save(); apply(); });
    g.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      g.setPointerCapture(e.pointerId);
      const start = k === "ch" ? e.clientY : e.clientX;
      const from = k === "lw" ? $(".panel.left").offsetWidth : k === "rw" ? $(".panel.right").offsetWidth : $(".console").offsetHeight;
      g.classList.add("drag");
      document.body.classList.add("resizing", k === "ch" ? "row" : "col");
      const move = (ev) => {
        const d = (k === "ch" ? ev.clientY : ev.clientX) - start;
        // the left panel grows to the right, the right panel and the console grow to the left/up
        L[k] = from + (k === "lw" ? d : -d);
        apply();
      };
      const up = () => {
        g.classList.remove("drag");
        document.body.classList.remove("resizing", "row", "col");
        g.removeEventListener("pointermove", move);
        g.removeEventListener("pointerup", up);
        const v = parseFloat(lay.style.getPropertyValue("--" + k));
        if (v) L[k] = v;
        save();
      };
      g.addEventListener("pointermove", move);
      g.addEventListener("pointerup", up);
    });
  });
})();
