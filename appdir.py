"""The folder the program lives in: next to the .exe when packaged, else next to the source files.
config.json, templates/, summaries/ and HISTORY.md are kept there."""
import sys
from pathlib import Path

APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
