#!/bin/sh
# Linux: adds the app to your applications menu. Run it from the folder you keep the app in.
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/gemini-video-summarizer.desktop" <<END
[Desktop Entry]
Type=Application
Name=Gemini Video Summarizer
Exec="$here/Gemini Video Summarizer"
Icon=$here/_internal/assets/app.png
Categories=AudioVideo;Utility;
Terminal=false
END
echo "Added to your applications menu."
