# Gemini Video Summarizer — Session Changelog

Written at the end of a single long development session. Purpose: let a future
session (or future you) pick this back up without re-deriving context. Covers
what was built, what broke and how it was fixed, what was verified live vs.
only unit-tested, and known weak points worth checking before you trust this
in a new situation.

**v1 (`gemini_video_summarizer.py`, `RUN_VIDEO_SUMMARY.bat`, `SETUP.bat`,
`README.txt`) was never edited, per explicit instruction.** All work below is
in the `_v2` files and new companions.

---

## 20 December 2026 (version 1.5.0)

- Instagram posts shown only to signed-in viewers work: the app opens Instagram's sign-in page in Firefox, waits up to 5 minutes and then carries on. One sign-in tab even with several links queued.
- A browser signed in to Instagram only (no YouTube) is now accepted, and errors report what the signed-in attempt said.
- The "Library" button and its window are now called "History".
- Markdown is the only file type ticked by default (the web page was ticked too). Tick any others and use
  Settings > "Save as my default" to keep them.

## 15 December 2026 (version 1.4.0)

- Playlist order: summaries from a playlist are numbered as YouTube lists the videos (`01_`, `02_`, ...) and kept in the playlist's folder. Existing files were renamed to match.
- Unlisted videos are recognised before the link is tried, with or without a browser login, so no "Video is private" message appears first.
- Unlisted videos work: Gemini opens only public links, so these are downloaded and uploaded instead (also when Gemini refuses any other link).
- Needs a newer yt-dlp (2026.12.12).

## 13 December 2026 (version 1.3.0)

- Fixed: asking for a video with another subject, language, style or instruction returned the old notes.
- Fixed: a cut-off answer is continued, and partial notes are never saved.
- Fixed: with a browser login set, YouTube's lookup failed, so long videos were not split and had no channel folder.
  The login is now used only when a video needs it.
- Fixed: a request could wait up to 20 minutes on a stuck service. Each now has a time limit, and a busy or slow
  model is left for the next one.
- Fixed: the window's output stayed captured after a batch with two or more videos.
- Every video is checked against its notes in a second request; missing points go into their sections.
- Long YouTube videos are read straight from the link in parts of about 30 minutes, at the same time, split at
  chapters. No download or ffmpeg. Local files: pause detection reads the audio only.
- Styles: Standard, Quick Notes, Full Lesson, or Auto. Web research Off, On or Auto, with real sources.
- File types: web page (Share, Save as PDF, Copy to clipboard, light/dark), PDF, Word, text, Markdown; any, at least one.
- Settings apply to the whole queue or to single videos, and can be saved as the default.
- "Copy notes" in the window and library. A more compact window. The queue shows each video's stage and the free
  allowance left, and errors in plain words.
- New files: completeness.py, notes_html.py, exports.py, modes.py.

## 12 December 2026

- Subject playbooks (templates/) replace the fixed 14-section prompt; Auto mode picks by what the video contains.
  --template and --instructions added.
- summaries/_Newest first (hard links) and channel-folder dates; links are stripped of tracking identifiers.
- Downloaded videos and leftover temp folders are deleted after each batch (text checkpoints are kept).
- Faster: keys and models that cannot answer are skipped instead of retried with long sleeps; a refused video
  stops after two keys; image/music models are no longer tried; downloads capped at 720p; shorter upload polling;
  command line runs up to 4 videos in parallel by default. Daily quota counted from Google's reset time.
- The window now uses the cookies_from_browser setting (members-only videos).
- Window: subject and extra-instruction boxes, API keys window with hover guide, library (newest first), hover help,
  colour choice (Soft / Classic / Dark), app icon; links are cleaned as soon as they are pasted.
- Packaging: portable zip (build.py, PyInstaller) and Install.bat.
- Fixed: a rate-limit error could force a low-resolution retry; the long-video merge tried the least-proven models
  first; queued file names containing commas were split.


## File inventory

| File | Purpose |
|---|---|
| `gemini_video_summarizer.py` | **Original, untouched.** Local-file-only, single model, writes `.md`. |
| `RUN_VIDEO_SUMMARY.bat`, `SETUP.bat`, `README.txt` | Original v1 launcher/setup/docs. Untouched. |
| `gemini_video_summarizer_v2.py` | The actively developed version. Local files, YouTube (incl. Shorts/playlists), other yt-dlp-supported links, long-video chunking, caching, search, config, cost reporting. |
| `gemini_video_summarizer_gui.py` | Minimal tkinter GUI wrapper around `gemini_video_summarizer_v2.py` (imports it directly). |
| `RUN_VIDEO_SUMMARY_V2.bat` | Drag-and-drop / prompt-for-URL launcher for the CLI. |
| `RUN_VIDEO_SUMMARY_GUI.bat` | Launches the GUI. |
| `SETUP_V2.bat` | Installs `google-genai` + `yt-dlp`; prints ffmpeg instructions. |
| `README_V2.txt` | User-facing docs for v2 (setup, usage, full feature list). |
| `config.example.json` | Template for optional `config.json` (model/out_dir/language/cache_dir defaults). |
| `check_dependencies.py` | Standalone diagnostic — checks Python, pip, `google-genai`, `yt-dlp`, `ffmpeg`/`ffprobe`, the `silencedetect` filter, and `GEMINI_API_KEY`. Safe to re-run any time, e.g. after a Windows update or Python reinstall. |
| `CHANGELOG.md` | This file. |

No redundant files found in this folder at end of session — nothing deleted.

---

## What was built, in order

### 1. v2 created (feature parity + core improvements over v1)
- YouTube URLs (watch/shorts/`youtu.be`/embed/live/mobile) sent directly via
  `types.Part(file_data=types.FileData(file_uri=...))` — no download needed.
- Non-YouTube links (Vimeo, X/Twitter, TikTok, Instagram, direct video URLs,
  etc.) downloaded once via `yt-dlp`, then uploaded like a local file.
- Batch mode: multiple sources per run, one failure doesn't stop the rest.
- Model fallback chain instead of one hardcoded model (see below — this list
  has already needed one real refresh this session).
- Prompt rewritten to avoid padding short-form video (Shorts/Reels) with
  empty sections.
- `.docx` output was initially ported over from v1 (which had a `make_docx`
  function that was defined but **never actually called** — so v1 silently
  never produced the `.docx` its own README promised). **User later asked to
  drop `.docx` entirely** — removed completely from v2; Markdown only.

### 2. Long-video handling (media_resolution + silence-aware chunking)
Researched Google's actual documented ceilings (`ai.google.dev`) rather than
guessing:
- ≤ ~50 min → one pass, default/high resolution (max detail for on-screen
  text/code/diagrams).
- ~50–165 min → one pass, `media_resolution=LOW` (still a single holistic
  pass, just less visual detail).
- \> ~165 min → **silence-aware chunking**: `ffmpeg silencedetect` finds real
  pauses, chunk boundaries snap to the nearest natural pause within a search
  window (falls back to a hard cut only if no silence exists nearby), each
  chunk gets dense structured notes (not a full report — avoids paying for a
  redundant "Executive Summary" per chunk), absolute timestamps threaded
  through via an explicit start-offset instruction, a short recap carried
  chunk-to-chunk, then one merge call produces the final unified report.
- Deliberately did **not** use Gemini's "agentic video" mode — confirmed via
  research it's only exposed through the newer Interactions API
  (`client.interactions.create`), not the legacy `generate_content`/`types.Part`
  API this script uses, and it doesn't raise the duration ceiling anyway
  (only reduces token cost). Not worth an API migration for this.

### 3. Environment verification and fixes (this machine, not just the code)
- Built `check_dependencies.py`. First run: **nothing was installed** —
  `google-genai`, `yt-dlp`, `ffmpeg`/`ffprobe` all missing (only
  `GEMINI_API_KEY` was already set).
- Found and fixed a real bug in the diagnostic script itself:
  `importlib.util.find_spec("google.genai")` raises `ModuleNotFoundError`
  instead of returning `None` when the top-level parent package doesn't
  exist at all — needed an explicit try/except around it.
- Installed `google-genai` + `yt-dlp` via pip (user-wide, not project-scoped).
- Installed `ffmpeg` via `winget install Gyan.FFmpeg` (system-wide, works for
  any program). Confirmed working with a correctly-refreshed PATH even
  though the session's own shell kept a stale cached PATH (expected — a new
  terminal picks it up fine, no reboot needed).
- Fixed an em-dash (`—`) mojibake issue (`�` in this console's codepage) in
  print statements in both `check_dependencies.py` and
  `gemini_video_summarizer_v2.py` — replaced with plain hyphens.
- **Live end-to-end smoke test** (not just unit tests) against a real public
  YouTube video ("Me at the zoo") — confirmed the whole pipeline actually
  works: model answers, duration-tier selection, `TITLE:` extraction,
  clickable timestamp links, "don't pad short videos" rule all worked
  correctly, output quality was genuinely strong.

### 4. PATH cleanup (system-level, not project files)
- Audited User and Machine PATH: found a dead ffmpeg entry + one exact
  duplicate in User PATH; 5 case-variant duplicates
  (`C:\WINDOWS\...` vs `C:\Windows\...`), a dead `javapath` entry, and a dead
  ffmpeg entry in Machine PATH.
- Backed up both PATH values before touching anything.
- Cleaned User PATH directly (13 → 11 entries).
- Could not touch Machine PATH without admin rights — generated
  `clean_machine_path.ps1` (self-contained, backs itself up, same safe
  dedupe/dead-entry-removal logic) for the user to run elevated. **User
  confirmed running it; re-audited afterward: 27 → 20 entries, all clean.**

### 5. Large feature bundle (11 items, two user-supplied lists minus explicit exclusions)
Excluded by explicit user request: Telegram bot integration, verbatim
transcript export, "privacy caveat" (not a feature, just a note that Google's
free tier may use inputs/outputs to improve their models).

Implemented:
- **Caching by video ID** — `library.jsonl` at
  `%LOCALAPPDATA%\GeminiVideoSummarizer\` (overridable via `config.json` /
  `--cache-dir`). Cache key: YouTube video ID / other-site `(extractor, id)`
  from yt-dlp metadata / local file `(resolved path, size, mtime)`. Re-running
  a cached source prints where the old summary is and skips, unless `--force`.
- **Local search** (`--search "term"`) — reads the same library, matches on
  title or by reading the actual `.md` file fresh (not duplicated into the
  index, so it can't go stale if you edit/delete a summary later).
- **Checkpoint/resume for chunked processing** — per-chunk progress saved to
  `<cache_dir>/checkpoints/<hash>.json` after every chunk; a crash mid-run
  resumes from the next unfinished chunk instead of redoing everything.
- **Resumable long-video downloads** — moved from an ephemeral temp dir to a
  persistent `<cache_dir>/downloads/` folder specifically for the chunked
  path, so a crash doesn't force a full re-download on top of losing nothing
  (chunk-analysis progress was already checkpointed separately). Also skips
  downloading entirely if a checkpoint shows only the merge step was pending.
- **Playlist/channel expansion** — a URL that's actually a playlist/channel
  gets expanded into one job per video before the batch loop runs.
- **Rate-limit-aware retry** — 429 detected specifically, gets a much longer
  backoff (30s → up to 5 min) than a generic transient error (5/10/20s).
- **Dynamic model discovery** — best-effort `client.models.list()` call,
  filtered to Flash-family text models, appended *after* the hardcoded chain
  (see the bug below for why "appended, not prepended" matters). Any failure
  degrades silently to the hardcoded chain.
- **Upfront cost estimate** and **actual usage report** — estimate from
  duration × published tokens/sec before running; real numbers from the
  API's own `response.usage_metadata` after. Cost conversion uses a small,
  explicitly-labeled-approximate `PRICING` table; an unlisted model reports
  "unknown" rather than a guessed number.
- **Output language control** — `--lang` / `config.json`'s `"language"`,
  templated into every prompt.
- **Self-check pass** — chunked path: one extra cheap-model call cross-checks
  the merged report against the original chunk notes (real grounding exists
  here), appends a "Merge QA Notes" section if it finds gaps. Single-pass
  path: no separate grounding to check against, so this is a free regex
  check that all 13 expected section headers are present, with a console
  warning (not an API call) if any are missing.
- **Speaker labeling** — no new dependency (deliberately avoided
  pyannote/torch, given earlier stated concern about the project getting
  "heavy"). Just an added `# 13. Speakers` prompt section — Gemini already
  processes audio+video jointly, so it can attribute speakers itself.
- **Config file** — `config.json` (see `config.example.json`), merged as
  defaults beneath explicit CLI flags.
- **GUI** — `gemini_video_summarizer_gui.py`, plain tkinter (stdlib, zero
  extra dependencies — deliberately not a system-tray icon, which would need
  `pystray` + `Pillow`). Text field + file browse + Summarize button +
  scrolling log + "Open output folder". Runs the real `process_one()` in a
  background thread.

### 6. Real bugs found and fixed via live testing (not just code review)
Live testing surfaced actual production issues that unit tests alone
wouldn't have caught:

1. **`discover_models` ordering bug** — discovered models were *prepended*
   ahead of the hardcoded chain. A live run tried 8 different discovered
   preview/alias models (mostly 403 PERMISSION_DENIED for this key) before
   ever reaching a hardcoded model, wasting ~2 minutes of retries. **Fixed:**
   hardcoded chain now always tried first; discovery only supplements it at
   the end.
2. **`gemini-2.5-flash` / `gemini-2.5-flash-lite` are retired** — confirmed
   live: Google returns `404 NOT_FOUND` with "no longer available to new
   users," explicitly naming `gemini-3.6-flash` / `gemini-3.5-flash-lite` as
   replacements. **Fixed:** hardcoded chain refreshed to
   `gemini-3.8-flash → 3.7-flash → 3.6-flash → 3.5-flash → 3.5-flash-lite →
   gemini-flash-latest → gemini-flash-lite-latest` (the last two are
   Google-maintained rolling aliases, confirmed live to exist and work, kept
   as an always-current final safety net).
3. **403 and 404 were being retried with backoff** before failing — both are
   permanent for a given model/key combination (will never succeed no matter
   how many retries). **Fixed:** generalized the existing rate-limit check
   into `looks_like_permanent_error()` covering 401/403/404, which now makes
   `call_with_retries` fail fast (zero sleep) and move to the next model
   immediately. Genuinely transient errors (confirmed live: a real 503 "high
   demand" on `gemini-3.8-flash`) still get the normal retry-with-backoff
   treatment — verified this distinction works correctly live.
4. **Non-resumable long-video downloads** — flagged by the user directly:
   downloads for the chunked path were going into a `tempfile.TemporaryDirectory`
   that gets wiped on any crash or Ctrl+C, forcing a full re-download even
   though per-chunk analysis was already checkpointed. **Fixed:** moved to a
   persistent `cache_dir/downloads/` location; also skips the download step
   entirely when a checkpoint shows all chunks are already done and only
   the merge call needs to (re)run.

---

## Verified live vs. unit-tested only

**Verified against the real API / real files this session:**
- Full pipeline on a real YouTube video (both the initial build and after
  the feature bundle): duration-tier selection, `TITLE:` extraction,
  clickable timestamp links, short-form "don't pad" rule, model fallback
  through several real 503/404/403 errors to a working model.
- Cache miss → full processing → cost estimate → usage report, then cache
  hit on an immediate re-run, then `--search` finding the entry by content
  (not just title).
- `discover_models` and the permanent-vs-transient error classification,
  both via live errors encountered mid-run.
- ffmpeg/ffprobe/`silencedetect` all confirmed installed and functional via
  `check_dependencies.py`.
- GUI module imports cleanly (no syntax/import errors).
- Machine + User PATH cleanup, confirmed by re-audit after the user ran the
  elevated script.

**Only unit/logic-tested, not exercised against the real thing — worth
trying once before fully trusting:**
- Checkpoint/resume on an actual multi-hour video with a genuine
  interruption (only the save/load round-trip was tested against a temp file).
- The chunked-path merge QA pass (needs a real video over ~165 min to fire
  at all).
- `--lang` actually producing correct non-English output (template renders
  correctly; never sent a real non-English request to Gemini).
- The GUI's interactive behavior — clicking through it, `os.startfile`
  opening a real folder (import-tested only; nothing here can click a
  Tkinter button).
- Playlist/channel expansion against a real playlist URL (tested with a
  mocked `yt_dlp.YoutubeDL`, not a live playlist).
- `config.json` being picked up end-to-end in a real run (loader tested in
  isolation against a temp directory).

---

## Known weak points / things to watch for later

- **Model names and pricing will go stale again.** This already happened
  once mid-session (`gemini-2.5-flash*` retired). `MODEL_FALLBACK_CHAIN` and
  `PRICING` in `gemini_video_summarizer_v2.py` are hardcoded and will
  periodically need a manual refresh; `discover_models()` plus the
  `-latest` aliases are a safety net, not a permanent fix. If summaries
  start failing outright, check for another retirement wave first.
- **All the error-classification heuristics are string/code matching, not a
  documented stable contract.** `looks_like_length_error`,
  `looks_like_rate_limit_error`, `looks_like_permanent_error` all pattern-match
  on error text/HTTP codes because Google doesn't document a stable
  exception taxonomy for these cases. If Google changes error message
  wording, these degrade gracefully (falls back to normal retry behavior)
  rather than crashing, but may stop fast-failing/retrying correctly.
- **`discover_models`'s filter is a `"flash" in name` substring match** with
  a hardcoded exclude-list (`embedding`, `tts`, `live`, `image`, `-8b`,
  `vision`, `audio`, `omni`). A future model family with a different naming
  scheme (e.g. no "flash" in the name at all) would silently not be picked
  up — the hardcoded chain would need a manual addition at that point.
- **Cost figures are explicitly approximate** and already partly
  extrapolated (e.g. `gemini-3.7-flash`/`3.6-flash` pricing was never
  independently confirmed, approximated from `3.8-flash`'s published rate).
  Treat the cost output as a ballpark, not a bill.
- **Local-file cache key is `(path, size, mtime)`, not a content hash.**
  Moving/copying/renaming the same video, or a `touch`-like metadata change
  without content change, will be treated as a "new" video and
  re-summarized. Deliberate trade-off (hashing multi-GB video files would be
  slow) — not a bug, just a limitation worth remembering.
- **Speaker labeling has no dedicated diarization model behind it** — it's
  entirely Gemini's own judgment from audio+video, added via prompt only
  (deliberately, to avoid a heavy pyannote/torch dependency). Never verified
  against genuine multi-speaker content (podcast/interview) in this session
  — only tested on a single-speaker clip.
- **`library.jsonl` has no size cap or rotation.** Fine at any realistic
  personal-use volume; would eventually need pruning after extremely heavy,
  long-term use.
- **This whole project is Windows-only by design** (`.bat` launchers,
  `winget`, `os.startfile`) — matches the folder's own name and stated
  scope, not an oversight.
- **Not implemented, available if you change your mind:** Telegram bot
  integration, verbatim transcript (`.srt`/`.vtt`) export. Both were
  discussed and scoped out during this session at the user's explicit
  request, not forgotten.

## 2026-10-03 parallel parts
Long videos split into parts now run the parts in parallel, each on its own API key (up to 4 at once, never more than the number of keys). Each finished part is saved to the checkpoint immediately, so a crash or a failed part costs only the parts in flight and a re-run redoes only the missing ones. Parts no longer chain a continuity recap in parallel mode (the merge step reconciles boundaries); with one key it stays sequential with the recap as before. Backup of the previous version: gemini_video_summarizer_v2.py.bak_2026-10-03_before_parallel_parts. Tested with a mocked 4-part run (parallel, partial failure, resume); not yet run on a real long video.

## 2026-10-03 members-only videos (cookies)
New options --cookies-from-browser BROWSER and --cookies-file FILE (or config keys cookies_from_browser / cookies_file). With cookies set, a members-only YouTube video is detected, downloaded as the logged-in user with yt-dlp, and uploaded to Gemini as a file (long ones go through the existing split/parallel path). Videos that are not members-only still go by URL as before. Installed yt-dlp 2026.08.19 into Python 3.13 (it was missing). Tested: Firefox cookies read OK; Edge fails (Windows cookie encryption); Chrome is not installed. Not tested end to end because it needs a membership. Backup: gemini_video_summarizer_v2.py.bak_2026-10-03_before_cookies.
Cookie option accepts "browser:profile-folder", e.g. --cookies-from-browser "opera:%APPDATA%/Opera Software/Opera Air Stable" (Opera Air). The browser must be closed while it reads the cookies.
Startup check: with cookies configured the tool now tests that the browser login can be read and stops with a plain message if not (browser still open, wrong profile, no YouTube login). Opera Air profile to use: opera:%APPDATA%/Opera Software/Opera Air Stable/Default (Opera locks its cookie file while open; it must be closed).
