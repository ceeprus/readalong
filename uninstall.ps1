# Removes Readalong's shortcuts and environment. Your audiobooks and their .srt files are not touched.
param([switch]$Yes)
$root = $PSScriptRoot
$ok = $true

foreach ($dir in [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop")) {
    $lnk = Join-Path $dir "Readalong.lnk"
    if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk; Write-Host "Removed $lnk" }
}

$venv = Join-Path $root ".venv"
if (Test-Path -LiteralPath $venv) {
    try {
        Remove-Item -LiteralPath $venv -Recurse -Force -ErrorAction Stop
        Write-Host "Removed $venv"
    } catch {
        Write-Warning "Could not remove $venv. Close Readalong first (check the taskbar), then run uninstall.bat again."
        $ok = $false
    }
}

$data = Join-Path $env:APPDATA "Readalong"
# The model lives in the Hugging Face cache, which can be moved with HF_HUB_CACHE or HF_HOME.
$hub = if ($env:HF_HUB_CACHE) { $env:HF_HUB_CACHE } elseif ($env:HF_HOME) { Join-Path $env:HF_HOME "hub" } else { Join-Path $env:USERPROFILE ".cache\huggingface\hub" }
$model = Join-Path $hub "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"
if (-not $Yes) {
    if ((Test-Path -LiteralPath $data) -and (Read-Host "Also delete your library list and listening positions ($data)? [y/N]") -match '^[yY]') {
        Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue; Write-Host "Removed $data"
    }
    if ((Test-Path -LiteralPath $model) -and (Read-Host "Also delete the downloaded speech model (1.6 GB)? [y/N]") -match '^[yY]') {
        Remove-Item -LiteralPath $model -Recurse -Force; Write-Host "Removed the speech model"
    }
}

if ($ok) {
    Write-Host "Readalong is removed. You can now delete this folder."
} else {
    exit 1
}
