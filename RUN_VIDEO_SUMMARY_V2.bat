@echo off
cd /d "%~dp0"
if "%~1"=="" (
  set "SRC="
  set /p SRC="Paste a video file path or a video URL (YouTube, Shorts, or other site): "
  if "%SRC%"=="" (echo Nothing entered.&pause&exit /b 1)
  py "%~dp0gemini_video_summarizer_v2.py" "%SRC%"
) else (
  py "%~dp0gemini_video_summarizer_v2.py" %*
)
if errorlevel 1 pause
