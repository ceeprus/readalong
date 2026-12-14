# Removes Readalong's shortcuts and environment. Your audiobooks and their .srt files are not touched.
param([switch]$Yes)
$root = $PSScriptRoot
foreach ($dir in [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop")) {
    $lnk = Join-Path $dir "Readalong.lnk"
    if (Test-Path $lnk) { Remove-Item $lnk; Write-Host "Removed $lnk" }
}
$venv = Join-Path $root ".venv"
if (Test-Path $venv) { Remove-Item -Recurse -Force $venv; Write-Host "Removed $venv" }

$data = Join-Path $env:APPDATA "Readalong"
$model = Join-Path $env:USERPROFILE ".cache\huggingface\hub\models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"
if (-not $Yes) {
    if ((Read-Host "Also delete your library list and listening positions ($data)? [y/N]") -match '^[yY]') {
        Remove-Item -Recurse -Force $data -ErrorAction SilentlyContinue; Write-Host "Removed $data"
    }
    if ((Test-Path $model) -and (Read-Host "Also delete the downloaded speech model (1.6 GB)? [y/N]") -match '^[yY]') {
        Remove-Item -Recurse -Force $model; Write-Host "Removed the speech model"
    }
}
Write-Host "Readalong is removed. You can now delete this folder."
