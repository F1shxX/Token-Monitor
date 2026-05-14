$ErrorActionPreference = "Stop"

if (-not (Get-Command pyinstaller -ErrorAction SilentlyContinue)) {
    py -m pip install pyinstaller
}

pyinstaller `
    --noconfirm `
    --onefile `
    --windowed `
    --name TokenMonitor `
    --add-data "endpoints.json;." `
    token_monitor.py

Write-Host "Build complete: dist\TokenMonitor.exe"
