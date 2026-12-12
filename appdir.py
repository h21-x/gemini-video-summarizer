"""Where things live, and the few actions that differ between Windows, macOS and Linux.

APP_DIR  your files: config.json, summaries/, HISTORY.md
RES_DIR  the program's files: templates/, assets/
On Windows, and when run from source, both are the program's own folder. A packaged macOS or Linux app cannot rely on
writing next to itself, so your files go to ~/GeminiVideoSummarizer."""
import locale
import os
import subprocess
import sys
from datetime import datetime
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


def _moment(value):
    """A datetime in this computer's time zone, from a datetime, a file time or an ISO text."""
    if isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value)
    elif isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone()


def _windows_format(function: str, flags: int, moment) -> str:
    """Date or time written the way this user set it in Windows (Settings > Time & language)."""
    import ctypes
    fields = (moment.year, moment.month, 0, moment.day, moment.hour, moment.minute, moment.second, 0)
    system_time = (ctypes.c_ushort * 8)(*fields)
    out = ctypes.create_unicode_buffer(80)
    call = getattr(ctypes.windll.kernel32, function)
    extra = (None,) if function == "GetDateFormatEx" else ()
    if not call(None, flags, system_time, None, out, len(out), *extra):
        raise OSError(function + " failed")
    return out.value


def local_date(value) -> str:
    moment = _moment(value)
    if WINDOWS:
        return _windows_format("GetDateFormatEx", 1, moment)  # DATE_SHORTDATE
    return moment.strftime("%x")


def local_clock(value) -> str:
    moment = _moment(value)
    if WINDOWS:
        return _windows_format("GetTimeFormatEx", 2, moment)  # TIME_NOSECONDS
    return moment.strftime("%X")


def local_time(value) -> str:
    """Date and time as this computer shows them; text that is not a time comes back unchanged."""
    try:
        return f"{local_date(value)} {local_clock(value)}"
    except (ValueError, OverflowError, OSError):
        return str(value)


if not WINDOWS:
    try:
        locale.setlocale(locale.LC_TIME, "")  # use the user's date and time format, not the built-in English one
    except locale.Error:
        pass
