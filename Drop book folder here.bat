@echo off
rem Drag an audiobook folder (or audio files) onto this file to make .srt subtitles.
if "%~1"=="" (
  echo Drag an audiobook folder or audio files onto this file.
  pause
  exit /b
)
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Readalong is not installed yet. Run install.bat first.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0make_subs.py" %*
if errorlevel 1 (
  echo.
  echo Something failed, see the messages above.
) else (
  echo.
  echo Done. The .srt files are next to the audio files.
)
pause
