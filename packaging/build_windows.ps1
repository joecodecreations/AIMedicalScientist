$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

.\.venv\Scripts\pip.exe install -q -e ".[desktop]"
.\.venv\Scripts\python.exe packaging\make_icons.py
.\.venv\Scripts\pyinstaller.exe packaging\aims.spec --noconfirm --clean

$ExePath = "dist\AIMS\AIMS.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found at $ExePath"
}

$ZipPath = "dist\AIMS-windows-x64.zip"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
Compress-Archive -Path "dist\AIMS" -DestinationPath $ZipPath -Force

Write-Host ""
Write-Host "Built: $ExePath"
Write-Host "Archive: $ZipPath"
Write-Host ""
Write-Host "Note: This Windows build is unsigned (SmartScreen may prompt on first launch)."
Write-Host "Note: Microsoft Edge WebView2 Runtime is required (preinstalled on Windows 11)."
