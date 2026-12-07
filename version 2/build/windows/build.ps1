# Windows build helper for Memory Calendar.
#
# Usage (from this folder):
#   .\build.ps1                 # one-folder build
#   .\build.ps1 -OneFile        # single executable
#   .\build.ps1 -Clean          # wipe build/ and dist/ first
#   .\build.ps1 -SkipDeps       # assume dependencies are installed
#
# The project itself lives in ..\..\github. This script never edits sources.

[CmdletBinding()]
param(
    [switch]$OneFile,
    [switch]$Clean,
    [switch]$SkipDeps,
    [string]$Name = "MemoryCalendar"
)

$ErrorActionPreference = "Stop"

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Resolve-Path (Join-Path $Here "..\..\github") -ErrorAction SilentlyContinue
if (-not $Root) {
    throw "Project folder not found: expected '..\..\github' next to build\windows."
}
$Root = $Root.Path

if (-not (Test-Path (Join-Path $Root "Memory_Calendar.py"))) {
    throw "Memory_Calendar.py not found in $Root - is the github folder complete?"
}

$Py = Get-Command py -ErrorAction SilentlyContinue
if (-not $Py) {
    $Py = Get-Command python -ErrorAction SilentlyContinue
}
if (-not $Py) {
    throw "Python not found. Install Python 3.9+ and make 'py' or 'python' available."
}

Write-Host "Project: $Root"
Write-Host "Python : $($Py.Source)"

if (-not $SkipDeps) {
    Write-Host "Installing dependencies (PySide6, Pillow, opencv-python, pillow-heif, pyinstaller)..."
    & $Py.Source -m pip install --upgrade PySide6 Pillow opencv-python pillow-heif pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "pip install failed with code $LASTEXITCODE" }
}

$Args = @("tools/build_exe.py", "--name", $Name)
if ($OneFile) { $Args += "--onefile" }
if ($Clean) { $Args += "--clean" }

Push-Location $Root
try {
    Write-Host "Running: $($Py.Source) $($Args -join ' ')"
    & $Py.Source @Args
    if ($LASTEXITCODE -ne 0) { throw "build_exe.py failed with code $LASTEXITCODE" }
}
finally {
    Pop-Location
}

if ($OneFile) {
    $Out = Join-Path $Root "dist\$Name.exe"
} else {
    $Out = Join-Path $Root "dist\$Name\$Name.exe"
}

if (Test-Path $Out) {
    $SizeMb = [math]::Round((Get-Item $Out).Length / 1MB, 1)
    Write-Host ""
    Write-Host "Built: $Out ($SizeMb MB)"
    Write-Host "Smoke check (isolated profile):"
    Write-Host "  `$env:LOCALAPPDATA = `"`$env:TEMP\mc_release_check`"; & '$Out'"
} else {
    Write-Warning "Build finished but $Out was not found. Check the PyInstaller output above."
}
