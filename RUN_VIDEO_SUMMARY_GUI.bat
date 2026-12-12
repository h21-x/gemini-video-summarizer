@echo off
cd /d "%~dp0"
pythonw "%~dp0gemini_video_summarizer_gui.py" 2>nul
if errorlevel 1 py "%~dp0gemini_video_summarizer_gui.py"
