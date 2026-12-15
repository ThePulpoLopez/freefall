# Freefall for Windows: install the brain + tray app into .\.venv and add a
# Start Menu shortcut. Everything else stays inside this folder.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1            # install + shortcut
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Startup   # also start with Windows
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -NoShortcut
param(
    [switch]$Startup,
    [switch]$NoShortcut,
    [switch]$Dev
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Fail($msg) { Write-Host "error: $msg" -ForegroundColor Red; exit 1 }

if ($env:OS -ne "Windows_NT") { Fail "this script is for Windows. On macOS run: make app" }

# Python 3.11+: the py launcher first, then python on PATH.
function Get-PythonExe {
    foreach ($cand in @("py -3", "python")) {
        $exe, $arg = $cand.Split(" ", 2)
        try {
            $args2 = @(); if ($arg) { $args2 += $arg }
            $path = & $exe @args2 -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $path) { return $path.Trim() }
        } catch {}
    }
    # Just installed with winget and this terminal's PATH is older: look in the usual place.
    $found = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Where-Object { [int]($_.Directory.Name -replace '\D', '').Substring(1) -ge 11 } |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}
$python = Get-PythonExe
if (-not $python) {
    Fail "Python 3.11+ not found. Install it with: winget install Python.Python.3.12  (then open a new terminal)"
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv with $python"
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail "could not create .venv" }
}
$py = Join-Path $root ".venv\Scripts\python.exe"
$extras = if ($Dev) { "voice,dev" } else { "voice" }
# Local voice (Whisper) runs much faster on an NVIDIA GPU: add its CUDA libraries.
if (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -like "*NVIDIA*" }) { $extras += ",gpu" }
Write-Host "Installing freefall[$extras] (pinned dependencies)"
& $py -m pip install --quiet --disable-pip-version-check --upgrade pip
& $py -m pip install --quiet --disable-pip-version-check -e ".[$extras]"
if ($LASTEXITCODE -ne 0) { Fail "pip install failed" }

$tray = Join-Path $root ".venv\Scripts\freefall-tray.exe"
if (-not $NoShortcut) {
    $shell = New-Object -ComObject WScript.Shell
    $targets = @([Environment]::GetFolderPath("Programs"))
    if ($Startup) { $targets += [Environment]::GetFolderPath("Startup") }
    foreach ($dir in $targets) {
        $lnk = $shell.CreateShortcut((Join-Path $dir "Freefall.lnk"))
        $lnk.TargetPath = $tray
        $lnk.WorkingDirectory = $root
        $lnk.Description = "Freefall: voice and screen agent"
        $lnk.Save()
        Write-Host "Shortcut: $(Join-Path $dir 'Freefall.lnk')"
    }
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "  Tray app:  $tray   (or Start > Freefall)"
Write-Host "  Terminal:  .venv\Scripts\freefall doctor"
Write-Host "             .venv\Scripts\freefall run --provider fake:demo --text `"show me a dry run`""
