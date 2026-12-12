#!/bin/sh
# macOS and Linux, from source: sets up a private Python environment on the first run, then opens the app.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  python3 -c "import tkinter" 2>/dev/null || { echo "Python with Tk is needed. macOS: python.org installer or 'brew install python-tk'. Ubuntu: sudo apt install python3-tk python3-venv"; exit 1; }
  python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt || { rm -rf .venv; echo "Setup failed. Check your internet connection and run this again."; exit 1; }
fi
exec .venv/bin/python gemini_video_summarizer_gui.py
