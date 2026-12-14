# Readalong installer. Run through install.bat, or: powershell -ExecutionPolicy Bypass -File install.ps1
#   -Yes          answer yes to every question
#   -NoShortcuts  skip the Start menu and desktop shortcuts
#   -NoDesktop    Start menu shortcut only
#   -Repair       reinstall every package from scratch (use when the GPU libraries are damaged)
param([switch]$Yes, [switch]$NoShortcuts, [switch]$NoDesktop, [switch]$Repair)
$ErrorActionPreference = "Continue"  # native tools write warnings to stderr; failures are checked by exit code
$root = $PSScriptRoot
$venv = Join-Path $root ".venv"

function Step($msg) { Write-Host "`n> $msg" -ForegroundColor Cyan }
function Ask($q) { if ($Yes) { return $true }; (Read-Host "$q [Y/n]") -notmatch '^[nN]' }

# 1. A 64-bit Python the speech library supports (3.10 to 3.12; 3.13+ has no GPU wheels yet)
Step "Looking for 64-bit Python 3.10-3.12"
function Find-Python {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) { return $null }
    foreach ($v in "3.12", "3.11", "3.10") {
        # "-3.11-64" makes the launcher pick the 64-bit build; there are no 32-bit speech wheels
        $exe = cmd /c "py -$v-64 -c ""import sys; print(sys.executable)"" 2>nul"
        if ($LASTEXITCODE -eq 0 -and $exe) { return "$exe".Trim() }
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host "64-bit Python 3.11 is needed and was not found."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is not available. Install Python 3.11 (64-bit) from python.org, then run this again."
    }
    if (-not (Ask "Install Python 3.11 with winget now?")) { throw "Install Python 3.11 (64-bit) from python.org, then run this again." }
    winget install --id Python.Python.3.11 -e --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE) { throw "winget could not install Python (code $LASTEXITCODE). Install Python 3.11 (64-bit) from python.org, then run this again." }
    $py = Find-Python
    if (-not $py) { throw "Python installed, but this window can't see it yet. Close it and run install.bat again." }
}
Write-Host "Using $py"

# 2. Private environment next to the app, so nothing touches the system Python
$pipQuiet = @()
$force = @()
if ($Repair) { $force = @("--force-reinstall") }
if (Test-Path -LiteralPath (Join-Path $venv "Scripts\python.exe")) {
    Step "Updating the existing environment"
    if (-not $Repair) { $pipQuiet = @("-q") }  # only changes are worth showing on an update
} else {
    Step "Creating the environment (.venv)"
    & $py -m venv $venv
    if ($LASTEXITCODE) { throw "Could not create the environment." }
}
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --disable-pip-version-check -q --upgrade pip
Step "Installing the speech engine and window (about 300 MB)"
& $vpy -m pip install --disable-pip-version-check -r (Join-Path $root "requirements.txt") @pipQuiet @force
if ($LASTEXITCODE) { throw "Package install failed. Check the internet connection and run again." }

# 3. NVIDIA GPU libraries, only when an NVIDIA card is present
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Step "NVIDIA card found: installing GPU libraries (about 1 GB)"
    & $vpy -m pip install --disable-pip-version-check -r (Join-Path $root "requirements-gpu.txt") @pipQuiet @force
    if ($LASTEXITCODE) { Write-Warning "GPU libraries failed; Readalong will use the CPU (slower)." }
} else {
    Write-Host "No NVIDIA card: transcription will run on the CPU (slower, still works)."
}

# 4. Check before making shortcuts, so a broken install never gets a Start menu entry
Step "Checking the install"
& $vpy -c "import faster_whisper, webview, bottle; print('All packages load.')"
if ($LASTEXITCODE) { throw "The packages did not load. Run install.bat -Repair." }

# 5. Shortcuts
if (-not $NoShortcuts) {
    Step "Creating shortcuts"
    $shell = New-Object -ComObject WScript.Shell
    $targets = @([Environment]::GetFolderPath("Programs"))
    if (-not $NoDesktop -and (Ask "Also put a shortcut on the desktop?")) { $targets += [Environment]::GetFolderPath("Desktop") }
    foreach ($dir in $targets) {
        $lnk = $shell.CreateShortcut((Join-Path $dir "Readalong.lnk"))
        $lnk.TargetPath = Join-Path $venv "Scripts\pythonw.exe"
        $lnk.Arguments = '"' + (Join-Path $root "app\main.py") + '"'
        $lnk.WorkingDirectory = $root
        $lnk.IconLocation = Join-Path $root "app\web\icon.ico"
        $lnk.Description = "Listen to audiobooks with the text"
        $lnk.Save()
        # same app id as the running window, so the taskbar shows Readalong's icon and pins correctly
        & (Join-Path $root "set-appid.ps1") -Shortcut (Join-Path $dir "Readalong.lnk")
        Write-Host "  $dir\Readalong.lnk"
    }
}

Write-Host "`nDone. Open Readalong from the Start menu." -ForegroundColor Green
Write-Host "The first transcription downloads the speech model once (about 1.6 GB)."
