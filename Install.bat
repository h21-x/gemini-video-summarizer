@echo off
rem One-step setup: a private Python environment inside this folder, the three packages, and shortcuts.
cd /d "%~dp0"
set "PY="
py -3 -c "import tkinter" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import tkinter" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python is not installed. Installing it now with Windows' own installer, winget...
  winget install -e --id Python.Python.3.13 --scope user
  echo.
  echo When it has finished, close this window and double-click Install.bat again.
  pause
  exit /b 1
)
echo Setting up. This needs the internet and takes a minute or two...
%PY% -m venv .venv || goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto failed
call "%~dp0Make shortcuts.bat" quiet
where ffmpeg >nul 2>nul || echo Optional, only for videos over 3 hours: winget install ffmpeg
echo.
echo Done. Open "Gemini Video Summarizer" from your Desktop, then click "API keys..." to add your key.
pause
exit /b 0
:failed
echo.
echo Setup did not finish. Check your internet connection and run Install.bat again.
pause
exit /b 1
