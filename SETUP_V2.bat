@echo off
cd /d "%~dp0"
py -m pip install -U google-genai yt-dlp tzdata
echo.
echo yt-dlp lets you summarize links from sites other than YouTube
echo (Vimeo, X/Twitter, TikTok, Instagram, direct video links, etc.)
echo by downloading the video first. Plain YouTube links, including
echo Shorts and playlists/channels, work directly without downloading
echo (unless the video is long enough to need splitting - see below).
echo.
echo For videos longer than ~3 hours, the script splits them into parts
echo at natural pauses in the audio. That needs ffmpeg, which pip can't
echo install for you. If you plan to summarize very long videos, install
echo it with: winget install ffmpeg
echo (or download from ffmpeg.org and add it to PATH). Everything else
echo works fine without it.
echo.
echo The GUI (RUN_VIDEO_SUMMARY_GUI.bat) uses tkinter, which ships with
echo the standard python.org Windows installer - nothing extra to install.
echo.
echo If you use multiple GEMINI_API_KEY_N keys, tzdata (installed above)
echo lets the script track Google's free-tier daily quota reset correctly
echo (midnight Pacific time) instead of approximating with local midnight.
echo.
echo Create your Gemini API key in Google AI Studio, then run:
echo setx GEMINI_API_KEY "YOUR_API_KEY"
echo Close and reopen the terminal afterward.
pause
