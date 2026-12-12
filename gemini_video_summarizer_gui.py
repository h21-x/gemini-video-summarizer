import os, sys, re, threading, tempfile, contextlib, io, queue, uuid, subprocess
try:
    import winsound
except ImportError:  # non-Windows dev environment; the app itself is Windows-only
    winsound = None
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, scrolledtext, messagebox, ttk

# Without a console (packaged app, pythonw) there is nowhere to print; some libraries crash on that.
sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini_video_summarizer_v2 as gvs
import exports
import modes
import notes_html
import prompting
import themes
from links import split_sources
from appdir import APP_DIR, RES_DIR, MAC, MONO, open_path, reveal, local_time
from gui_dialogs import KeysWindow, LibraryWindow, Tooltip, button


class _LogWriter(io.TextIOBase):
    """Redirects print() output from worker threads into the GUI log pane."""
    def __init__(self, app):
        self.app = app

    def write(self, s):
        if s.strip():
            self.app.after(0, self.app.log_line, s.rstrip())
        return len(s)


STATUS_LABELS = {
    "checking": "[CHECKING] ",
    "pending": "[PENDING]  ",
    "duplicate": "[DUPLICATE]",
    "processing": "[RUNNING]  ",
    "done": "[DONE]     ",
    "skipped": "[SKIPPED]  ",
    "failed": "[FAILED]   ",
}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Gemini Video Summarizer")
        self.geometry("780x640")
        self.minsize(700, 520)
        self.last_output = None
        self.queue_items = []  # list of dict: id, source, status, force, error, result_path, dup_info
        self.running = False

        frm = tk.Frame(self, padx=10, pady=10)
        frm.pack(fill="both", expand=True)

        tk.Label(frm, text="Video file path or URL(s) — one per line, or comma-separated:").pack(anchor="w")
        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 4))
        self.source_var = tk.StringVar()
        entry = tk.Entry(row, textvariable=self.source_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e: self.add_to_queue())
        self.entry = entry
        entry.bind("<<Paste>>", lambda _e: self.after_idle(self._clean_pasted))
        button(row, "Browse file(s)...", self.browse, "Pick one or more video files from this PC.")
        button(row, "Browse folder...", self.browse_folder, "Add every video in a folder.")
        button(row, "Add to Queue", self.add_to_queue, "Adds the links or files above to the list. Enter does the same.")
        Tooltip(entry, "Paste video links (YouTube, Instagram and others) or file paths.\n"
                       "Tracking parts of links are removed for you.")

        saved = modes.load_settings()
        language = saved["language"] or gvs.load_config(APP_DIR).get("language") or "English"

        self.style_var = tk.StringVar(value=modes.STYLES[saved["style"]])
        self.web_var = tk.StringVar(value=modes.WEB[saved["web"]])
        self.language_var = tk.StringVar(value=language)
        self.subject_var = tk.StringVar(value=saved["subject"] if saved["subject"] in prompting.category_names() else prompting.AUTO)
        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 2))
        for label, var, choices, width, tip in (
                ("Style", self.style_var, list(modes.STYLES.values()), 9,
                 "Standard: structured and complete. Quick Notes: every point, as short as possible.\n"
                 "Full Lesson: explained for learning. Auto: picks one for each video."),
                ("Web", self.web_var, list(modes.WEB.values()), 4,
                 "Web research: adds background and newer facts, marked and with sources.\nUses one more request."),
                ("Language", self.language_var, list(dict.fromkeys((language, *modes.LANGUAGES))), 8,
                 "The language the notes are written in."),
                ("Subject", self.subject_var, [prompting.AUTO, *prompting.category_names()], 16,
                 "Auto: the tool watches the video and picks the right kind of summary.\n"
                 "Choose a subject only if you want to force it.")):
            tk.Label(row, text=label).pack(side="left", padx=(0 if label == "Style" else 10, 0))
            menu = tk.OptionMenu(row, var, *choices)
            menu.config(width=width, anchor="w")
            menu.pack(side="left", padx=(4, 0))
            Tooltip(menu, tip)

        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 2))
        tk.Label(row, text="Save as").pack(side="left")
        self.format_vars = {}
        for fmt, name in (("html", "HTML"), ("pdf", "PDF"), ("docx", "Word"), ("txt", "TXT"), ("md", "Markdown")):
            var = self.format_vars[fmt] = tk.BooleanVar(value=fmt in exports.chosen(saved["formats"]))
            box = tk.Checkbutton(row, text=name, variable=var, command=lambda f=fmt: self._keep_one_format(f))
            box.pack(side="left", padx=(4, 0))
            Tooltip(box, f"{exports.FORMATS[fmt]}. Pick any; at least one.")
        self._menu_button(row, "Settings \u25be", "Apply these choices to videos in the queue, or keep them for next time.", (
            ("Apply to selected videos", self.apply_to_selected),
            ("Apply to the whole queue", self.apply_to_all),
            None,
            ("Save as my default", self.save_defaults),
            ("Forget Auto's habits", self.forget_auto)), side="right")

        row = tk.Frame(frm)
        row.pack(fill="x", pady=(2, 4))
        tk.Label(row, text="Extra instructions").pack(side="left")
        self.extra_var = tk.StringVar(value=saved["extra"])
        extra = tk.Entry(row, textvariable=self.extra_var)
        extra.pack(side="left", fill="x", expand=True, padx=(6, 0))
        Tooltip(extra, "Optional. For example: focus on the entry rules, or list every product and price.")
        self._wanted = self._choices()
        for var in (self.style_var, self.web_var, self.language_var, self.subject_var):
            var.trace_add("write", lambda *_: self.after_idle(self._recheck_duplicates))
        self.extra_var.trace_add("write", lambda *_: self.after(300, self._recheck_duplicates))

        tk.Label(frm, text="Queue").pack(anchor="w")
        q_row = tk.Frame(frm)
        q_row.pack(fill="both", expand=False)
        self.queue_list = tk.Listbox(q_row, height=8, font=(MONO, 9), selectmode="extended")
        self.queue_list.pack(side="left", fill="both", expand=True)
        qsb = tk.Scrollbar(q_row, command=self.queue_list.yview)
        qsb.pack(side="left", fill="y")
        self.queue_list.config(yscrollcommand=qsb.set)
        # Listbox rows aren't selectable/copyable text like an Entry or Text
        # widget -- Ctrl+C (and right-click) here copy the selected row(s)'
        # source link(s) to the clipboard instead.
        self.queue_list.bind("<Control-c>", lambda _e: self.copy_selected_sources())
        self.queue_list.bind("<Button-3>", self._show_queue_context_menu)
        if MAC:  # right-click is button 2 there, and copy is Command-C
            self.queue_list.bind("<Button-2>", self._show_queue_context_menu)
            self.queue_list.bind("<Command-c>", lambda _e: self.copy_selected_sources())
        self._queue_menu = tk.Menu(self, tearoff=0)
        self._queue_menu.add_command(label="Copy link(s)", command=self.copy_selected_sources)
        self._queue_menu.add_command(label="Apply settings to these", command=self.apply_to_selected)
        self._queue_menu.add_command(label="Toggle Force", command=self.toggle_force_selected)
        self._queue_menu.add_command(label="Remove", command=self.remove_selected)

        q_btn_row = tk.Frame(frm)
        q_btn_row.pack(fill="x", pady=(4, 8))
        self.start_btn = button(q_btn_row, "Start Queue", self.start_queue, "Summarises everything waiting in the list.", padx=0)
        self.notes_btn = button(q_btn_row, "Open notes", self.open_notes,
                                "Opens the notes of the selected row, or the last ones, in your browser.\n"
                                "Double-clicking a finished row does the same.")
        self.copy_notes_btn = button(q_btn_row, "Copy notes", self.copy_notes,
                                     "Copies the notes of the selected row, or the last ones, to the clipboard.")
        self.open_btn = button(q_btn_row, "Show in folder", self.open_output,
                               "Shows the file of the selected row, or of the last summary.")
        self._menu_button(q_btn_row, "More \u25be", "Copy links, remove, clear, run again, retry.", (
            ("Copy selected links", self.copy_selected_sources),
            ("Remove selected", self.remove_selected),
            ("Clear the queue", self.clear_queue),
            None,
            ("Summarise selected again (Toggle Force)", self.toggle_force_selected),
            ("Retry failed", self.retry_failed)), side="left")
        self.notes_btn.config(state="disabled")
        self.copy_notes_btn.config(state="disabled")
        self.open_btn.config(state="disabled")
        self.queue_list.bind("<Double-Button-1>", lambda _e: self.open_notes())

        tools = tk.Frame(frm)
        tools.pack(fill="x", pady=(0, 6))
        button(tools, "Library (newest first)...", self.open_library, "All your summaries, newest on top, with search.", padx=0)
        button(tools, "API keys...", self.open_keys, "Add, test or remove your Google AI keys.")
        self.theme_var = tk.StringVar(value=themes.current())
        picker = tk.OptionMenu(tools, self.theme_var, *themes.THEMES, command=self.change_theme)
        picker.config(width=8)
        picker.pack(side="right")
        tk.Label(tools, text="Colours:").pack(side="right", padx=(0, 4))
        Tooltip(picker, "Soft is easier on the eyes. Classic is the old light look. Dark suits a dark desktop.")

        tk.Label(
            frm,
            text="A [DUPLICATE] row is skipped unless you right-click it and pick 'Toggle Force'.",
            fg="#555555",
        ).pack(anchor="w", pady=(0, 4))

        self.log = scrolledtext.ScrolledText(frm, height=14, state="disabled")
        self.log.pack(fill="both", expand=True)
        themes.apply(self)

    def _menu_button(self, parent, text, tip, entries, **pack):
        """A button that opens a small menu. None in `entries` draws a line."""
        menu = tk.Menu(self, tearoff=0)
        for entry in entries:
            if entry:
                menu.add_command(label=entry[0], command=entry[1])
            else:
                menu.add_separator()
        b = button(parent, text, lambda: menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height()), tip, **pack)
        return b

    # -- queue management -----------------------------------------------

    def browse(self):
        # askopenfilenames (plural): native dialog already supports
        # Ctrl/Shift-click to multi-select several files within one folder.
        paths = filedialog.askopenfilenames(title="Choose one or more video files")
        if paths:
            self._queue_sources(list(paths))

    def browse_folder(self):
        folder = filedialog.askdirectory(title="Choose a folder of videos")
        if not folder:
            return
        vids = sorted(
            str(p) for p in Path(folder).iterdir()
            if p.is_file() and p.suffix.lower() in gvs.VIDEO_EXTS
        )
        if not vids:
            messagebox.showinfo("No videos found", f"No video files found directly in:\n{folder}")
            return
        self._queue_sources(vids)

    def _parse_sources(self, raw):
        return split_sources(raw, os.path.isfile)

    def _clean_pasted(self):
        """Right after a paste: strip tracking parts from links while they are still in the box."""
        text = self.source_var.get()
        if "://" in text or "www." in text:
            cleaned = ", ".join(self._parse_sources(text))
            if cleaned and cleaned != text:
                self.source_var.set(cleaned)
                self.entry.icursor("end")

    def add_to_queue(self):
        raw = self.source_var.get().strip()
        if not raw:
            messagebox.showwarning("No source", "Enter one or more video file paths or URLs first.")
            return
        self.source_var.set("")
        self._queue_sources(self._parse_sources(raw))

    def _queue_sources(self, sources):
        # A link is skipped only while it is already waiting with the settings shown in the window.
        existing = {it["source"] for it in self.queue_items if not it.get("choices") and it["status"] not in ("done", "failed")}
        new_items = []
        for s in sources:
            if s in existing:
                continue
            existing.add(s)
            item = self._make_item(s)
            self.queue_items.append(item)
            new_items.append(item)
        if not new_items:
            return
        # Logged immediately (not just shown in the Listbox) so every link
        # is always recoverable by selecting text in the log pane below --
        # a plain Text widget, unlike the Listbox, supports click-drag
        # select + Ctrl+C out of the box.
        for it in new_items:
            self.log_line(f"Queued: {it['source']}")
        self.refresh_queue_listbox()
        threading.Thread(target=self._resolve_new_items, args=(new_items,), daemon=True).start()

    def copy_selected_sources(self):
        sel = self.queue_list.curselection()
        if not sel:
            messagebox.showinfo("Nothing selected",
                                 "Select one or more queue rows first (click, or Ctrl/Shift-click "
                                 "for multiple), then Copy Selected / Ctrl+C.")
            return
        sources = [self.queue_items[i]["source"] for i in sel]
        text = "\n".join(sources)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()  # Tk drops clipboard contents on app-focus-loss unless flushed now
        self.log_line(f"Copied {len(sources)} link(s) to clipboard.")

    def _show_queue_context_menu(self, event):
        row = self.queue_list.nearest(event.y)
        if row >= 0 and row not in self.queue_list.curselection():
            self.queue_list.selection_clear(0, "end")
            self.queue_list.selection_set(row)
        self._queue_menu.tk_popup(event.x_root, event.y_root)

    def _make_item(self, source, channel=None, playlist_title=None, playlist_id=None):
        return {"id": str(uuid.uuid4()), "source": source, "status": "checking",
                "force": False, "error": None, "result_path": None, "dup_info": None,
                "channel": channel, "playlist_title": playlist_title, "playlist_id": playlist_id}

    def _resolve_new_items(self, items):
        """Expands a pasted playlist/channel URL into its videos (one folder
        per playlist -- see gemini_video_summarizer_v2.py's folder_name_for),
        via the same gvs.expand_sources() the CLI uses, then flags anything
        already summarized before (cache_key_for/find_cached, stored on disk
        independent of any session) so the queue warns up front instead of
        silently skipping deep in processing."""
        try:
            script_dir = APP_DIR
            config = gvs.load_config(script_dir)
            cache_dir = Path(config.get("cache_dir") or gvs.DEFAULT_CACHE_DIR)
            for item in items:
                source = item["source"]
                try:
                    expanded = gvs.expand_sources([source])
                except Exception:
                    expanded = [{"source": source, "channel": None, "playlist_title": None, "playlist_id": None}]

                if len(expanded) == 1 and expanded[0]["source"] == source:
                    item["channel"] = expanded[0].get("channel")
                    item["playlist_title"] = expanded[0].get("playlist_title")
                    item["playlist_id"] = expanded[0].get("playlist_id")
                    targets = [item]
                else:
                    targets = self._apply_expansion(item, expanded)
                    self.after(0, self.refresh_queue_listbox)

                for t in targets:
                    self._check_duplicate_one(t, cache_dir)
                self.after(0, self.refresh_queue_listbox)
        except Exception:
            for item in items:
                if item["status"] == "checking":
                    item["status"] = "pending"
            self.after(0, self.refresh_queue_listbox)

    def _apply_expansion(self, item, expanded):
        """Replaces the single placeholder `item` (a playlist/channel URL
        that just got expanded) with one real queue item per video, in
        place, skipping anything already in the queue."""
        try:
            idx = self.queue_items.index(item)
            del self.queue_items[idx]
        except ValueError:
            idx = len(self.queue_items)
        # A link is skipped only while it is already waiting with the settings shown in the window.
        existing = {it["source"] for it in self.queue_items if not it.get("choices") and it["status"] not in ("done", "failed")}
        new_items = []
        for e in expanded:
            s = e["source"]
            if s in existing:
                continue
            existing.add(s)
            new_item = self._make_item(s, e.get("channel"), e.get("playlist_title"), e.get("playlist_id"))
            self.queue_items.insert(idx, new_item)
            idx += 1
            new_items.append(new_item)
            self.after(0, self.log_line, f"Queued: {s}")  # background thread -- must marshal via after()
        return new_items

    def _check_duplicate_one(self, item, cache_dir):
        source = item["source"]
        cached = None
        try:
            is_youtube = gvs.is_url(source) and gvs.normalize_youtube_url(source) is not None
            yt_url = gvs.normalize_youtube_url(source) if is_youtube else None
            meta_id = meta_extractor = None
            if gvs.is_url(source) and not is_youtube:
                _dur, _title, meta_id, meta_extractor, _ch, _pt, _pid = gvs.url_metadata(source)
            item["base_key"] = gvs.cache_key_for(source, is_youtube, yt_url, meta_id, meta_extractor)
            cached = self._saved_for(item, cache_dir)
        except Exception:
            cached = None
        if cached:
            item["status"] = "duplicate"
            item["dup_info"] = cached.get("timestamp", "?")
        else:
            item["status"] = "pending"

    def _keep_one_format(self, clicked):
        if not any(var.get() for var in self.format_vars.values()):
            self.format_vars[clicked].set(True)
            self.log_line("At least one file type is needed.")

    def _choices(self):
        """What the window shows now. Read on the window's thread only."""
        back = lambda table, var: next(k for k, v in table.items() if v == var.get())
        return {"template": self.subject_var.get(), "extra": self.extra_var.get(), "language": self.language_var.get(),
                "style": back(modes.STYLES, self.style_var), "web": back(modes.WEB, self.web_var),
                "formats": [f for f, var in self.format_vars.items() if var.get()]}

    @staticmethod
    def _job(c):
        return {"TEMPLATE": c["template"], "EXTRA_INSTRUCTIONS": c["extra"], "STYLE": c["style"], "WEB": c["web"],
                "FORMATS": c["formats"]}

    def apply_to_selected(self):
        """The selected videos keep what the window shows now, whatever is chosen afterwards."""
        rows = self.queue_list.curselection()
        if not rows:
            self.log_line("Select one or more videos in the queue first. Videos without their own settings use what is shown.")
            return
        for i in rows:
            item = self.queue_items[i]
            item["choices"] = self._choices()
            if item["status"] in ("done", "skipped", "failed"):
                item["status"] = "pending"
        self._recheck_duplicates()

    def _apply_choices(self):
        """Puts what the window shows into effect for the run that is starting."""
        self._wanted = self._choices()

    def save_defaults(self):
        c = self._choices()
        modes.save_settings({"style": c["style"], "web": c["web"], "subject": c["template"], "language": c["language"],
                             "extra": c["extra"], "formats": c["formats"]})
        self.log_line("Saved. These choices are now your default.")

    def forget_auto(self):
        modes.forget_learned()
        self.log_line("Auto's learned choices were cleared.")

    def apply_to_all(self):
        """The whole queue uses what the window shows: single videos' own settings are dropped."""
        if not self.queue_items:
            self.log_line("The queue is empty.")
            return
        for item in self.queue_items:
            item.pop("choices", None)
            if item["status"] in ("done", "skipped", "failed"):
                item["status"] = "pending"
        self._recheck_duplicates()
        self.log_line("All videos in the queue now use the settings shown above.")

    def _saved_for(self, item, cache_dir):
        """The saved result for this video as currently asked for (subject, instructions, language), if any."""
        c = item.get("choices") or self._wanted
        suffix = gvs.variant_suffix(c["language"], c["template"], c["extra"], c["style"], c["web"])
        return gvs.find_cached(cache_dir, item["base_key"] + suffix)

    def _recheck_duplicates(self, *_):
        """Subject or instructions changed: rows marked as already done may not be, and the other way round."""
        self._wanted = self._choices()
        if self.running:
            return
        cache_dir = Path(gvs.load_config(APP_DIR).get("cache_dir") or gvs.DEFAULT_CACHE_DIR)
        for item in self.queue_items:
            if item["status"] not in ("pending", "duplicate") or "base_key" not in item or item["force"]:
                continue
            cached = self._saved_for(item, cache_dir)
            item["status"] = "duplicate" if cached else "pending"
            item["dup_info"] = cached.get("timestamp", "?") if cached else None
        self.refresh_queue_listbox()

    def refresh_queue_listbox(self):
        selection = set(self.queue_list.curselection())
        self.queue_list.delete(0, "end")
        for item in self.queue_items:
            self.queue_list.insert("end", self._row_text(item))
        for i in selection:
            if i < self.queue_list.size():
                self.queue_list.selection_set(i)

    def _row_text(self, item):
        label = STATUS_LABELS.get(item["status"], item["status"])
        force_tag = " (FORCE)" if item["force"] else ""
        extra = ""
        if item["status"] == "processing" and item.get("stage"):
            extra = f"  -- {item['stage']}..."
        elif item["status"] == "duplicate" and item.get("dup_info"):
            extra = f"  -- summarized {local_time(item['dup_info'])}"
        elif item["status"] == "failed" and item.get("error"):
            extra = f"  -- {gvs.plain_error(item['error'])[:90]}"
        own = ""
        if c := item.get("choices"):
            parts = [c["template"], modes.STYLES[c["style"]], c["language"],
                     "web " + modes.WEB[c["web"]].lower() if c["web"] != "off" else "", "+".join(c["formats"])]
            own = f"  [{', '.join(p for p in parts if p)}]"
        return f"{label} {item['source']}{force_tag}{own}{extra}"

    def remove_selected(self):
        if self.running:
            messagebox.showwarning("Queue running", "Wait for the queue to finish first.")
            return
        for i in sorted(self.queue_list.curselection(), reverse=True):
            del self.queue_items[i]
        self.refresh_queue_listbox()

    def clear_queue(self):
        if self.running:
            messagebox.showwarning("Queue running", "Wait for the queue to finish first.")
            return
        self.queue_items = []
        self.refresh_queue_listbox()

    def toggle_force_selected(self):
        for i in self.queue_list.curselection():
            self.queue_items[i]["force"] = not self.queue_items[i]["force"]
        self.refresh_queue_listbox()

    def retry_failed(self):
        if self.running:
            return
        for item in self.queue_items:
            if item["status"] == "failed":
                item["status"] = "pending"
                item["error"] = None
        self.refresh_queue_listbox()

    def _folders(self):
        config = gvs.load_config(APP_DIR)
        out_dir = Path(config["out_dir"]).resolve() if config.get("out_dir") else None
        return Path(config.get("cache_dir") or gvs.DEFAULT_CACHE_DIR), out_dir

    def change_theme(self, name):
        themes.save(name)
        themes.apply(self, name)
        for window in self.winfo_children():
            if isinstance(window, tk.Toplevel):
                themes.apply(window, name)

    def open_library(self):
        LibraryWindow(self, *self._folders())

    def open_keys(self):
        KeysWindow(self, self._folders()[0])

    def log_line(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # -- running the queue ------------------------------------------------

    def start_queue(self):
        if self.running:
            return
        if any(it["status"] == "checking" for it in self.queue_items):
            # Duplicate-check / playlist-expansion for a just-added link
            # still hasn't finished (it runs on a background thread) --
            # without this, clicking Start Queue right after pasting links
            # snapshots the worklist too early and silently leaves those
            # items out of the run entirely (they'd sit at [PENDING]
            # forever, since a run never rescans for newly-added work).
            # Retrying shortly, without blocking the UI, until it settles.
            self.after(250, self.start_queue)
            return
        runnable = [it for it in self.queue_items if it["status"] in ("pending", "duplicate")]
        if not runnable:
            messagebox.showwarning("Nothing to run", "Add at least one link or file to the queue first "
                                                       "(duplicates need 'Toggle Force', in More or on right-click, to run again).")
            return
        if not gvs.discover_api_keys():
            messagebox.showinfo("API key needed", "Add your Google AI API key first.")
            self.open_keys()
            return
        self._apply_choices()
        self._run_choices = self._wanted
        self.running = True
        self.start_btn.config(state="disabled")
        self.open_btn.config(state="disabled")
        self.notes_btn.config(state="disabled")
        self.copy_notes_btn.config(state="disabled")
        self.last_output = None
        threading.Thread(target=self._run_queue, args=(runnable,), daemon=True).start()

    def _run_queue(self, items):
        try:
            script_dir = APP_DIR
            config = gvs.load_config(script_dir)
            cache_dir = Path(config.get("cache_dir") or gvs.DEFAULT_CACHE_DIR)
            cache_dir.mkdir(parents=True, exist_ok=True)
            out_dir = Path(config.get("out_dir")).resolve() if config.get("out_dir") else None
            forced_model = config.get("model")
            problem = gvs.use_cookie_config(config)
            if problem:
                self.after(0, self.log_line, problem)

            keys = gvs.discover_api_keys()
            rotator = gvs.KeyRotator(keys, cache_dir)
            live = rotator.live_keys()
            self.after(0, self.log_line, f"{live} of {len(keys)} API keys usable.")
            models = [forced_model] if forced_model else gvs.discover_models(rotator.cursor(), gvs.PRO_FALLBACK_CHAIN + gvs.MODEL_FALLBACK_CHAIN)

            left = gvs.videos_left_text(rotator, models)
            if left:
                self.after(0, self.log_line, left)

            n_workers = max(1, min(live, len(items), 6))
            work_q = queue.Queue()
            for item in items:
                work_q.put(item)

            counts = {"ok": 0, "fail": 0}
            counts_lock = threading.Lock()

            def worker(worker_id):
                cursor = rotator.cursor(start=worker_id)
                with tempfile.TemporaryDirectory(prefix=f"gvs_gui_{worker_id}_", ignore_cleanup_errors=True) as tmp:
                    tmp_dir = Path(tmp)
                    while True:
                        try:
                            item = work_q.get_nowait()
                        except queue.Empty:
                            return
                        source = item["source"]
                        item["status"] = "processing"
                        self.after(0, self.refresh_queue_listbox)
                        usage = gvs.UsageTracker()

                        def show_stage(name, item=item):
                            item["stage"] = name
                            self.after(0, self.refresh_queue_listbox)
                        gvs.on_stage(show_stage)
                        choices = item.get("choices") or self._run_choices
                        gvs.use_choices(self._job(choices))
                        try:
                            md_path, was_skipped = gvs.process_one(
                                cursor, source, models, out_dir, tmp_dir, cache_dir, script_dir,
                                choices["language"], item["force"], usage, None,
                                forced_channel=item.get("channel"),
                                forced_playlist_title=item.get("playlist_title"),
                                forced_playlist_id=item.get("playlist_id"),
                            )
                            item["status"] = "skipped" if was_skipped else "done"
                            item["result_path"] = str(md_path) if md_path else None
                            with counts_lock:
                                counts["ok"] += 1
                            if md_path:
                                self.last_output = md_path
                                self.after(0, self.open_btn.config, {"state": "normal"})
                                self.after(0, self.notes_btn.config, {"state": "normal"})
                                self.after(0, self.copy_notes_btn.config, {"state": "normal"})
                        except Exception as e:
                            item["status"] = "failed"
                            item["error"] = str(e)
                            with counts_lock:
                                counts["fail"] += 1
                            self.after(0, self.log_line, f"ERROR ({source}): {gvs.plain_error(e)}")
                            self.after(0, self.log_line, f"  Details: {str(e)[:300]}")
                            try:
                                gvs.append_history_entry(cache_dir, {
                                    "timestamp": gvs.datetime.now().astimezone().isoformat(timespec="seconds"),
                                    "source": source,
                                    "is_youtube": gvs.is_url(source) and gvs.normalize_youtube_url(source) is not None,
                                    "title": None, "category": None, "tags": None,
                                    "status": "failed", "error": str(e),
                                })
                                gvs.regenerate_history_md(cache_dir, script_dir)
                            except Exception:
                                pass
                        self.after(0, self.refresh_queue_listbox)

            threads = [threading.Thread(target=worker, args=(w,), daemon=True) for w in range(n_workers)]
            with gvs.housekeeping.RunLock(cache_dir), contextlib.redirect_stdout(_LogWriter(self)):
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            cleaned = gvs.cleanup_after_batch(cache_dir)
            if cleaned:
                self.after(0, self.log_line, cleaned)

            self.after(0, self.log_line, f"Queue done — {counts['ok']} succeeded, {counts['fail']} failed.")
            if winsound:
                try:
                    winsound.MessageBeep()
                except Exception:
                    pass
        finally:
            self.running = False
            self.after(0, self.start_btn.config, {"state": "normal"})

    def _notes_target(self):
        """The selected row's notes, or the last ones made."""
        sel = self.queue_list.curselection()
        if not sel:
            return self.last_output
        return next((self.queue_items[i].get("result_path") for i in sel
                     if i < len(self.queue_items) and self.queue_items[i].get("result_path")), None)

    def copy_notes(self):
        target = self._notes_target()
        if not target:
            self.log_line("No notes to copy yet.")
            return
        try:
            text = exports.plain_notes(gvs.notes_source(target, self._folders()[0]))
        except OSError as e:
            messagebox.showerror("Could not copy the notes", str(e))
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()  # Tk drops clipboard contents on app-focus-loss unless flushed now
        self.log_line("Notes copied to the clipboard.")

    def open_notes(self):
        target = self._notes_target()
        if not target:
            self.log_line("No notes to open yet.")
            return
        try:
            page = notes_html.ensure(target)
            if not page.is_file():
                raise FileNotFoundError(f"{page} has been moved or deleted. Look in the Library.")
            open_path(page)
        except Exception as e:
            messagebox.showerror("Could not open the notes", str(e))

    def open_output(self):
        # Prefer the queue row(s) the user has selected -- "last finished" is
        # arbitrary once local files and YouTube links (or parallel workers)
        # are mixed in one queue, and opened an unrelated folder.
        target = None
        sel = self.queue_list.curselection()
        if sel:
            for i in sel:
                if i < len(self.queue_items) and self.queue_items[i].get("result_path"):
                    target = self.queue_items[i]["result_path"]
                    break
            if not target:
                messagebox.showinfo("No output yet",
                                     "The selected row has no summary file yet (not finished, or it failed).")
                return
        else:
            target = self.last_output
        if not target:
            return
        try:
            path = Path(target)
            if path.is_file():
                # Opens the folder with the summary file highlighted.
                reveal(path)
            else:
                open_path(path.parent)
        except Exception as e:
            messagebox.showerror("Error", str(e))


def selftest():
    """"--selftest": checks that the package has everything it needs, writes selftest.txt, exits 1 if it does not."""
    lines, ok = [], False
    try:
        count = len(prompting.load_templates())
        lines.append(f"templates: {count}")
        app = App()
        app.update()
        app.destroy()
        lines.append("window: opens")
        ok = count > 1
    except Exception as e:
        lines.append(f"FAILED {type(e).__name__}: {e}")
    # the two checks below need the internet (and a key), so they only report
    try:
        lines.append(f"link lookup: {gvs.url_metadata('https://www.youtube.com/watch?v=jNQXAC9IVRw')[1]}")
        keys = gvs.discover_api_keys()
        if keys:
            client = gvs.genai.Client(api_key=keys[0])
            next(iter(client.models.list()))
            lines.append(f"google: reachable ({len(keys)} keys)")
    except Exception as e:
        lines.append(f"online check: {type(e).__name__}")
    (APP_DIR / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.exit(0 if ok else 1)


def sharp_window_icons(window, ico):
    """Give Windows the icon drawn for the size the taskbar shows. Tk only passes 32 px,
    which the taskbar shrinks to 24 px and blurs."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.HANDLE]
    window.update_idletasks()
    hwnd = int(window.wm_frame(), 16)
    scale = window.winfo_fpixels("1i") / 96
    for which, size in ((0, 16), (1, 24)):  # ICON_SMALL: title bar, ICON_BIG: taskbar
        px = round(size * scale)
        icon = user32.LoadImageW(None, str(ico), 1, px, px, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if icon:
            user32.SendMessageW(hwnd, 0x80, which, icon)  # WM_SETICON


def main():
    os.chdir(APP_DIR)  # summaries of links are saved here, wherever the shortcut was started from
    if os.name == "nt":  # own taskbar button and icon, not Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("H21x.GeminiVideoSummarizer")
    app = App()
    if os.name == "nt":
        app.iconbitmap(default=str(RES_DIR / "assets" / "app.ico"))  # also used by the other windows
        sharp_window_icons(app, RES_DIR / "assets" / "app.ico")
    else:
        app.icon_image = tk.PhotoImage(file=str(RES_DIR / "assets" / "app.png"))
        app.iconphoto(True, app.icon_image)
    ttk.Style(app).theme_use("classic")
    app.mainloop()


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
