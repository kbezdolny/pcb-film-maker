# Build one portable PCB-Film.exe. Run from any directory.
param(
    [string]$OutputName = "PCB-Film.exe",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

if ($SkipTests) {
    python -m pip install -e ".[package]"
} else {
    python -m pip install -e ".[dev,package]"
    python -m pytest
}

python -m PyInstaller --noconfirm --clean (Join-Path $Root "packaging\windows\pcb-film.spec")

$built = Join-Path $Root "dist\PCB-Film.exe"
if (-not (Test-Path $built)) {
    throw "PyInstaller did not write $built"
}

$dest = Join-Path $Root "dist\$OutputName"
if ($dest -ne $built) {
    Move-Item -Force $built $dest
}

$proc = Start-Process -FilePath $dest -ArgumentList "--self-check" -PassThru
if (-not $proc.WaitForExit(300000)) {
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    throw "PCB-Film.exe did not finish --self-check within 5 minutes."
}
if ($proc.ExitCode -ne 0) {
    throw "PCB-Film.exe --self-check exited with code $($proc.ExitCode)."
}

Write-Host "Built $dest"
