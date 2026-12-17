# Nib – Usage

Every control and setting explained, plus tips for safe operation.
Installation and first start are covered in the [README](README.md).

**Layout:** controls on the left, the preview in the middle with the console below it, and
placement, optimization, layers and plot on the right. **Open file** and the info about the loaded
file sit in the bar above the preview. Drag the dividers to resize the side panels and the console;
double-click a divider to restore the default. The layout is remembered.

**Preview ink** (bar above the preview): **Ink: fineliner** shows transparent inks that mix where
they overlap, like real fineliners – between colours and within one colour, also where a line
crosses itself (in big files only once you zoom in). **Ink: opaque** shows gel or paint pens that cover what was
plotted before, so the layer order matters. The field next to it is the **pen tip width** in mm;
lines are drawn exactly this wide. Both only change the preview, not the plot.

**Paper colour** (the colour field next to the paper size): shows the plot on coloured or black
paper. A pen that is lighter than the paper (e.g. a white gel pen on black paper) is always shown
as opaque – otherwise it couldn't be seen. White means plain paper. Preview only.

**Light/dark:** the button next to **STOP** at the top right cycles through *System* (follows Windows or macOS),
*Light* and *Dark*. **Collapsing:** sections with an arrow in their title (e.g. *Speed & pen*, *Machine*,
*Optimization*) open and close when you click the title; their state is remembered.
**Status bar** (bottom): machine state, whether an origin is set and, while plotting,
a short progress summary.

---

## Position and jog (top left)

At the very top: the pen position **X / Y / Z** in mm. It stays visible when you scroll the panel.
X and Y are measured from the origin; Z is the pen height (0 = fully up, larger = lower).

| Control | What it does |
|---|---|
| **0.1 / 1 / 10 / 50 / custom** | Step size in mm. Each arrow click moves this far. The keyboard arrow keys work too. |
| **Arrows** | Move the pen in X/Y. Movement stops automatically at the edge of the work area. |
| **Pen up / Pen down** | Moves Z to the “Pen up (Z)” or “Pen down (Z)” height, e.g. to check that the pen touches down properly. |
| **Set origin** | The current position becomes the corner of your sheet. Placement (X/Y) in the preview is measured from here. |
| **House (center of the arrows)** | Returns to the point set with “Set origin”, with the pen raised. After connecting, that is the same point as **Machine home**. |
| **Machine home** | Moves to the back left corner where the plotter was switched on, keeping the **Edge distance** to the frame. After connecting, this is also the origin. An origin you set is kept. |
| **Unlock** | After an alarm (e.g. a limit was hit) the plotter is locked. This clears the lock without losing the origin. |
| **▲ 0.5 / ▲ 0.1 / ▼ 0.1 / ▼ 0.5** | Raise (▲) or lower (▼) the pen in small steps to set up the pen height. |
| **Set as up / Set as down** | Stores the current Z height as “Pen up (Z)” or “Pen down (Z)”. |

Keyboard: arrow keys jog, PgUp/PgDn raise and lower the pen, space pauses the plot.
While a plot is running, the jog controls are locked (except during a pen change, see below).

### Setting up the pen height (new pen / different paper)

1. Click **Pen up**.
2. Go down with **▼ 0.5**, finishing with **▼ 0.1**, until the tip just touches the paper.
3. Go another **0.5–1 mm** lower (a little pressure), then click **Set as down**.
4. Go back up with **▲** until the pen is safely clear (about 1–2 mm above the paper), then **Set as up**.
5. Check with **Pen down** / **Pen up**.

---

## Speed & pen

| Setting | Meaning | Notes |
|---|---|---|
| **Drawing** | Speed with the pen down | Slower gives cleaner, richer lines. Too fast can make fineliners skip or fade. |
| **Travel** | Speed with the pen up between lines | Don't run it at the very maximum – e.g. **8000 mm/min** – or the plotter may lose steps (see below). |
| **Jog** | Speed when jogging with the arrows | – |
| **Pen up (Z)** | Z height with the pen raised | Only as high as needed (e.g. 0.5–2 mm). Higher wastes time over thousands of lifts. |
| **Pen down (Z)** | Z height at which the pen draws | Paper contact plus a little pressure (currently 5 mm). |
| **Z speed** | How fast the pen moves up and down | Too fast can slam the pen onto the paper and leave dots or blots at line starts. |
| **Delay after down** | Wait (s) after lowering before moving | Helps if line starts are missing or faint (e.g. 0.05–0.2 s). |
| **Delay after up** | Wait (s) after lifting before moving away | Helps with small hooks or drag marks at line ends. |

**Z values** are in mm from the power-on position. **0 = fully up**, larger values go lower.
The firmware allows **0 to 12 mm**.

**Delays** are normally 0. Each delay is added per line: with 14,000 lines, 0.1 s already adds
about **23 minutes**.

**Maximum values:** on connect, speeds are automatically capped at the firmware maximum
(X/Y 11,000 mm/min, Z 5000 mm/min).

**While plotting:** values are fixed when the plot starts. Changes apply to the next plot.

---

## Machine (work area and limits)

The plotter has no limit switches. It only knows how far it has moved **since it was switched on**.
So the power-on position counts as 0/0, and all limits are measured from there.

**Every time you switch the plotter on:**

1. Push the carriage into the **back left corner**, then switch the plotter on.
2. Connect in Nib. Machine home and the origin are now both set to the same point, 2 mm away from the
   frame. Nothing moves yet, so the position shows -2/-2; the **house** takes the pen to 0/0.
3. Only if your sheet lies somewhere else: jog there and press **Set origin**. The house then returns to
   the sheet, **Machine home** to the back left corner.

If the plotter stayed on and only Nib was restarted, the origin you had set is kept.

Nib can't detect where the carriage was when the plotter was switched on. If it wasn't in the corner,
switch the plotter off, push the carriage there and switch it on again.

- **Edge distance:** how far Machine home, jogging and plots stay away from the frame at that corner
  (default 2 mm). Without it, the carriage would touch the frame at 0/0.

- **Max X / Max Y:** size of the usable area from machine home (dashed in the preview), e.g. 420 × 297
  for A3. The plotter firmware has to allow this size plus the edge distance, counted from the power-on corner.
  Jogging stops at the limit; plots and frames outside it are not started at all.
- The UUNATEK firmware allows **420 × 297 mm** from the power-on corner, so with an edge distance of 1 mm
  the pen moves 419 × 296 mm even with Max X/Y set to 420 × 297. A smaller value you enter is kept and never
  enlarged automatically on connect.
- **Enforce limits** should always be on.
- **Invert X / Invert Y / Swap X/Y:** only needed if the arrows move in the wrong direction.

---

## Optimization

Applied when a file is loaded. After changing anything, press **Recalculate**.
Each field shows its default below it; changed values are highlighted.
**Defaults** resets everything (then “Recalculate” again).

| Setting | Default | Meaning |
|---|---|---|
| **Group layers by** | Automatic | *Color:* one layer per pen color. *Layer/group:* one layer per Illustrator layer. *Everything:* a single layer. *Automatic:* by color if the file has up to 12 colors (a single-color file becomes one layer with its Illustrator layers as sublayers), otherwise by layer. |
| **Mode** | Standard | *Standard:* Nib cleans up the lines with the settings below. *Off – as in the file:* the lines are plotted unchanged and in the order of the file (no sorting, joining, simplifying or removing); the settings below are hidden. For files you've already optimized yourself, e.g. with vpype. Hatch fill still works; its lines come after the file's lines and aren't sorted either. *vpype pipeline:* the lines go through [vpype](#vpype-pipelines) instead (see below). |
| **Optimize order** | on | Sorts the lines so that travel moves are as short as possible. Saves the most time. |
| **Join connecting lines** | on | Lines whose end is almost at the start of the next one are drawn in one stroke without lifting. |
| **Remove duplicates** | on | Identical lines (e.g. exported twice from Illustrator) are drawn only once. |
| **Join within** | 0.1 mm | Maximum gap for two lines to count as “connecting”. Larger = fewer lifts, but small gaps get bridged. |
| **Simplify** | 0.02 mm | Removes points that deviate less than this from the line. Larger = faster, but curves get more angular. |
| **Drop shorter than** | 0 mm | Lines shorter than this are not plotted (against dots and crumbs). |

### vpype pipelines

[vpype](https://github.com/abey79/vpype) is a free tool for plotter files with many more
optimizations (and much more). With **Mode: vpype pipeline**, Nib hands all lines – including hatch
fill – to vpype and plots what comes back; colours, layers and sublayers stay as they are.

- **Installing vpype:** vpype isn't part of Nib, it is a separate program and needs Python
  3.11–3.13 (not 3.14). The simplest way, the same on Windows, macOS and Linux, is
  [uv](https://docs.astral.sh/uv/): install uv, then run `uv tool install --python 3.13 vpype` –
  uv fetches the right Python by itself. With pipx and Python 3.13 already installed:
  `pipx install --python 3.13 vpype` (Windows: `py -3.13 -m pipx install vpype`).
  Restart Nib afterwards. Nib looks for vpype on the PATH and in `~/.local/bin` (and on macOS/Linux
  also `/opt/homebrew/bin`, `/usr/local/bin`); elsewhere, set the environment variable `NIB_VPYPE`
  to the full path of the vpype program. Without vpype the mode shows *vpype – not installed*.
- **Pipeline:** a text file (`.vpy`) with vpype commands, one per line, `#` starts a comment.
  Two come with Nib: *Fast* (join touching lines, sort) and *Thorough* (also simplify, start closed
  shapes where the pen arrives, sort with 2-opt – slower, shorter plots). **Open folder** shows the
  folder (`vpype` next to `settings.json`); edit the files or add your own, then **Reload list** and
  **Recalculate**. Example – drop lines under 1 mm and sort: `filter --min-length 1mm` and `linesort`.
- Nib already reads the file and writes the G-code, so a pipeline contains only processing
  commands – no `read`, `write` or `gwrite`. Commands that move lines to other layers or delete
  layers (`lmove`, `ldelete`, …) don't fit, as Nib relies on its own layers.
- If vpype isn't found or reports an error, Nib uses the standard optimization and shows vpype's
  message.

---

## G-code files

Besides SVGs, **Open file** (or dropping a file on the preview) also takes finished G-code
(`.gcode`, `.nc`, `.ngc`, `.gc`, `.gco`, `.tap`, `.cnc`), e.g. from vpype-gcode. Nib then works
purely as the sender:

- **Sent unchanged:** the file's lines go to the plotter as they are. Only comments and empty lines
  are left out, plus lines that would break sending: `$` commands (settings, homing) and program
  pauses / tool changes (`M0`, `M1`, `M6`). A note (⚠ above the preview) says what was removed.
- **Position:** the coordinates in the file are measured from the origin you set, like Nib's own
  plots. The file can't be moved, scaled or rotated; placement, optimization and *Plot in reverse*
  are locked. **Trace frame** and the limit check work as usual, the limit check also covers the
  file's Z heights.
- **Preview:** Nib works out where the pen is down: from the Z values (compared with your pen
  heights under *Pen height*), otherwise from `M3`/`M5` (servo pens), otherwise G1 moves count as
  drawing and G0 moves as travel. The layer is called “G-code”; its paths are the pen-down strokes.
- **Resuming and starting at a path** work per stroke: Nib restores units (`G20`/`G21`),
  absolute mode and the feed, lifts the pen with the file's own pen-up command and continues with
  the travel to that stroke. Files with relative moves (`G91`) can only be plotted from the start.
- The time estimate uses Nib's speeds, not the feeds in the file, so it is only a rough guide.

---

## Hatch fill

Filled shapes (e.g. a red area in Illustrator) are normally plotted as their outline only.
Layers that contain filled shapes show a **Fill** line under them in the layer list (“3 filled
shapes”); click it to open the settings:

| Setting | Meaning |
|---|---|
| **Off / Hatch / Cross** | *Hatch:* parallel lines. *Cross:* a second set at 90° – darker. |
| **Spacing** | Distance between the lines, measured **on paper** – it stays the same when you scale the design. |
| **Angle** | Direction of the lines (0° = horizontal). |
| **Trace the outline too** | Also draws the edge of the shape, for a clean border. Shapes that have a stroke of their own keep it either way. |
| **Connect lines** | On: neighbouring lines are joined into zigzags where that stays inside the shape – far fewer pen lifts, much faster. Off: every line is drawn on its own with the pen lifted in between – no connecting strokes along the edge, but slower. |

The hatching appears in the preview right away, and the time estimate includes it. Holes
(like in an “O”) stay empty, following the file's fill rule. The test strip uses the layer's
current settings, including “Connect lines”.

**Finding the right spacing:** the real line width depends on the pen, the pressure and the paper,
so there's a test strip instead of a pen-width setting: six 20 mm squares with 0.2 to 0.8 mm
spacing, each labelled. It's in the **Hatch test** section on the left (below *Speed & pen*) and
works without a file of your own:

1. Choose Hatch or Cross, the angle and “Connect lines”, then click **Load test strip**. It is loaded
   like a drawing – your file is set aside – and placed at the pen.
2. Move it with the mouse or under **Placement**, like any drawing, onto spare paper. Changing the
   settings updates it in place.
3. Plot it with **Plot**.
4. **Close test strip** brings your file back, where it was.

In a layer's Fill settings, **Load test** does the same with that layer's angle and options. Then
click the number of the square that looks right. Spacing a bit below the line width gives a solid
area; larger spacing gives visible lines or lighter tones.

The settings are stored per layer (pen colour or layer name), so the next file with the same
colour starts with them.

---

## Plot

1. Load an SVG (**Open file**, or drop the file on the preview). The layers (colors) appear on the right
   under **Layers**; you can toggle and reorder them. Next to each layer: the estimated plot time
   (top), the metres of line and the number of paths (pen lifts). While plotting, the current
   layer shows the time left and finished layers show “done”.
   **Sublayers:** with “Group layers by: Color” (or Automatic), each pen color lists the
   Illustrator layers it is made of. Each one can be unticked individually. Unticked sublayers
   disappear from the preview and are not plotted. If everything in a color is unticked, that color
   is skipped (no pen change).
   Showing or hiding a sublayer is instant; the plot order of the remaining lines stays the same.
   **While plotting**, the colour checkboxes only show or hide the colour in the preview – the
   running plot isn't changed, and everything is shown again when it ends. Sublayers are locked then.
2. Under **Placement**, set position and size (X/Y, Width/Height, Scale, Rotation); **Center**, **Fit**
   and **100 %** help with alignment.
   **Reference point (the 3×3 grid next to X/Y):** sets which corner or center of the design X and Y
   refer to (red square in the preview). Example: choose the center and enter X 210 / Y 148.5 to put
   the design exactly in the middle of an A3 landscape sheet. When you change scale, width, height or
   rotation, the reference point stays put.
3. **Trace frame:** the raised pen traces the outline of the design so you can check its position on the sheet.
4. **Plot.** Between layers the plotter stops for a pen change if “Pause between layers (pen change)” is on.

**Pen change:** the head moves to the origin with the pen raised, where you line up the new pen
(e.g. on a marked dot). During the change you may jog, raise/lower the pen, return to the origin
and set a new origin with **Set origin**. An origin that would push the plot outside the work area
is rejected. Then press **Continue – pen changed**. If you press **Stop** during the change, the
remembered position is the start of the next layer (e.g. layer 2, path 1).

| Function | Description |
|---|---|
| **Pause / Resume** | Stops and continues from the same point. The space bar works too. |
| **Stop** | Aborts. The plotter brakes, lifts the pen and stays where it is – on purpose, so you can see where it stopped and nothing moves while you fix the problem. Press the house to return to the origin. The origin is kept and the position is remembered for resuming. (**STOP** at the top right is the emergency stop.) “Return to origin at the end” only applies when a plot finishes normally. |
| **Plot in reverse** | Layers and lines from end to start, each line in the opposite direction. Handy if e.g. the ink ran out and you want to finish the rest from the back. |
| **Start from** | **Pick in preview**, then click a line. A red marker shows the spot. Lines already done are faded, the ones still to plot are solid. Layer and path can also be entered as numbers (**Layer**, **Path no.**); **Reset** starts from the beginning again. |
| **Resume after an abort** | **Show & resume here** sets the interrupted position (including direction) as the start point. Then start with **Plot**. Works even after restarting Nib. |

**When a plot ends** (or is stopped), a summary opens: plot time with the estimate from the start
in brackets, the length of line drawn, the number of lines (pen lifts), the time from start to end
including pen changes and pauses, and a table per pen (line length, lines, time). The time per pen
is measured when the plot pauses between layers. **Summary of the last plot** under *Plot* opens it
again.

### Settings per file

Nib remembers everything that belongs to a file: placement (position, size, rotation),
optimization and hatch settings, hidden sublayers, the order and ticks of the layers, the plot
direction, and which layers were plotted to the end. Load the same SVG again – after switching
the computer off, after other files, or a year later – and it all comes back. A box above the
layer list says so.

- **Half-finished drawings:** layers that were plotted to the end get a **✓** (hover it for the
  date). When the file is loaded again, they are unticked and the rest is ticked, so **Plot**
  carries on with the next colour. Put the sheet back and set the origin at the same corner as before.
- **Plotting it again** on a new sheet: **Plot everything again** in that box clears the ✓ marks
  and ticks all layers.
- A file that was **changed since** (e.g. exported again) is recognised by its name: its settings
  come back, the ✓ marks don't.
- Speed, pen heights and the machine settings are not per file – they stay as you last set them.
- An interrupted plot can still be resumed in the middle of a layer with **Show & resume here** (see above).

The settings are stored in `file_memory.json` next to `Nib.exe` (macOS: in
`~/Library/Application Support/Nib`), for up to 1000 files.

**Notifications:** with “Notify when done or at a pen change” (under *Layers*, on by default) Nib
shows a system notification and plays a short sound when the plot ends or the next pen is due –
handy when Nib is in the background or you're in another room.

---

## Using Nib from other devices
Nib can run on a computer next to the plotter (e.g. an old Mac Mini) while you use it from your PC
and check on the plot with your phone. This needs Nib from source, see the [README](README.md#running-from-source).

```
python server.py --set-password
python server.py --lan --no-browser
```

Then open `http://<name or IP of that computer>:8765` on the other device and sign in. A device
stays signed in for 90 days; setting a new password signs out all of them. The plot keeps running when you
close the page or switch your device off, and Nib doesn't exit by itself.

- **PC:** the normal interface. Drop files into the window as usual; they are sent to the computer
  Nib runs on.
- **Phone and tablet:** open on their own page (`/view`). **Plot** shows percentage, time left, current
  pen, pen changes and errors, with **Pause**, **Resume**, **Stop** and, at a pen change,
  **Continue – pen changed**. **Controls** has the pen position, the jog arrows and distance (or type your own), pen up/down, **Set origin**,
  **Unlock** and **Machine home**; they are locked while a plot is running. On tablets a link leads to the
  normal interface.
- If you open a file on one device, the others reload and show it too.

**Start with a Mac:** `bash autostart_mac.command` asks for a password for Nib, then for the Mac password,
and sets Nib up to start with the Mac, even if nobody logs in. `bash autostart_mac.command remove`
undoes that. Messages go to `~/Library/Logs/Nib.log`.

**Away from home:** use your router's VPN (e.g. WireGuard on a FRITZ!Box). **Never forward a port to
Nib:** the connection isn't encrypted. Nib refuses requests from public IPv4 addresses for that reason.

---

## Safe operation

- **Always switch on in the corner** (carriage against both stops). Otherwise the limits are wrong.
- **Don't move the carriage by hand** while the plotter is on, or between switching off and on, without pushing it back into the corner afterwards.
- **After a stop in mid-move or after hitting a stop:** switch off, push the carriage into the corner, switch on again.
- **Lost steps:** at very high speed (especially travel at maximum) the heavy Y carriage can lose steps. The position is then wrong and it can hit the end despite the limits. Reduce the travel speed a little.
- **Close the UUNA software first.** Only one program can use the plotter's port at a time.
- Choose **SIMULATOR** as the port to try things out without a plotter.
