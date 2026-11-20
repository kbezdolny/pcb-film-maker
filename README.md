# PCB Film

Desktop app that turns KiCad Gerbers (copper, mask, silk, Edge.Cuts, drills) into a **1:1 millimetre** UV film: preview, print, and export from one window.

Scale is never “fit to page”. Paper can be A6 / A5 / A4 / A3 / Letter / Legal / Tabloid or a custom size. Lengths can be shown in mm or inches; the film stays 1:1 mm. Tabloid with Landscape is the Ledger sheet.

## Run

```text
cd pcb-stencil-maker
python -m pip install -e ".[dev]"
python -m pcb_film
```

## Windows executable

One portable file, `dist/PCB-Film.exe`. It does not need Python installed.

```text
powershell -ExecutionPolicy Bypass -File packaging/windows/build.ps1
```

## Use

The app opens on a start page: **New**, **Open**, and the projects last opened or saved here.

1. **Add files** — drop Gerber and drill files on the window. The usual suffixes are `.gbr`, `.gtl`, `.gbl`, `.gts`, `.gbs`, `.gto`, `.gbo`, `.gtp`, `.gbp`, `.gko`, `.gm1`, `.ger`, `.drl`, `.xln`, and `.exc`. Dropped together, they become one stack. Drop them on a stack in the file list to add them there. On the paper, the new stack sits at the cursor. A `.pcbf` file opens as a project. Layers that share Gerber coordinates stay aligned.
2. **New stack** — another board on the same sheet.
3. Click a file in the list to edit **visible** / **invert**. Placement (X/Y, rotation, mirror, frame, crop marks) is on that file’s stack. Hover just outside a selected corner and drag to turn the stack. Several selected stacks turn together about their shared center. Shift snaps that turn to 15°.
4. Drag a stack on the sheet. Sides and centers snap to other stacks and to the sheet. The rulers are for looking only; they are not printed. The wheel zooms the view only (print scale stays 1:1 mm).
5. **File → Save** writes the sheet as a `.pcbf` project, and the file keeps a copy of each Gerber and drill. **File → New** opens another sheet in a tab. **File → Open** adds a project, or switches to the tab that already has it. You can also pass a path when you start the app.
6. **Export** (Ctrl+E) opens a dialog for PDF, PNG, JPEG, or SVG. The left side shows the file those choices would write. Whole paper is the sheet, and a board that hangs off it is a red outline in that preview and is left out of the file. Leaving whole paper off writes the drawing only, at 1:1 mm, for a CAD file. PNG and JPEG can be 300, 600, or 1200 DPI. One file per stack writes each board on its own, hides the File row, and the preview steps through those files. **Print** (Ctrl+P) prints the sheet. If the driver offers “Fit to page”, leave it off.
