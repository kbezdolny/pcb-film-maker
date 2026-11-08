# PCB Film

Desktop app that turns KiCad Gerbers (copper, mask, silk, Edge.Cuts, drills) into a **1:1 millimetre** UV film: preview, print, and PDF in one window.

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

1. **Add files** — drop any mix of `.gbr` / `.drl` into the selected stack. Layers that share Gerber coordinates stay aligned.
2. **New stack** — another board on the same sheet.
3. Click a file in the explorer to edit **visible** / **invert**. Placement (X/Y, rotation, mirror, frame, crop marks) is on that file’s stack; the canvas highlights it on the paper.
4. Drag a stack on the sheet. Mouse wheel zooms the view only (print scale stays 1:1 mm).
5. **File → New** opens another sheet in a tab. **File → Save** writes the current sheet as a `.pcbf` project. **File → Open** adds that project as a tab, or switches to it when it is already open. The project keeps a copy of each Gerber and drill. You can also pass a path when you start the app.
6. **Export → Save PDF** or **Export → Print**. If the driver offers “Fit to page”, leave it off.
