"""Where things live, and the few actions that differ between Windows, macOS and Linux.

APP_DIR  your files: config.json, summaries/, HISTORY.md
RES_DIR  the program's files: templates/, assets/
On Windows, and when run from source, both are the program's own folder. A packaged macOS or Linux app cannot rely on
writing next to itself, so your files go to ~/GeminiVideoSummarizer."""
import os
import subprocess
import sys
from pathlib import Path

WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
_FROZEN = getattr(sys, "frozen", False)

APP_DIR = RES_DIR = Path(sys.executable if _FROZEN else __file__).resolve().parent
if _FROZEN and not WINDOWS:
    RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
    APP_DIR = Path.home() / "GeminiVideoSummarizer"
    APP_DIR.mkdir(exist_ok=True)

MONO = "Consolas" if WINDOWS else "Menlo" if MAC else "DejaVu Sans Mono"


def data_home() -> Path:
    """Per-user folder for the cache, the library index and saved keys."""
    if WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    elif MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "GeminiVideoSummarizer"


def open_path(path):
    """Opens a file or folder the way a double-click would."""
    if WINDOWS:
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if MAC else "xdg-open", str(path)])


def reveal(path):
    """Opens the folder holding a file, with the file highlighted where the system can do that."""
    if WINDOWS:
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif MAC:
        subprocess.Popen(["open", "-R", str(path)])
    else:
        open_path(Path(path).parent)
