"""Colour choices for the window. All keep the same classic look; only the shades differ."""
import json
import tkinter as tk
from tkinter import ttk

from appdir import APP_DIR, MAC

#            window      text boxes  text       buttons pressed/selected
THEMES = {
    "Soft":    ("#d4d0c8", "#ece9e0", "#000000", "#e0dcd4", "#0a246a"),
    "Classic": ("#f0f0f0", "#ffffff", "#000000", "#f0f0f0", "#0078d7"),
    "Dark":    ("#2d2d30", "#1e1e1e", "#e4e4e4", "#3c3c40", "#3a5f9a"),
}
DEFAULT = "Soft"


def current() -> str:
    try:
        name = json.loads((APP_DIR / "config.json").read_text(encoding="utf-8")).get("theme")
    except (OSError, ValueError):
        name = None
    return name if name in THEMES else DEFAULT


def save(name: str):
    path = APP_DIR / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return  # never overwrite a config that could not be read
    data["theme"] = name
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def apply(window, name: str = None):
    bg, field, fg, btn, sel = THEMES[name or current()]
    style = ttk.Style(window)
    style.configure("Treeview", background=field, fieldbackground=field, foreground=fg)
    style.configure("Treeview.Heading", background=btn, foreground=fg)
    style.map("Treeview", background=[("selected", sel)], foreground=[("selected", "#ffffff")])

    def paint(w):
        kind = w.winfo_class()
        if kind in ("Tk", "Toplevel", "Frame"):
            w.configure(bg=bg)
        elif kind == "Label":
            link = w.cget("cursor") == "question_arrow"
            muted = str(w.cget("text")).startswith("Tip:")
            colour = ("#8ab4ff" if name_is_dark else "#0000cc") if link else ("#b0b0b0" if name_is_dark else "#444444") if muted else fg
            w.configure(bg=bg, fg=colour)
        elif kind in ("Button", "Menubutton") and MAC:
            w.configure(highlightbackground=bg)  # macOS draws its own buttons and ignores custom colours
        elif kind in ("Button", "Menubutton"):
            w.configure(bg=btn, fg=fg, activebackground=btn, activeforeground=fg, highlightbackground=bg)
        elif kind == "Checkbutton":
            w.configure(bg=bg, fg=fg, activebackground=bg, activeforeground=fg, selectcolor=field, highlightbackground=bg)
        elif kind in ("Entry", "Listbox", "Text"):
            w.configure(bg=field, fg=fg, selectbackground=sel, selectforeground="#ffffff", highlightbackground=bg)
            if kind != "Listbox":
                w.configure(insertbackground=fg)
            if kind == "Text":
                w.master.configure(bg=bg)
        elif kind == "Menu":
            w.configure(bg=field, fg=fg, activebackground=sel, activeforeground="#ffffff")
        elif kind == "Scrollbar":
            w.configure(bg=btn, troughcolor=bg, activebackground=btn, highlightbackground=bg)
        for child in w.winfo_children():
            if not (isinstance(child, tk.Toplevel) and kind == "Tk"):
                paint(child)

    name_is_dark = (name or current()) == "Dark"
    paint(window)
