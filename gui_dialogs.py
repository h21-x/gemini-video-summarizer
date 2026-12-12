"""The extra windows: hover help, API keys, and the summary library. Plain classic Tk, like the main window."""
import os
import subprocess
import sys
import threading
import webbrowser
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import gemini_video_summarizer_v2 as gvs
import housekeeping
import keystore
import themes
from appdir import APP_DIR, MONO, WINDOWS, local_time, open_path, reveal
import exports
import notes_html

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


def terminal_commands(system=sys.platform):
    """(heading, [command lines]) for this computer's system. Lines starting with # are explanations."""
    name = "GEMINI_API_KEY"
    every = [
        ("Windows PowerShell", [
            "# Show the names of the keys that are set",
            f"Get-ChildItem Env:{name}* | Select-Object -ExpandProperty Name",
            "# Add or change a key (saved for your account)",
            f'[Environment]::SetEnvironmentVariable("{name}", "YOUR_KEY", "User")',
            "# Remove a key",
            f'[Environment]::SetEnvironmentVariable("{name}", $null, "User")',
            "# Only for this PowerShell window: set, then remove",
            f'$env:{name} = "YOUR_KEY"',
            f"Remove-Item Env:{name}"]),
        ("Windows Command Prompt (cmd)", [
            "# Show your saved keys (this prints the keys themselves)",
            'reg query HKCU\\Environment | findstr GEMINI',
            "# Add or change a key",
            f'setx {name} "YOUR_KEY"',
            "# Remove a key",
            f"reg delete HKCU\\Environment /v {name} /f",
            "# Only for this window: set, then remove",
            f"set {name}=YOUR_KEY",
            f"set {name}="]),
        ("macOS Terminal (zsh)", [
            "# Show the names of the keys that are set",
            f"env | grep -o '^{name}[^=]*'",
            "# Add a key, then load it",
            f"echo 'export {name}=\"YOUR_KEY\"' >> ~/.zshrc && source ~/.zshrc",
            "# Remove a key",
            f"sed -i '' '/^export {name}=/d' ~/.zshrc && unset {name}"]),
        ("Linux (bash)", [
            "# Show the names of the keys that are set",
            f"env | grep -o '^{name}[^=]*'",
            "# Add a key, then load it",
            f"echo 'export {name}=\"YOUR_KEY\"' >> ~/.bashrc && source ~/.bashrc",
            "# Remove a key",
            f"sed -i '/^export {name}=/d' ~/.bashrc && unset {name}"]),
    ]
    wanted = "Windows" if system == "win32" else "macOS" if system == "darwin" else "Linux"
    return [(heading, lines) for heading, lines in every if heading.startswith(wanted)]


class CommandsPanel:
    """Opens while the mouse is on `widget` or on the panel itself. Clicking a command copies it."""

    def __init__(self, widget):
        self.widget, self.tip = widget, None
        widget.bind("<Enter>", self.show, add="+")

    def show(self, _event=None):
        if self.tip:
            return
        self.tip = tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        frame = tk.Frame(tip, bg="#ffffe1", bd=1, relief="solid")
        frame.pack()
        note = tk.Label(frame, bg="#ffffe1", fg="#000000", justify="left", anchor="w", padx=8,
                        text="Click a command to copy it. For more keys use GEMINI_API_KEY_2, _3 and so on.")
        note.pack(fill="x", pady=(6, 0))
        lines = sum(len(cmds) + 2 for _, cmds in terminal_commands())
        text = tk.Text(frame, width=92, height=lines, font=(MONO, 9), bg="#ffffe1", fg="#000000", bd=0, padx=8, pady=4,
                       cursor="hand2", wrap="none")
        text.pack()
        text.tag_configure("head", font=(MONO, 9, "bold"))
        text.tag_configure("why", foreground="#555555")
        text.tag_configure("cmd", foreground="#00007a")
        for heading, cmds in terminal_commands():
            text.insert("end", heading + "\n", "head")
            for line in cmds:
                text.insert("end", "  " + line + "\n", "why" if line.startswith("#") else "cmd")
            text.insert("end", "\n")
        text.configure(state="disabled")

        def copy(event):
            line = text.get(f"@{event.x},{event.y} linestart", f"@{event.x},{event.y} lineend")
            if "cmd" in text.tag_names(f"@{event.x},{event.y} linestart"):
                copy_text(tip, line.strip())
                note.configure(text="Copied: " + line.strip()[:70])

        text.bind("<Button-1>", copy)
        tip.update_idletasks()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        x = max(0, min(self.widget.winfo_rootx(), tip.winfo_screenwidth() - w - 8))
        y = self.widget.winfo_rooty() + self.widget.winfo_height()
        if y + h > tip.winfo_screenheight() - 48:
            y = max(0, self.widget.winfo_rooty() - h)
        tip.wm_geometry(f"+{x}+{y}")
        self._watch()

    def _watch(self):
        if not self.tip or not self.tip.winfo_exists():
            self.tip = None
            return
        under = str(self.widget.winfo_containing(*self.widget.winfo_pointerxy()) or "")
        if under == str(self.widget) or under.startswith(str(self.tip)):
            self.tip.after(300, self._watch)
        else:
            self.tip.destroy()
            self.tip = None


def copy_text(widget, text: str):
    widget.clipboard_clear()
    widget.clipboard_append(text)
    widget.update_idletasks()


class KeysWindow(tk.Toplevel):
    def __init__(self, master, cache_dir: Path):
        super().__init__(master)
        self.cache_dir = cache_dir
        self.title("Google AI API keys")
        self.geometry("680x410")
        self.transient(master)
        frm = tk.Frame(self, padx=10, pady=10)
        frm.pack(fill="both", expand=True)

        tk.Label(frm, text="Your keys:  (point at a key to show or copy it)").pack(anchor="w")
        self.listbox = tk.Listbox(frm, height=9, font=(MONO, 9))
        self.listbox.pack(fill="both", expand=True, pady=(2, 8))
        self.shown, self.hovered = set(), None  # keys written out in full; the row under the mouse
        self.actions = tk.Frame(self.listbox)
        self.show_button = tk.Button(self.actions, text="Show", width=5, bd=1, pady=0, font=("TkDefaultFont", 8),
                                     command=self.toggle_shown)
        self.copy_button = tk.Button(self.actions, text="Copy", width=7, bd=1, pady=0, font=("TkDefaultFont", 8),
                                     command=self.copy_key)
        self.show_button.pack(side="left")
        self.copy_button.pack(side="left")
        self.env_button = tk.Button(self.actions, text="To env var", bd=1, pady=0, font=("TkDefaultFont", 8),
                                    command=self.move_to_env)
        self.listbox.bind("<Motion>", self._hover)
        self.listbox.bind("<Leave>", lambda _e: self.after(80, self._left))
        self.actions.bind("<Leave>", lambda _e: self.after(80, self._left))
        self.listbox.bind("<MouseWheel>", lambda _e: self._hide_actions())
        self.bind("<FocusIn>", self._reload_if_changed)  # keys changed elsewhere show up on return

        tk.Label(frm, text="Add a key:").pack(anchor="w")
        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 6))
        self.entry = tk.Entry(row, show="•")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.add())
        self.show_var = tk.BooleanVar()
        tk.Checkbutton(row, text="Show", variable=self.show_var,
                       command=lambda: self.entry.config(show="" if self.show_var.get() else "•")).pack(side="left", padx=(6, 0))
        button(row, "Add", self.add, "Saves the key inside this app, for your user account only.")
        button(row, "Add as env var", self.add_env,
               "Saves the key as the next free GEMINI_API_KEY environment variable.\n"
               "Other programs can use it too, and can read it: it is stored as plain text.")

        guide = tk.Label(frm, text="How do I get a key?  (hover here)", fg="#0000cc", cursor="question_arrow",
                         font=("TkDefaultFont", 9, "underline"))
        guide.pack(anchor="w")
        Tooltip(guide, KEY_GUIDE, delay=100)
        commands = tk.Label(frm, text="Terminal commands to add, set or remove a key  (hover here)", fg="#0000cc",
                            cursor="question_arrow", font=("TkDefaultFont", 9, "underline"))
        commands.pack(anchor="w", pady=(2, 8))
        CommandsPanel(commands)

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
        self.keys = keystore.all_keys()
        names = {}
        for name, key in keystore.env_items():
            names.setdefault(key, name)
        self._hide_actions()
        self.listbox.delete(0, "end")
        ledger = None
        if self.keys:
            ledger = gvs.UsageLedger(self.cache_dir / "usage_ledger.json")
            ledger.set_keys(self.keys)
        for i, key in enumerate(self.keys):
            state = self.results.get(key) or ("Rejected by Google" if ledger.is_key_dead(i) else "")
            text = key if key in self.shown else keystore.mask(key)
            self.listbox.insert("end", f"{i + 1:>2}. {text}   {names.get(key, 'added here'):<17} {state}")
        if not self.keys:
            self.listbox.insert("end", "No keys yet. Add one below.")

    def _hover(self, event):
        row = self.listbox.nearest(event.y)
        box = self.listbox.bbox(row) if 0 <= row < len(self.keys) else None
        if not box or not box[1] <= event.y <= box[1] + box[3]:
            self._hide_actions()
        elif row != self.hovered:
            self._show_actions(row)

    def _show_actions(self, row):
        box = self.listbox.bbox(row)
        if not box:
            return
        self.hovered = row
        self.show_button.config(text="Hide" if self.keys[row] in self.shown else "Show")
        self.copy_button.config(text="Copy")
        if self.keys[row] in keystore.env_keys():
            self.env_button.pack_forget()
        else:
            self.env_button.pack(side="left")
        self.actions.place(relx=1.0, x=-4, y=box[1] + box[3] // 2, anchor="e")

    def _hide_actions(self):
        self.hovered = None
        self.actions.place_forget()

    def _left(self):
        if self.winfo_exists():
            under = str(self.winfo_containing(*self.winfo_pointerxy()) or "")
            if not under.startswith(str(self.listbox)):
                self._hide_actions()

    def toggle_shown(self):
        row = self.hovered
        if row is None:
            return
        self.shown ^= {self.keys[row]}
        self.refresh()
        self.listbox.see(row)
        self._show_actions(row)

    def add_env(self):
        self._save_env(self.entry.get(), clear=True)

    def move_to_env(self):
        if self.hovered is not None:
            self._save_env(self.keys[self.hovered], clear=False)

    def _save_env(self, key, clear):
        try:
            error, name = keystore.add_env_key(key)
        except OSError as e:
            error, name = f"Could not save the variable: {e}", None
        if error:
            messagebox.showwarning("API key", error, parent=self)
            return
        if clear:
            self.entry.delete(0, "end")
        self.refresh()
        messagebox.showinfo("API key", f"Saved as the environment variable {name}.\n"
                                       "Terminals opened from now on can use it.", parent=self)

    def copy_key(self):
        if self.hovered is not None:
            copy_text(self, self.keys[self.hovered])
            self.copy_button.config(text="Copied")

    def _reload_if_changed(self, _event=None):
        if keystore.all_keys() != self.keys:
            self.refresh()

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
            name = next(n for n, k in keystore.env_items() if k == key)
            if not messagebox.askyesno("API key", f"Remove the environment variable {name} (key ending {key[-4:]})?\n"
                                                  "Other programs that use it will lose it too.", parent=self):
                return
            if keystore.remove_env_key(key):
                self.refresh()
            else:
                messagebox.showinfo("API key", f"{name} is set for all users of this computer or only for one terminal, "
                                               "so it cannot be removed here.\nThe \"Terminal commands\" line in this "
                                               "window shows how.", parent=self)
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
        button(row, "Copy notes", self.copy_notes, "Copies the notes of the selected summary to the clipboard.")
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
            made = local_time(r["made"])
            self.shown[self.tree.insert("", "end", values=(made, r["title"], r["folder"], r["subject"]))] = r
        self.count.config(text=f"{len(rows)} of {len(self.rows)}")

    def selected(self):
        sel = self.tree.selection()
        return self.shown.get(sel[0]) if sel else None

    def open_file(self):
        row = self.selected()
        if row:
            source = gvs.notes_source(row["path"], self.cache_dir)
            open_path(notes_html.ensure(source) if Path(row["path"]).suffix == ".md" else row["path"])

    def show_in_folder(self):
        row = self.selected()
        if row:
            reveal(row["path"])

    def copy_notes(self):
        row = self.selected()
        if not row:
            return
        try:
            text = exports.plain_notes(gvs.notes_source(row["path"], self.cache_dir))
        except OSError as e:
            messagebox.showerror("Could not copy the notes", str(e), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()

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
