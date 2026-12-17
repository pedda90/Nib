# Changelog

## 1.4.1 – unreleased
Nib can run on a computer next to the plotter and be used from other devices in the network.

- **Network access:** started with `server.py --lan`, Nib can be opened from other computers, tablets
  and phones at home, protected by a password (`server.py --set-password`). Without `--lan`
  nothing changes: Nib is reachable from its own computer only.
- **Page for phones and tablets:** *Plot* shows percentage, time left, current pen, pen changes and
  errors, and can pause, resume or stop the plot. *Controls* has jogging, pen up/down, origin, unlock
  and machine home.
- **Distance to the frame:** *Machine home*, jogging and plots now stay 2 mm away from the frame at the
  back left corner (*Machine* → *Edge distance*; 0 = as before). After
  connecting, this point is set as the origin automatically, so the house and *Machine home* lead to the
  same place until you use *Set origin*. A note reminds you to push the carriage into that corner before
  switching the plotter on.
- Resuming a plot asks first if the origin is no longer where it was when the plot was interrupted.
- The pen position X/Y/Z is now shown at the top left and stays visible when scrolling.
- *Max X / Max Y* is now the usable size from machine home, e.g. 420 × 297 for A3; the edge distance
  is added by Nib.
- Number fields: Enter finishes editing. Disconnecting no longer shows a red read error.
- If Nib crashes inside a library, the reason now goes to the log.
- **Automatic start on a Mac:** `autostart_mac.command` sets Nib up to start with the Mac.
- With Nib open on several devices, the others reload when one of them opens a file or changes the
  drawing, and a plot can't be started from an outdated page.
- **Preview:** with *Ink: fineliner*, strokes now also get darker where they overlap within one
  colour, not only between colours – including lines that cross or retrace themselves. In files with
  more than 3000 lines per colour this shows once you zoom in.

## 1.4.0 – 2026-12-01
Nib now runs on Linux, sends finished G-code files, optimizes with vpype if you like, and plots with less pen-up travel.

- **Linux version:** a ready-to-run build for Linux (x86-64), with its own program window like on
  Windows and macOS. Settings are stored in `~/.config/Nib`. If the system lacks the libraries for
  the window, Nib opens in the browser instead. From source: `Start Nib.sh`, `build_linux.sh`.
- If Linux denies access to the plotter's port, Nib says how to fix it (the `dialout` group).
- **Shorter travel:** *Standard* now refines the line order with a 2-opt pass – up to a quarter
  less pen-up travel and fewer pen lifts on typical drawings, with exactly the same order on every
  run (thanks to walidaziz, PR #4). A plot interrupted with an older Nib can't be resumed after the
  update, as its lines now come in a different order; finish it before updating.
- **Optimization mode:** *Standard* is Nib's own optimization; *Off – as in the file* plots the lines
  unchanged and in the order of the file – for files you've already optimized yourself (e.g. with vpype).
- **G-code files:** **Open file** (formerly *Open SVG*) also takes finished G-code, e.g. from
  vpype-gcode. Nib sends its lines unchanged, with preview, limit check, progress and resuming per
  stroke – so Nib can be used purely as the sender.
- **vpype pipelines:** a third optimization mode hands the lines to vpype (installed separately)
  and runs a pipeline file (`.vpy`) on them. *Fast* and *Thorough* come with Nib; edit them or add
  your own via **Open folder**. Colours, layers, sublayers and hatch fill stay intact. Without vpype,
  or if it reports an error, Nib uses the standard optimization and says so.

## 1.3.3 – 2026-11-27
Plot times per layer, and the clock stops when a plot ends.

- Each layer shows its estimated plot time next to the line length and number of paths; while
  plotting, the time left for the current layer.
- The plot time stops when a plot ends: “Done in …” no longer keeps counting up afterwards.

## 1.3.2 – 2026-11-26
Nib now remembers the settings of every file, so a half-finished drawing continues where it left off.

- **Settings per file:** Nib remembers placement, optimization and hatch settings, hidden
  sublayers, layer order and ticks, and the plot direction of every file. Loading it again – even
  much later – brings them back. Layers that were plotted to the end get a ✓ and are unticked
  then, so a half-finished drawing continues with the next colour; **Plot everything again**
  starts over. Stored in `file_memory.json`.
- New README screenshots: a four-colour CMYK portrait (56,000 lines) placed on A4.
- Colour layers whose name already contains the colour code (e.g. “1 Yellow (#f5d000)” from the drawing software) don't show it twice.

## 1.3.1 – 2026-11-25
A small fix for 1.3.0.

- Buttons that should be hidden stay hidden (e.g. “Summary of the last plot” showed while plotting).
- New screenshots with a hatched layer; all release notes use the same layout.

## 1.3.0 – 2026-11-25
Hatch fill for filled shapes, a summary at the end of every plot, and notifications.

- **Hatch fill:** filled shapes can be hatched or cross-hatched per layer, with adjustable spacing
  (on paper, independent of the scale) and angle, optionally with the outline. A test strip with
  six spacings helps to find the right one for a pen; it loads like a drawing (also without a
  file) and gives your file back when closed. Lines can be joined into zigzags or drawn one by
  one. Preview and time estimate include it.
- **Plot summary** when a plot ends or is stopped: plot time with the estimate in brackets, line
  length per pen and in total, number of lines, time per pen and from start to end.
- **Notifications:** a system notification (Windows, macOS) and a short sound when the plot ends
  or the next pen is due. Can be switched off under *Layers*.
- Number fields accept a decimal comma as well as a point (1,5 or 1.5), whatever the system language.
- Refused API requests no longer make Windows reset the connection.

## 1.2.0 – 2026-11-25
Safer and more reliable: the local API is protected, two streaming problems are fixed, and the
releases are now built automatically.

- **Security:** the local API only answers Nib's own page. Other web sites open in the browser
  can no longer control the plotter (per-start access token, Host/Origin check, JSON-only POSTs,
  no framing). A tab left open from an earlier start reloads itself to get the new token.
- **Pen change:** if the controller restarts during a pen change (e.g. a loose USB cable), the
  origin is lost – the job now stops instead of drawing the next layer in the wrong place.
  The reset and unlock buttons keep working as before.
- **Pen delays:** a pen up/down delay of about 0.4 s or more no longer confuses the streaming
  (acknowledgements were taken as lost during the pause, which could overflow the controller's
  receive buffer).
- The simulator handles `G4` like the real controller. Automated tests in `tests/`
  (`python -m pytest tests`), run by GitHub Actions on every push; `Nib.exe` and `Nib.app` for
  releases are now built there too.

## 1.1.0 – 2026-11-24
Nib now runs on macOS as a native app, alongside Windows.

- **macOS:** Nib now runs on macOS as a native app (`Nib.app`, Apple Silicon), tested with the
  UUNATeK 3.0. Native dialogs, macOS serial ports (`/dev/cu.*`), settings in
  `~/Library/Application Support/Nib`. `Start Nib.command` and `build_app.command` for running and
  building from source.
- **Version number** shown in Nib.app (*About Nib*) and in Nib.exe (*Properties → Details*).
- The total line length above the preview now follows the scale, like the per-layer lengths.
- New screenshots (A3 landscape); the README shows dark mode first.
- `build_exe.bat` shows its progress, stops early if Nib.exe is still running and keeps its window open.

## 1.0.0 – 2026-11-24
The first public release of Nib, a modern control software for the UUNATeK 3.0 pen plotter
(GRBL/FluidNC), for Windows 10 and 11.

- SVG import from Illustrator, Inkscape and similar tools, at the correct size in mm.
- Layers by colour or by layer, with automatic pauses for pen changes.
- Path optimisation: sorting, joining lines, removing duplicates, simplifying.
- Live preview with progress and a realistic time estimate.
- Pause/resume, and resuming after an abort, even after restarting Nib.
- Plotting in reverse, or starting from any path.
- Pen-height setup, jogging and a G-code console.
- Built-in simulator for trying everything out without a plotter.
- Light and dark theme.
