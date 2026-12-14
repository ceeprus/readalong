@echo off
rem Drag an audiobook folder (or audio files) onto this file to make .srt subtitles.
if "%~1"=="" (
  echo Drag an audiobook folder or audio files onto this file.
  pause
  exit /b
)
"%~dp0.venv\Scripts\python.exe" "%~dp0make_subs.py" %*
echo.
echo Done. Play with: mpv --force-window=yes "folder"
pause
