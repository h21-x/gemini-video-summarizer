GEMINI VIDEO SUMMARIZER — V2

This is a new version alongside the original. The original files
(gemini_video_summarizer.py, RUN_VIDEO_SUMMARY.bat, SETUP.bat) are
untouched and still work exactly as before.

SETUP
1. Install Python 3.10+.
2. Double-click SETUP_V2.bat (installs google-genai, yt-dlp).
3. Create a Gemini API key in Google AI Studio.
4. In a terminal run: setx GEMINI_API_KEY "YOUR_API_KEY"
5. Close/reopen the terminal.
6. Optional, only needed for videos longer than ~3 hours: install ffmpeg
   (winget install ffmpeg, or from ffmpeg.org). Everything else works
   without it.

INSTALL (pick one)
- No Python needed: unzip GeminiVideoSummarizer-portable.zip anywhere, double-click "Gemini Video Summarizer.exe".
  "Make shortcuts.bat" adds Desktop and Start menu shortcuts.
- Smallest download: unzip GeminiVideoSummarizer-setup.zip and double-click Install.bat (uses Python, needs internet once).
- Running from the source folder still works: RUN_VIDEO_SUMMARY_GUI.bat.
Then click "API keys..." and add your key. To update, unzip the new version over the old folder: your summaries stay.

NEW (12 December 2026)
- Subjects: every summary now follows a playbook chosen from what is in the video (trading, engineering, medicine,
  beauty, film, astrology, sports and more, one file each in templates/). Edit them, or add your own file.
  To force one: --template "Sports". To steer it: --instructions "focus on the recipe".
- "summaries/_Newest first": every summary from every channel, named by date and time. Click the Name column once to
  put the newest on top. Each channel folder's "Date modified" also matches its newest summary.
- Tracking parts of links (such as everything after ? on Instagram) are removed.
- Videos this tool downloads are deleted when a batch or queue finishes. Your own video files are never touched.
- API keys can also be stored encrypted by the tool with the "API keys..." button.
- Self-check: python -m unittest discover tests

USE
- Drag one or more video files onto RUN_VIDEO_SUMMARY_V2.bat, OR
- Double-click RUN_VIDEO_SUMMARY_GUI.bat for a small window: paste a URL
  or browse to a file, click Summarize, watch progress, open the output
  folder when done, OR
- Double-click RUN_VIDEO_SUMMARY_V2.bat with no file dragged and paste a
  video URL when prompted, OR
- Run from a terminal for full control:
    py gemini_video_summarizer_v2.py "C:\path\video.mp4" "https://youtu.be/XXXX"
    py gemini_video_summarizer_v2.py --model gemini-3.8-flash --out-dir "C:\Summaries" <source>
    py gemini_video_summarizer_v2.py --lang Hindi <source>
    py gemini_video_summarizer_v2.py --force <source>          (redo even if cached)
    py gemini_video_summarizer_v2.py --search "gradient descent"   (search saved summaries)
  A playlist or channel URL is automatically expanded into all its videos.

OUTPUT
Saved under summaries/<Channel>/ (or summaries/<Channel> - [<Playlist>]/ when
the video came from a real playlist). Local files land in summaries/Local Files/;
a link whose channel can't be read lands in summaries/Unsorted/.
Pick any file types, at least one: web page (.html), PDF, Word (.docx), text
(.txt), Markdown (.md). The web page has a contents list, Share, Save as PDF,
Copy to clipboard and light/dark. PDF files are printed by your browser; if it
cannot do that in the background, the web page is saved and you can use its
"Save as PDF" button.
    py gemini_video_summarizer_v2.py --formats html,txt <source>

CHOICES
Style: Standard, Quick Notes, Full Lesson or Auto. Web research: Off, On or
Auto (needs a Google key with search allowance; many free keys have none).
Language, subject and extra instructions. They apply to the whole queue, or to
single videos ("Settings" > "Apply to selected videos"), and can be saved as
your default. Every video is checked against its notes in a second request.
    py gemini_video_summarizer_v2.py --style auto --web off <source>

CONFIG FILE (optional)
Copy config.example.json to config.json in this folder to set defaults
(model, out_dir, language, cache_dir) without typing flags every time.
Explicit command-line flags always override config.json.

CACHING & SEARCH
Every summary is recorded in a local library (default location:
%LOCALAPPDATA%\GeminiVideoSummarizer\library.jsonl, overridable via
config.json's cache_dir or --cache-dir). Re-running the same source skips
it and shows where the existing summary is, unless you pass --force.
Use --search "term" to find a past summary by title or content, without
processing anything.

HOW LONG VIDEOS ARE HANDLED
Public YouTube links are never downloaded:
  - up to ~50 minutes  -> one pass at full picture detail
  - longer             -> parts of about 30 minutes, read straight from the
                          link and worked on at the same time, one key each.
                          Parts start at chapters when the video has them.
                          No ffmpeg needed.
Local files and other links:
  - up to ~50 minutes  -> one pass at full picture detail
  - up to ~165 minutes -> one pass at low detail
  - longer             -> split at pauses in the audio (needs ffmpeg), parts
                          worked on at the same time
Each part's notes are kept as written; only the short summary and takeaways are
written over the whole video. If a long video is interrupted, running it again
does only the missing parts. Downloaded videos and temporary files are deleted
when the batch ends; your own files are never touched.

WHAT'S NEW VS V1
- Accepts YouTube links (including Shorts, youtu.be, /embed/, /live/,
  playlists and channels) directly - sent straight to Gemini via file_uri,
  no download needed, so it works even for videos too large to download
  quickly.
- Accepts links from other sites (Vimeo, X/Twitter, TikTok, Instagram, direct
  video URLs, etc.) by downloading with yt-dlp first, then uploading to Gemini
  exactly like a local file.
- Accepts multiple files/links in one run (batch mode), including whole
  playlists/channels expanded automatically; one failure doesn't stop the rest.
- Tries the best model first: Gemini Pro (gemini-3.1-pro-preview) is
  attempted before any Flash model, cycling every configured API key on Pro
  before ever dropping down to Flash - costs meaningfully more per video than
  Flash-only (real tiered pricing verified at ai.google.dev/pricing, incl.
  the >200k-input-token rate jump a single default-resolution video crosses
  around 13 minutes in), worth it for quality. Falls back through a chain of
  current Flash models, then Google's own always-current "-latest" aliases,
  then (best-effort) anything newer it can discover via the API. Immediately
  skips (no wasted retries) any model that's permanently unavailable to this
  key (403/404) or rate-limited (429, with a longer backoff) - only genuinely
  transient errors get retried on the same model. Override the whole chain
  with --model.
- Adapts the prompt for short-form video (Shorts/Reels) so a 30-second clip
  doesn't get padded out with empty tables to look like a full report.
- Handles long videos automatically (see above), splitting only when
  necessary and only at natural pauses, with resumable downloads and
  per-part checkpointing so an interrupted run doesn't restart from zero.
- Identifies distinct speakers (by number, or by name if stated/shown) and
  tags who-said-what when more than one person talks - no extra dependency,
  just an extended prompt since Gemini already processes audio+video jointly.
- Caches by video identity (YouTube ID, other-site ID, or local file
  path+size+time) so re-running the same source is instant and free; --force
  to redo anyway. --search finds a past summary by title or content.
- Prints an approximate cost estimate before a run and the actual token
  usage/cost after, using Gemini's own usage_metadata (labeled approximate -
  verify current pricing at ai.google.dev/pricing).
- --lang / config.json's "language" sets the summary's output language.
- A lightweight consistency check runs after merging a long video's parts
  (flagged as "Merge QA Notes" if anything looks incomplete or contradictory);
  a cheap structural check runs on every single-pass summary to warn if an
  expected section is missing.
- config.json (see config.example.json) sets defaults for model, out_dir,
  language and cache_dir instead of retyping flags every run.
- A small GUI (RUN_VIDEO_SUMMARY_GUI.bat) for pasting a URL or picking a file
  without a console prompt - plain tkinter, no extra dependencies.
- For YouTube sources, timestamps in the summary become clickable deep links
  back into the video (e.g. jump straight to 12:34).
- Cleans up files it uploads to the Gemini File API (and any temp download)
  after use.

The API key is read from GEMINI_API_KEY and is not stored in the script.
Do not commit the key to GitHub.
