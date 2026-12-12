# PCB Film

PCB Film turns Gerber and Excellon files into a UV photoresist film. Copper (and the other plotted layers) is printed in black ink on transparent paper, so ultraviolet light is blocked where the copper should remain.

**One millimetre on the page is one millimetre on the board.** The on-screen zoom is only for looking. It never changes the print or the export. Preview, print, and PDF all go through the same painter, so a clearance that is clear on screen stays clear on the page.

![Four boards on one sheet. The file list is on the left, the inspector is on the right, and the toolbar says the scale is locked at 1:1 mm.](docs/1.jpg)

## Get it running

Python 3.11 or newer. The window is PySide6. Gerber and drill files are read with [gerbonara](https://github.com/jaseg/gerbonara).

```text
cd pcb-stencil-maker
python -m pip install -e ".[dev]"
pcb-film
```

`python -m pcb_film` does the same thing. Pass one project path to open it:

```text
pcb-film path\to\sheet.pcbf
```

### Windows executable

`packaging/windows/build.ps1` builds one portable `dist/PCB-Film.exe`. It bundles Python, Qt, and gerbonara, and it does not need Python on the machine that runs it. The script installs the package extra, runs the tests, builds with PyInstaller, and checks that the executable starts.

```text
powershell -ExecutionPolicy Bypass -File packaging/windows/build.ps1
```

`-SkipTests` skips pytest. Pushing a `v1.2.3` tag runs that build in GitHub Actions and attaches `PCB-Film-v1.2.3-win-x64.exe` to a draft release. The executable is Windows x64.

### Tests

```text
python -m pytest
```

## Make a film

The app opens on a start page: **Welcome to PCB Film Maker**, then **New**, **Open**, and the ten projects last opened or saved here. A path that has gone missing stays on that list and is marked missing. A cross on a row removes that project from the list.

![The start page, with New, Open, and the projects last opened or saved.](docs/4.jpg)

1. **Add the manufacturing files.** Drop Gerber and drill files on the window, or add them from a stack’s menu. Dropped together, they become one stack. Drop them on a stack or a file in the list and they are added to that stack. Drop them on the paper and the new stack’s top-left sits at the cursor. Usual suffixes: `.gbr`, `.gtl`, `.gbl`, `.gts`, `.gbs`, `.gto`, `.gbo`, `.gtp`, `.gbp`, `.gko`, `.gm1`, `.gml`, `.dim`, `.mil`, `.cmp`, `.sol`, `.sld`, `.stc`, `.sts`, `.plc`, `.pls`, `.crc`, `.crs`, `.ger`, `.drl`, `.xln`, `.exc`. An unknown name still loads. It is labelled Unknown.
2. **Check the stack.** Files in a stack stay aligned by the coordinates already in the Gerber or drill file. You do not line them up by hand. **New stack** starts another board on the same sheet. Front and back are two stacks, not a special two-page mode.
3. **Set the ink.** The top of the file list is painted first. The bottom file is painted last and covers what is under it. A drill file loads inverted, so the hits are clear holes when that file sits above the copper. Move it under the copper and the copper covers the holes.
4. **Place the boards.** Drag a stack on the sheet. Sides and centers snap to other visible stacks and to the sheet. **Tools → Array** copies the selection into a grid.
5. **Choose the paper.** The toolbar under the tabs is the preset, the unit, the width and height, landscape, and **Scale locked 1:1 mm**. The millimetre/inch box only changes what you type and what the rulers show. The film stays in millimetres.
6. **Save.** **File → Save** writes a `.pcbf` project. The first save asks for a name and a place. The file keeps a copy of each Gerber and drill, so the sheet still opens after the export folder is gone.
7. **Export or print.** **Export** (Ctrl+E) writes PDF, PNG, JPEG, or SVG. **Print** (Ctrl+P) prints the whole sheet. If the driver offers “Fit to page”, leave it off.

A `.pcbf` file dropped on the window follows Open. A drop that mixes a project with Gerber files is refused. Folders and zip files are skipped.

## How a sheet is put together

```text
files (.gbr, .drl, …)
        │
        ▼
one layer per file (role, ink, visible, invert)
        │
        ▼
stack  →  layers that share Gerber coordinates, plus placement
        │
        ▼
sheet  →  A6 / A5 / A4 / A3 / Letter / Legal / Tabloid, or a custom size
        │
        ▼
.pcbf  →  the paper, the stacks, and a copy of each Gerber and drill
```

A **stack** is one board. Mirror, rotation, and the frame belong to the stack, so the layers stay registered. Invert belongs to the file.

Edge.Cuts, when present, is the crop. Every visible layer of that stack is clipped to the outline. Without Edge.Cuts, the crop is the bounding box of the visible layers. A hidden stack or file is left off the sheet.

Roles are guessed from the file name (`F_Cu`, `Edge_Cuts`, `PTH.drl`, `.gtl`, and so on).

## What changes the ink

Black is the ink that blocks ultraviolet light. The white inside a pour is a clearance, and an inverted drill above the copper leaves a clear hole. The frame and the crop marks sit outside the artwork. The name is drawn above the board.

![Copper Top, zoomed in. Clearances stay white, the drill hits are clear holes, and the frame, crop marks, and name sit outside the copper.](docs/2.jpg)

| Control | Effect |
| --- | --- |
| **Visible** | Leaves that file, or the whole stack, out of the paint. The file stays in the list. |
| **Invert black / white** | Swaps that file’s black and white. A drill layer does not flood the page: only the hits flip. Drill files start inverted. Uncheck it and the same hits are solid black. |
| **Invert files** | Flips Invert on every file in the selected stacks, including a hidden file and a drill. One undo puts that click back. |
| **Frame** | A stroke just outside the artwork, so a thick frame does not cover copper. Width is 0.05 mm to 5 mm. Rectangle follows the crop box. Outline follows the first Edge.Cuts layer, hidden or not. A new stack starts as Outline. With no closed outline, the sheet draws the rectangle. |
| **Crop marks** | Ticks outside the corners. |
| **Show name on film** | Draws the stack name above the board, inset 1.5 mm from each side. Mirror flips the copper, not the title. The name in the file list stays either way. |

## Moving boards

Click a stack on the paper or in the file list to select it. Ctrl+click adds or removes it. Shift+click on the paper adds it. Shift+click in the list selects the range. Drag on empty paper draws a box around the stacks inside it. A hidden stack is left out of the box.

Drag a selected stack and every selected stack moves by the same amount. While the drag runs, the group’s outer sides and centers snap to other visible stacks and to the sheet. A gap also snaps to a gap already used on that row or column. Hold Ctrl and the drag does not snap. Hold Shift and the drag stays on one line, horizontal or vertical.

Hover just outside a corner of a selected stack and drag to turn the selection about the middle of the boards. The angle is free. Shift snaps the grabbed stack to the nearest multiple of 15°, and the others take that same change.

Arrow keys move the selection by a coarse distance. Shift with an arrow moves by a fine one. Both are in millimetres. The factory distances are 1 mm and 0.1 mm, and Settings can change them. The arrows stay exact: they do not snap.

**Pin** locks a stack's position and rotation. The button is on the right of that stack's row, opposite the eye. It is filled when the stack is pinned. The stack menu says Pin or Unpin, following the stack you right-clicked, and sets every selected stack. You can still select a pinned stack. Drag, the arrow keys, the corner turn, and the X, Y, and rotation boxes leave it where it is. In a mixed selection the free stacks still move and still snap. Copy, paste, duplicate, and Array leave the original pinned and start the new stacks unpinned.

**Tools → Array** (Ctrl+Shift+A) copies the visible selected boards into a grid of ordinary stacks. The dialog asks for columns, rows, and the horizontal and vertical gap. The sheet updates as those change. Columns and rows count the first cell, so 1 × 1 changes nothing and 3 × 2 adds five tiles. Both gaps start at 2 mm. The dialog stops at 100 cells. One undo removes the grid.

Copy, paste, and duplicate are on the stack menu and the usual chords. Paste keeps the gaps between the copied boards.

## The window

One window, a tab for each open sheet. Under the menu: the sheet tabs, then the paper toolbar, then the file list and the paper side by side. The inspector is the right sidebar.

| Pane | What it is for |
| --- | --- |
| Uploaded files | Stacks and their files. **New stack** is the only button. An eye on the left shows or hides a row. A pin on the right of a stack row locks that stack. Drag a file inside its stack to reorder it. Right-click a stack to pin it, add a file, hide it, invert its files, remove it, or copy, paste, duplicate, and array it. |
| Paper | The sheet. Rulers stay pinned to the top and left. Their zero is the sheet’s top-left, and a hairline follows the pointer. They are not printed or exported. The wheel zooms the view only. 100% is life size: one screen millimetre per sheet millimetre. The wheel stops at 3000%. The sheet starts fitted in the window. |
| Inspector | **File post-processing** is the selected file: name, role, path, and **Invert black / white**. **Stack placement** is the primary stack: name, visible, show name on film, mirror, rotation, X/Y, frame, shape, crop marks, then **Invert files**. With several stacks selected, X, Y, and rotation shift the ones that are not pinned. When the primary stack is pinned, those three boxes ignore edits. |

The stack you clicked last is the primary. That is the one the inspector shows. A `*` on a tab means that sheet differs from its last save. Each sheet keeps its own zoom and pan. The millimetre/inch box is the window’s, and it stays when you change tabs.

**Settings** opens one dialog. Appearance is the theme and the colour around the sheet. Dark is the factory theme. The sheet stays white and the ink stays black, so the preview still matches print and PDF. Sheet holds the unit, the arrow distances, and saved paper sizes. Hotkeys is the chords. Theme, the margin colour, and the unit show on the window while the dialog is open. The distances, the hotkeys, and the paper presets change when you press OK.

## Paper

Presets are A6, A5, A4, A3, Letter, Legal, and Tabloid, portrait or landscape, then any paper presets you have saved, then a custom width and height. The width and height boxes stay locked while a preset is selected. Custom unlocks them. A saved preset is a portrait pair in millimetres, from 10 mm to 2000 mm, and Landscape swaps it the way it swaps A4. Tabloid turned landscape is the Ledger sheet, 17 × 11 in.

A project file does not store a preset’s name. The sheet is written as its real width and height, so an older build still opens it. On open, a rectangle that matches a preset selects that preset.

## Export and print

**File → Export** opens one dialog: the format (PDF, PNG, JPEG, or SVG), whole paper or the drawing only, one file or one file per stack, and, for PNG and JPEG, 300, 600, or 1200 DPI. The left of the dialog is a preview of the file those choices would write. It uses the same painter as the export. The picture is for looking. The file stays 1:1.

![The export dialog. PDF, whole paper, 600 DPI, with a preview of the sheet that will be written.](docs/3.jpg)

| Choice | What is written |
| --- | --- |
| Whole paper | The sheet rectangle, with no extra margin. PDF, PNG, and JPEG start here. |
| Drawing only | No paper fill and no paper edge. The origin is the top-left of the drawing, in millimetres, and the boards keep the gaps they have on the sheet. SVG starts here. |
| One file per stack | Always the drawing. The preview steps through the files. |
| PNG, whole paper | The page at the chosen DPI. The file stores that density. |
| PNG, drawing | Transparent. |
| JPEG, drawing | Flattened onto white. |
| SVG | The same painter, with the page or the drawing in millimetres. |

DPI does not change the picture in the preview. It changes the pixel size of a PNG or JPEG. A sheet that cannot be built at the chosen DPI is refused and no file is written.

A board whose outline crosses the sheet, or misses it, is left out of every export. The dialog warns before anything is written and lists those names. A board flush with the edge is on the sheet. A hidden stack stays out. A stack with nothing drawn is omitted quietly. Saving an export does not clear the unsaved mark.

Print is the whole sheet at 600 DPI. After printing, the app reminds you to leave the driver “Fit to page” option off.

## The project file

**File → Save** writes the current sheet as a `.pcbf` file. **Save As** writes a new file and the tab follows it. Save PDF and Print do not clear the unsaved mark.

The file is not a zip. It starts with the four bytes `PCBF`, a format version, then a JSON description of the paper and the stacks, then the original Gerber and drill bytes. This app reads version 1. A newer version, a cut-off file, or a layer that does not parse is refused, and the sheet already on screen stays as it is.

The copy is taken when the file is added. A later save does not read that path again. A newer KiCad export does not flow in by itself. Remove the layer and add the new file. That puts the file at the end of the stack and sets visibility and invert back to the defaults.

The inspector shows the full path of a file added in this session. After the sheet is opened from a project it shows the file name, because the project does not keep the original folder.

Undo or redo back to the saved sheet clears the unsaved mark. One more step away from that sheet sets the mark again. Explorer does not open a `.pcbf` file on double-click.

## Shortcuts

These are the factory Windows chords. Settings can change either chord or clear it. A chord another command already has is refused.

| Keys | Action |
| --- | --- |
| Ctrl+N | New sheet |
| Ctrl+O | Open a `.pcbf` project |
| Ctrl+S | Save. The first save asks where |
| Ctrl+Shift+S | Save as a new file, and switch the tab to it |
| Ctrl+E | Export |
| Ctrl+P | Print |
| Ctrl+Shift+A | Array |
| Ctrl+W, Ctrl+F4 | Close the current sheet |
| Ctrl+Tab / Ctrl+Shift+Tab | Next / previous sheet |
| Ctrl+Z, Alt+Backspace | Undo |
| Ctrl+Y, Ctrl+Shift+Z | Redo |
| Ctrl+A | Select every stack |
| Ctrl+C, Ctrl+Insert | Copy the selected stacks |
| Ctrl+V, Shift+Insert | Paste |
| Delete | Remove the selected stacks |
| Escape | Clear the selection |
| Arrows | Move by 1 mm. Up is toward the top of the sheet |
| Shift+arrows | Move by 0.1 mm |

Copy, paste, undo, and the arrows act on the selected stacks, not on one file in the list. A name box keeps Ctrl+C, Ctrl+V, Ctrl+A, and Ctrl+Z for its own text. A number box keeps the arrow keys, so they change the number instead of sliding the board.

## Things that spoil a film

- **Fit to page.** The driver scales the page to the printable area and the board is no longer 1:1. Leave it off.
- **Zoom, or the millimetre/inch box.** Both are for looking and for typing sizes. Neither changes the file.
- **Drill order.** Hits are painted like any other layer. Above the copper, an inverted drill punches clear holes. Under the copper, the copper covers them.
- **A board off the sheet.** If the outline crosses the paper or misses it, that board is left out of PDF, PNG, JPEG, SVG, and the export preview lists it. Crop marks, the frame, and the name may still hang off a drawing-only file.
- **A new Gerber in an old project.** The project stores the bytes from when you added the file. Remove the layer and add the new export.
- **Layer order.** The bottom of the list covers the top. Reorder a file by dragging it inside its stack.
