@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "%~dp0gemini_video_summarizer_gui.py"
) else (
  start "" pythonw "%~dp0gemini_video_summarizer_gui.py" || py "%~dp0gemini_video_summarizer_gui.py"
)
