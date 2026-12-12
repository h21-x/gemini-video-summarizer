"""The extra windows: hover help, API keys, and the summary library. Plain classic Tk, like the main window."""
import os
import subprocess
import threading
import webbrowser
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

import gemini_video_summarizer_v2 as gvs
import housekeeping
import keystore
import themes
from appdir import APP_DIR, MONO, WINDOWS, open_path, reveal

KEYS_URL = "https://aistudio.google.com/apikey"
KEY_GUIDE = """How to get a key (one for each project)

1. Click "Open Google AI Studio" and sign in.
2. Click "Create API key".
3. Pick a project that has no key here yet, or create a new one.
4. Copy the key, paste it above and click "Add".

Why separate projects?
Free limits are counted per project, not per key.
Two keys from the same project share one limit.

Keep your key private. Anyone who has it can use your limit."""


class Tooltip:
    """Shows `text` in a small yellow box while the mouse rests on `widget`."""

    def __init__(self, widget, text: str, delay: int = 500):
        self.widget, self.text, self.delay = widget, text, delay
        self.job = self.tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _event=None):
        self.hide()
        self.job = self.widget.after(self.delay, self.show)

    def show(self):
        self.tip = tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=self.text, justify="left", bg="#ffffe1", relief="solid", bd=1, padx=8, pady=6).pack()
        tip.update_idletasks()
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        x = max(0, min(x, tip.winfo_screenwidth() - tip.winfo_reqwidth() - 8))
        if y + tip.winfo_reqheight() > tip.winfo_screenheight() - 40:
            y = self.widget.winfo_rooty() - tip.winfo_reqheight() - 4
        tip.wm_geometry(f"+{x}+{y}")

    def hide(self, _event=None):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


def button(parent, text: str, command, tip: str, **pack):
    b = tk.Button(parent, text=text, command=command)
    b.pack(**{"side": "left", "padx": (6, 0), **pack})
    Tooltip(b, tip)
    return b


class KeysWindow(tk.Toplevel):
    def __init__(self, master, cache_dir: Path):
        super().__init__(master)
        self.cache_dir = cache_dir
        self.title("Google AI API keys")
        self.geometry("560x380")
        self.transient(master)
        frm = tk.Frame(self, padx=10, pady=10)
        frm.pack(fill="both", expand=True)

        tk.Label(frm, text="Your keys:").pack(anchor="w")
        self.listbox = tk.Listbox(frm, height=9, font=(MONO, 9))
        self.listbox.pack(fill="both", expand=True, pady=(2, 8))

        tk.Label(frm, text="Add a key:").pack(anchor="w")
        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 6))
        self.entry = tk.Entry(row, show="•")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.add())
        self.show_var = tk.BooleanVar()
        tk.Checkbutton(row, text="Show", variable=self.show_var,
                       command=lambda: self.entry.config(show="" if self.show_var.get() else "•")).pack(side="left", padx=(6, 0))
        button(row, "Add", self.add, "Saves the key on this computer, for your user account only.")

        guide = tk.Label(frm, text="How do I get a key?  (hover here)", fg="#0000cc", cursor="question_arrow",
                         font=("TkDefaultFont", 9, "underline"))
        guide.pack(anchor="w", pady=(0, 8))
        Tooltip(guide, KEY_GUIDE, delay=100)

        row = tk.Frame(frm)
        row.pack(fill="x")
        button(row, "Open Google AI Studio", lambda: webbrowser.open(KEYS_URL), "Opens the API keys page in your browser.", padx=0)
        button(row, "Test all", self.test_all, "Checks that Google accepts each key. This does not use up your quota.")
        button(row, "Remove selected", self.remove, "Removes a key that was added in this window.")
        button(row, "Close", self.destroy, "Close this window.", side="right")
        self.results = {}
        self.refresh()
        themes.apply(self)

    def refresh(self):
        saved = keystore.saved_keys()
        self.keys = keystore.all_keys()
        self.listbox.delete(0, "end")
        ledger = None
        if self.keys:
            ledger = gvs.UsageLedger(self.cache_dir / "usage_ledger.json")
            ledger.set_keys(self.keys)
        for i, key in enumerate(self.keys):
            where = "added here" if key in saved and key not in keystore.env_keys() else "system setting"
            state = self.results.get(key) or ("Rejected by Google" if ledger.is_key_dead(i) else "")
            self.listbox.insert("end", f"{i + 1:>2}. {keystore.mask(key)}   {where:<16} {state}")
        if not self.keys:
            self.listbox.insert("end", "No keys yet. Add one below.")

    def add(self):
        error = keystore.add_key(self.entry.get())
        if error:
            messagebox.showwarning("API key", error, parent=self)
            return
        self.entry.delete(0, "end")
        self.refresh()

    def remove(self):
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self.keys):
            return
        key = self.keys[sel[0]]
        if key in keystore.env_keys():
            messagebox.showinfo("API key", "This key is an environment setting of your system, so it has to be removed there.\n"
                                           + ("Search Windows for \"environment variables\"." if WINDOWS else "Look in your shell profile."), parent=self)
            return
        if messagebox.askyesno("API key", f"Remove the key ending {key[-4:]}?", parent=self):
            keystore.remove_key(key)
            self.refresh()

    def test_all(self):
        keys = list(self.keys)
        self.results = {k: "Testing..." for k in keys}
        self.refresh()

        def work():
            for key in keys:
                try:
                    # Keep the client in a variable: a throw-away one is closed before the request is sent.
                    client = gvs.genai.Client(api_key=key)
                    next(iter(client.models.list()))
                    result = "Works"
                except Exception as e:
                    result = "Rejected by Google" if gvs.looks_like_permanent_error(e) else "Could not check"
                self.after(0, self._set_result, key, result)

        threading.Thread(target=work, daemon=True).start()

    def _set_result(self, key, result):
        if self.winfo_exists():
            self.results[key] = result
            self.refresh()


def summary_rows(cache_dir: Path, out_dir=None):
    """Every summary on disk, newest first, with subject and source link from the library."""
    known = {}
    for e in gvs.load_library(cache_dir):
        if e.get("output_path"):
            known[os.path.normcase(e["output_path"])] = e
    roots = {Path(out_dir or APP_DIR) / "summaries"}
    roots |= {Path(p).parent.parent for p in known if Path(p).parent.parent.name.lower() == "summaries"}
    rows, seen = [], set()
    for root in roots:
        for created, path in housekeeping.list_summaries(root):
            key = os.path.normcase(str(path.resolve()))
            if key in seen:
                continue
            seen.add(key)
            entry = known.get(key) or known.get(os.path.normcase(str(path))) or {}
            rows.append({
                "made": created,
                "title": entry.get("title") or path.stem.replace("_", " "),
                "folder": path.parent.name.replace("_", " "),
                "subject": entry.get("category") or "",
                "tags": " ".join(entry.get("tags") or []),
                "source": entry.get("source") or "",
                "path": path,
            })
    rows.sort(key=lambda r: r["made"], reverse=True)
    return rows


class LibraryWindow(tk.Toplevel):
    COLUMNS = (("made", "Made", 120), ("title", "Title", 380), ("folder", "Channel", 190), ("subject", "Subject", 150))

    def __init__(self, master, cache_dir: Path, out_dir=None):
        super().__init__(master)
        self.cache_dir, self.out_dir = cache_dir, out_dir
        self.title("Summary library")
        self.geometry("900x520")
        frm = tk.Frame(self, padx=10, pady=10)
        frm.pack(fill="both", expand=True)

        row = tk.Frame(frm)
        row.pack(fill="x", pady=(0, 6))
        tk.Label(row, text="Search:").pack(side="left")
        self.query = tk.StringVar()
        entry = tk.Entry(row, textvariable=self.query)
        entry.pack(side="left", fill="x", expand=True, padx=(6, 0))
        Tooltip(entry, "Finds words in the title, channel, subject or tags.")
        self.query.trace_add("write", lambda *_: self.fill())
        self.count = tk.Label(row)
        self.count.pack(side="left", padx=(8, 0))

        table = tk.Frame(frm)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLUMNS], show="headings")
        for key, label, width in self.COLUMNS:
            self.tree.heading(key, text=label, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, stretch=key == "title")
        bar = tk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="left", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self.open_file())
        self.tree.bind("<Return>", lambda _e: self.open_file())

        row = tk.Frame(frm)
        row.pack(fill="x", pady=(8, 0))
        button(row, "Open summary", self.open_file, "Opens the selected summary. Double-click a row does the same.", padx=0)
        button(row, "Show in folder", self.show_in_folder, "Opens its folder with the file selected.")
        button(row, "Copy link", self.copy_link, "Copies the video link.")
        button(row, "Open \"Newest first\" folder", self.open_newest, "A folder with every summary named by date and time.")
        button(row, "Refresh", self.reload, "Reads the summaries again.", side="right")
        self.sort_key, self.reverse = "made", True
        self.reload()
        themes.apply(self)

    def reload(self):
        self.rows = summary_rows(self.cache_dir, self.out_dir)
        self.fill()

    def sort_by(self, key):
        self.reverse = not self.reverse if key == self.sort_key else key == "made"
        self.sort_key = key
        self.fill()

    def fill(self):
        words = self.query.get().lower().split()
        rows = [r for r in self.rows
                if all(w in f"{r['title']} {r['folder']} {r['subject']} {r['tags']}".lower() for w in words)]
        rows.sort(key=lambda r: r[self.sort_key] if self.sort_key == "made" else str(r[self.sort_key]).lower(),
                  reverse=self.reverse)
        self.tree.delete(*self.tree.get_children())
        self.shown = {}
        for r in rows:
            made = datetime.fromtimestamp(r["made"]).strftime("%d %b %Y %H:%M")
            self.shown[self.tree.insert("", "end", values=(made, r["title"], r["folder"], r["subject"]))] = r
        self.count.config(text=f"{len(rows)} of {len(self.rows)}")

    def selected(self):
        sel = self.tree.selection()
        return self.shown.get(sel[0]) if sel else None

    def open_file(self):
        row = self.selected()
        if row:
            open_path(row["path"])

    def show_in_folder(self):
        row = self.selected()
        if row:
            reveal(row["path"])

    def copy_link(self):
        row = self.selected()
        if row and row["source"]:
            self.clipboard_clear()
            self.clipboard_append(row["source"])
            self.update()

    def open_newest(self):
        root = Path(self.out_dir or APP_DIR) / "summaries"
        if not housekeeping.refresh_newest_view(root):
            messagebox.showinfo("Newest first", "There are no summaries yet.", parent=self)
            return
        open_path(root / housekeeping.NEWEST_DIR)
