import os, sys, re, time, argparse, tempfile, shutil, subprocess, json, hashlib, threading, ast
from pathlib import Path
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
    _PACIFIC = ZoneInfo("America/Los_Angeles")
except Exception:
    # Needs the `tzdata` package (pip install tzdata) for the IANA database
    # on Windows, where it isn't bundled with Python. Falls back to a local-
    # midnight approximation below if it's ever missing on some machine.
    _PACIFIC = None
from google import genai
from google.genai import types

# Windows consoles (and non-console hosts like redirected pipes or Task
# Scheduler) sometimes give Python's stdout/stderr an 'ascii' or legacy
# code-page encoding. Any print() of an API error, video title, or filename
# containing a non-ASCII character (e.g. '｜') then crashes the whole
# run with UnicodeEncodeError. Force UTF-8 with lossy fallback instead of
# failing, so output is never the reason a run dies.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# Left empty on purpose: the free tier grants gemini-3.1-pro-preview a
# hard 0 quota (confirmed live -- every call returns 429 with
# "limit: 0, model: gemini-3.1-pro"), so trying it before Flash was pure
# wasted time, not a real fallback. Re-add a Pro model here only once
# billing is enabled for it (or a future Pro model ships with an actual
# free-tier allocation); until then Flash alone (MODEL_FALLBACK_CHAIN
# below) is what actually runs.
PRO_FALLBACK_CHAIN = []

# Tried in order; first one that actually answers wins. Lets the script
# "auto-upgrade" to a newer Flash model as Google ships one, without
# hard-failing if a given API key doesn't have access to it yet.
# gemini-2.5-flash/-lite were dropped after a live run confirmed Google has
# retired them (404 "no longer available to new users", recommending
# gemini-3.6-flash / gemini-3.5-flash-lite instead). The "-latest" aliases
# are Google-maintained rolling pointers to a current Flash model, kept last
# as an always-current safety net if every pinned version above fails.
MODEL_FALLBACK_CHAIN = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".mpeg", ".mpg", ".m4v", ".3gp", ".ts", ".flv"}

# Google's documented ceiling for a 1M-context Flash model: ~1 hour of video
# at default/high resolution, ~3 hours at low resolution. These stay under
# that with a safety margin for prompt+response overhead and estimate slop.
SINGLE_PASS_DEFAULT_RES_MAX_SEC = 50 * 60
SINGLE_PASS_LOW_RES_MAX_SEC = 165 * 60
# Target length per chunk when a video is too long even for one low-res pass.
# Kept at/under the default-resolution ceiling so each chunk still gets full
# visual detail rather than compounding low-res + chunking degradation.
CHUNK_TARGET_SEC = 45 * 60
# How far to search around an ideal chunk boundary for a natural pause.
SILENCE_SEARCH_WINDOW_SEC = 3 * 60
# Matches short conversational/topic pauses (the user's own "1-2 second gap"
# benchmark) without tripping on ordinary mid-sentence breathing pauses.
SILENCE_MIN_DURATION = 0.6
SILENCE_NOISE_DB = "-30dB"

# Rough tokens/sec Google publishes for video at each resolution tier, used
# only for the upfront cost ESTIMATE (the after-the-fact usage report uses
# the real usage_metadata from the API instead).
DEFAULT_RES_TOKENS_PER_SEC = 258
LOW_RES_TOKENS_PER_SEC = 66
PROMPT_OVERHEAD_TOKENS = 500
ESTIMATED_OUTPUT_TOKENS_SINGLE = 3000
ESTIMATED_OUTPUT_TOKENS_CHUNK = 1200
ESTIMATED_OUTPUT_TOKENS_MERGE = 3500

# Approximate USD per 1,000,000 tokens. Each entry is a list of
# (input_token_threshold, input_price, output_price) tiers, tried in order --
# the first tier whose threshold covers this call's input token count
# applies; threshold=None means "no ceiling, always matches" (the flat-rate
# Flash tiers). Google prices gemini-2.5-pro and gemini-3.1-pro-preview
# differently above/below a 200k-input-token prompt (confirmed at
# ai.google.dev/gemini-api/docs/pricing) -- a single default-resolution
# video crosses 200k tokens around ~13 minutes in, so this genuinely matters
# for Pro cost estimates, not just a rounding nicety. Best-effort and may go
# stale -- a model not listed here reports cost as "unknown" rather than
# guessing. Verify at ai.google.dev/gemini-api/docs/pricing.
PRICING = {
    "gemini-3.1-pro-preview": [(200_000, 2.00, 12.00), (None, 4.00, 18.00)],
    "gemini-2.5-pro": [(200_000, 1.25, 10.00), (None, 2.50, 15.00)],
    "gemini-3.8-flash": [(None, 0.75, 3.75)],
    "gemini-3.7-flash": [(None, 0.75, 3.75)],  # no distinct published rate found; approximated from 3.8
    "gemini-3.6-flash": [(None, 0.75, 3.75)],  # approximated from 3.8; not individually confirmed
    "gemini-3.5-flash-lite": [(None, 0.05, 0.20)],  # approximated from the 2.5-flash-lite tier it replaced
    "gemini-3.5-flash": [(None, 0.30, 2.50)],  # approximated from the 2.5-flash tier
}

# Google's published free-tier per-model request/token/day limits. Same
# best-effort spirit as PRICING above -- these are tier- and time-dependent
# and WILL go stale; verify at ai.google.dev/gemini-api/docs/rate-limits.
# A model not listed here is treated as "unknown headroom" (never blocks
# proactive key selection on data we don't actually have).
RATE_LIMITS = {
    "gemini-3.8-flash": {"rpm": 10, "tpm": 250_000, "rpd": 250},
    "gemini-3.7-flash": {"rpm": 10, "tpm": 250_000, "rpd": 250},
    "gemini-3.6-flash": {"rpm": 10, "tpm": 250_000, "rpd": 250},
    "gemini-3.5-flash": {"rpm": 10, "tpm": 250_000, "rpd": 250},
    "gemini-3.5-flash-lite": {"rpm": 15, "tpm": 250_000, "rpd": 1000},
}

CATEGORIES = [
    "Trading & Finance",
    "Tech & Programming",
    "Tutorial",
    "News & Commentary",
    "Entertainment",
    "Other",
]

DEFAULT_CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "GeminiVideoSummarizer"

# Guards concurrent writes to library.jsonl, history_log.jsonl and
# usage_ledger.json -- only matters once the GUI's parallel workers (see
# KeyRotator/KeyCursor below) can hit these from more than one thread.
_IO_LOCK = threading.Lock()

SECTIONS_BLOCK = r"""# 1. Executive Summary
# 2. Full Chronological Summary
Cover the entire video with HH:MM:SS timestamps.
# 3. Key Concepts
# 4. Technical Details
Capture algorithms, parameters, settings, formulas, code, tools, APIs and procedures.
# 5. Important Numbers / Parameters / Settings
Table: Timestamp | Item | Value | Context
# 6. Visual Information
Capture important information shown on screen.
# 7. Step-by-Step Procedures
# 8. Claims and Evidence
Table: Timestamp | Claim | Evidence provided | Confidence
# 9. Unclear / Unverified Claims
Do not fact-check externally unless asked.
# 10. Actionable Takeaways
# 11. Relevance / Useful Information
Identify useful information for technical research or any development,
without forcing relevance.
# 12. Final Condensed Summary
# 13. Speakers
If more than one person speaks, identify each as Speaker 1, Speaker 2, etc.
(or by name if stated or shown on-screen), with an approximate share of the
video they speak in and their apparent role. Where clear, tag speaker
attribution inline in the Full Chronological Summary and Claims and Evidence
sections (e.g. "[Speaker 1]"). If there is only one speaker, or none (e.g.
music/silent), write "N/A".
# 14. Risk Flags
For financial or trading-strategy content, flag unrealistic return/profit
claims, missing risk disclosure, backtest/curve-fitting language, and
survivorship-bias framing, citing the specific claim and timestamp. For
non-financial videos, write "N/A"."""

HEADER_BLOCK_INSTRUCTIONS = r"""At the very first lines of your response, output exactly, each on its own line:
TITLE: <a short, accurate title for this video, max 12 words>
CATEGORY: <exactly one of: """ + ", ".join(CATEGORIES) + r"""> (pick the single best fit)
TAGS: <3 to 6 short, comma-separated topic keywords>
Then a blank line, then continue with the sections below."""

PROMPT_TEMPLATE = r"""
""" + HEADER_BLOCK_INSTRUCTIONS + r"""

Analyze the ENTIRE uploaded video, including audio and important visual
information. Do not summarize only the transcript.
{source_context}
Produce:
{sections}

Rules:
- Cover the entire video from start to end, including the very last moments.
- Do not add generic filler, restate the same point across multiple
  sections, or write boilerplate transition sentences -- for any video, not
  only short-form ones.
- If this is a short-form video (e.g. a YouTube Short, Reel, or a clip under
  roughly 3 minutes), keep every section concise and do not pad tables or
  lists to look complete — write "N/A" or one short line where a section
  genuinely does not apply.
- Never invent facts, timestamps, settings or conclusions.
- Distinguish EXPLICITLY STATED, VISUALLY OBSERVED and INFERENCE.
- Say "unclear" instead of guessing.
- Quote exact numbers, formulas, parameter values and settings verbatim --
  do not paraphrase or round them.
- If a spoken number or claim conflicts with what is shown on screen, report
  both and flag the discrepancy explicitly rather than picking one.
- Report claims -- especially performance/return claims in financial or
  trading content -- exactly as stated, without adopting promotional
  language; describe them as claims, not as verified fact.
- Preserve important terminology, numbers, formulas, settings, code and examples.
- Pay special attention to charts, code, tables, demonstrations, UI and diagrams.
- Before answering, verify that the whole video was covered, start to finish.
{language_line}"""

CHUNK_NOTES_PROMPT_TEMPLATE = r"""
This is part {idx} of {total} of a longer video. This clip corresponds to the
absolute time range starting at {start_hms} in the full video (it does NOT
start at 00:00:00 of the full video).
{recap_block}
Extract dense, structured notes from this clip's ENTIRE audio and visual
content. This is a working note, not a polished report — it will be merged
with the other parts later, so do not write an executive summary or a final
condensed summary here.

Cover, for this clip only:
- Key concepts discussed.
- Technical details: algorithms, parameters, settings, formulas, code, tools, APIs, procedures.
- Important numbers/parameters/settings, as a table: Timestamp | Item | Value | Context.
- Important visual/on-screen information (charts, code, UI, diagrams, tables).
- Step-by-step procedures shown or described.
- Claims made and evidence given, as a table: Timestamp | Claim | Evidence | Confidence.
- Anything unclear or unverified — say so, don't guess.
- Who is speaking, if more than one person (Speaker 1/2/... or name if stated/shown).

Rules:
- Every timestamp you cite must be an ABSOLUTE position in the FULL video:
  add {start_hms} as an offset to whatever moment you observe in this clip,
  and report the result as HH:MM:SS.
- Never invent facts, timestamps, settings or conclusions.
- Distinguish EXPLICITLY STATED, VISUALLY OBSERVED and INFERENCE.
{language_line}
End your response with exactly one line, on its own:
RECAP: <one or two sentences on the open topic/context at the end of this clip,
so the next part can continue with continuity>
"""

MERGE_PROMPT_TEMPLATE = r"""
Below are structured notes covering one long video, extracted in {total}
sequential parts (already in order, covering the full video start to finish,
with absolute HH:MM:SS timestamps already applied). Combine them into ONE
unified report. Do not mention that the video was processed in parts.
Deduplicate anything repeated across part boundaries, and reconcile numbered
lists/tables that continue across parts into single continuous ones. Preserve
every timestamp, number, formula, setting and claim exactly as given below —
never invent anything beyond what appears in the notes.

""" + HEADER_BLOCK_INSTRUCTIONS + r"""

Produce:
{sections}

Rules:
- Never invent facts, timestamps, settings or conclusions beyond the notes below.
- Distinguish EXPLICITLY STATED, VISUALLY OBSERVED and INFERENCE where the notes indicate it.
- Say "unclear" instead of guessing.
- Quote exact numbers, formulas, parameter values and settings verbatim --
  do not paraphrase or round them.
- Report claims -- especially performance/return claims in financial or
  trading content -- exactly as stated, without adopting promotional
  language; describe them as claims, not as verified fact.
- Do not add generic filler, restate the same point across multiple
  sections, or write boilerplate transition sentences.
{language_line}
NOTES:
{combined_notes}
"""

MERGE_QA_PROMPT = r"""
Below is a final report, followed by the original structured notes it was
built from. Check ONLY: does the report fully and accurately reflect the
notes, with no clear omissions or contradictions? If everything looks
consistent and complete, respond with exactly: OK
Otherwise, list only the specific omissions or contradictions you find,
briefly, one per line. Do not repeat or rewrite the report.

REPORT:
{report}

NOTES:
{combined_notes}
"""

YOUTUBE_ID_RE = re.compile(
    r"(?:youtube\.com/watch\?v=|youtube\.com/shorts/|youtu\.be/|"
    r"youtube\.com/embed/|youtube\.com/live/|m\.youtube\.com/watch\?v=)"
    r"([A-Za-z0-9_-]{6,})"
)

HEADER_LINE_RE = re.compile(r"^(TITLE|CATEGORY|TAGS):\s*(.*)$", re.I)


def normalize_youtube_url(url: str):
    m = YOUTUBE_ID_RE.search(url)
    return f"https://www.youtube.com/watch?v={m.group(1)}" if m else None


def is_url(s: str) -> bool:
    return bool(re.match(r"^https?://", s, re.I))


def sanitize_filename(s: str, fallback: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"[^A-Za-z0-9 _-]+", "", s).strip()
    s = re.sub(r"\s+", "_", s)
    return (s[:60] or fallback)


def is_curated_playlist_id(playlist_id) -> bool:
    """True only for an actual user-curated playlist id (YouTube's "PL..."
    prefix). Confirmed live against yt-dlp: a channel's "videos"/"shorts"/etc.
    tab also comes back as a synthetic `_type: playlist` with its OWN id set
    to the raw channel id (`UC...`), not a `UU...`-prefixed "uploads"
    playlist id as might be assumed -- so channel tabs must be excluded by
    requiring the "PL" prefix, not by excluding "UU"."""
    return bool(playlist_id) and str(playlist_id).startswith("PL")


def folder_name_for(channel, playlist_title, playlist_id, is_url_source: bool) -> str:
    """One folder per channel, or per channel+playlist when a real, curated
    playlist is known (see is_curated_playlist_id) -- a channel's own videos
    tab is just channel-only, not a playlist the user asked to group by."""
    is_real_playlist = is_curated_playlist_id(playlist_id)
    if channel and playlist_title and is_real_playlist:
        return f"{sanitize_filename(channel, 'Channel')} - [{sanitize_filename(playlist_title, 'Playlist')}]"
    if channel:
        return sanitize_filename(channel, "Channel")
    if is_url_source:
        return "Unsorted"
    return "Local Files"


def resolve_base_dir(source: str, out_dir, folder: str) -> Path:
    default_root = Path.cwd() if is_url(source) else Path(source).resolve().parent
    return (out_dir or default_root) / "summaries" / folder


def fmt_hms(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _language_line(language: str) -> str:
    if not language or language.strip().lower() == "english":
        return ""
    return f"\nWrite the entire response in {language}.\n"


def extract_header_fields(text: str):
    """Pulls leading TITLE:/CATEGORY:/TAGS: lines off the top of a model
    response. Returns (fields_dict, remaining_body). Tolerant of a model
    omitting a line -- callers must not assume any key is present."""
    if not text or not text.strip():
        return {}, text or ""
    lines = text.strip("\n").splitlines()
    fields = {}
    i = 0
    while i < len(lines):
        m = HEADER_LINE_RE.match(lines[i].strip())
        if not m:
            break
        fields[m.group(1).upper()] = m.group(2).strip()
        i += 1
    body = "\n".join(lines[i:]).lstrip("\n")
    return fields, body


class UsageTracker:
    def __init__(self):
        self.prompt_tokens = 0
        self.output_tokens = 0
        self.calls = 0

    def add(self, response):
        u = getattr(response, "usage_metadata", None)
        if not u:
            return
        self.prompt_tokens += getattr(u, "prompt_token_count", 0) or 0
        self.output_tokens += getattr(u, "candidates_token_count", 0) or 0
        self.calls += 1


def price_for(model: str):
    for key, price in PRICING.items():
        if key in model:
            return price
    return None


def rate_limit_for(model: str):
    for key, limits in RATE_LIMITS.items():
        if key in (model or ""):
            return limits
    return None


def parse_quota_error(e):
    """Best-effort extraction of (quota_id, quota_value, retry_delay_seconds,
    is_per_day) straight from a Gemini API 429 error body. Google's own
    response already names the exact quota metric it enforced, the exact
    numeric limit, and exactly how long to wait -- always prefer that over
    any hardcoded guess (the RATE_LIMITS table above is only a fallback for
    before we've ever seen a real violation). Returns None if the error
    doesn't parse this way (different error shape, future SDK change,
    etc.); callers must tolerate None."""
    s = str(e)
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        data = ast.literal_eval(m.group(0))
    except (ValueError, SyntaxError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        err = data.get("error", data)
        details = err.get("details") or []
        quota_id = quota_value = None
        for d in details:
            for v in (d.get("violations") or []):
                quota_id = v.get("quotaId")
                qv = v.get("quotaValue")
                try:
                    quota_value = int(qv) if qv is not None else None
                except (TypeError, ValueError):
                    quota_value = None
                break
            if quota_id:
                break
        retry_delay = None
        for d in details:
            rd = d.get("retryDelay")
            if rd:
                rm = re.match(r"([\d.]+)s", str(rd))
                if rm:
                    retry_delay = float(rm.group(1))
        if not quota_id and retry_delay is None:
            return None
        return {
            "quota_id": quota_id,
            "quota_value": quota_value,
            "retry_delay": retry_delay,
            "is_per_day": bool(quota_id) and "perday" in quota_id.lower(),
        }
    except Exception:
        return None


def discover_api_keys():
    """Scans GEMINI_API_KEY, GEMINI_API_KEY_2, GEMINI_API_KEY_3, ... with no
    upper bound -- stops at the first missing number, so newly added keys
    are picked up automatically on the next run as long as the numbering
    stays contiguous (no gaps)."""
    # 2026-10-03: no longer stops at the first numbering gap (GEMINI_API_KEY_9 with no _8 was silently ignored).
    # Reads GEMINI_API_KEY and every GEMINI_API_KEY_<n>, in numeric order, skipping blanks and exact duplicates.
    found = []
    first = os.environ.get("GEMINI_API_KEY")
    if first:
        found.append((1, first))
    for name, val in os.environ.items():
        m = re.fullmatch(r"GEMINI_API_KEY_(\d+)", name)
        if m and val:
            found.append((int(m.group(1)), val))
    keys = []
    for _, k in sorted(found, key=lambda t: t[0]):
        if k not in keys:
            keys.append(k)
    return keys


def _next_quota_reset():
    """Google resets Gemini API free-tier daily (RPD) quotas at exactly
    00:00 America/Los_Angeles -- confirmed against Google's own docs, not
    a fixed UTC offset (Pacific alternates PST/PDT across the year, so a
    fixed offset would drift by an hour twice a year). Needs the `tzdata`
    package for the IANA database on Windows. Falls back to a local-midnight
    approximation if that's ever missing on some machine -- self-correcting
    either way, since the reactive 429 path re-marks a key dead if a retry
    turns out to be premature."""
    if _PACIFIC is not None:
        now_pt = datetime.now(_PACIFIC)
        return datetime.combine(now_pt.date() + timedelta(days=1), datetime.min.time(), tzinfo=_PACIFIC)
    now = datetime.now(timezone.utc).astimezone()
    return datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo)


def estimate_cost(model: str, input_tokens: float, output_tokens: float):
    tiers = price_for(model or "")
    if not tiers:
        return None
    for threshold, in_price, out_price in tiers:
        if threshold is None or input_tokens <= threshold:
            return (input_tokens / 1_000_000) * in_price + (output_tokens / 1_000_000) * out_price
    return None


def estimate_run_tokens(duration: float, plan: str, n_chunks: int = 1):
    if plan == "chunked":
        input_tokens = duration * DEFAULT_RES_TOKENS_PER_SEC + n_chunks * PROMPT_OVERHEAD_TOKENS
        output_tokens = n_chunks * ESTIMATED_OUTPUT_TOKENS_CHUNK + ESTIMATED_OUTPUT_TOKENS_MERGE
    else:
        tps = LOW_RES_TOKENS_PER_SEC if plan == "single_low" else DEFAULT_RES_TOKENS_PER_SEC
        input_tokens = (duration or 0) * tps + PROMPT_OVERHEAD_TOKENS
        output_tokens = ESTIMATED_OUTPUT_TOKENS_SINGLE
    return input_tokens, output_tokens


# ---------------------------------------------------------------------------
# Multi-key rotation: usage ledger, rotator, cursor
# ---------------------------------------------------------------------------

class UsageLedger:
    """Tracks real per-key, per-model usage (request timestamps + token
    counts), persisted to disk, so key selection can be usage-aware instead
    of blind round-robin. Best-effort: Google doesn't expose a live
    remaining-quota endpoint for the Gemini API, so this only knows what
    THIS tool has actually sent, checked against the approximate
    RATE_LIMITS table above -- never a live "remaining quota" figure."""

    def __init__(self, path: Path):
        self.path = path
        self._fps = []
        self._inflight = {}                      # (key fingerprint, model) -> start times of requests still running
        self._inflight_lock = threading.Lock()
        self._data = self._load()

    # 2026-10-03: in-flight tracking. With parallel workers every worker used to see the SAME "best" key (usage is only recorded
    # when a request FINISHES), so they all hit it at once and tripped the per-minute limit. A key now counts as busy while one of
    # our requests is running on it; an unreported request expires after 5 minutes so a crash can never block a key forever.
    def reserve(self, key_idx, model):
        with self._inflight_lock:
            lst = self._inflight.setdefault((self._fp(key_idx), model), [])
            now = time.time()
            lst[:] = [t for t in lst if now - t < 300]
            lst.append(now)

    def release(self, key_idx, model):
        with self._inflight_lock:
            lst = self._inflight.get((self._fp(key_idx), model), [])
            if lst:
                lst.pop(0)

    def inflight(self, key_idx, model):
        with self._inflight_lock:
            lst = self._inflight.get((self._fp(key_idx), model), [])
            now = time.time()
            lst[:] = [t for t in lst if now - t < 300]
            return len(lst)

    def set_keys(self, keys):
        """2026-10-03: usage / dead-marks are stored per KEY FINGERPRINT, not per list position, so adding, removing or
        reordering keys can never blame the wrong key. (Old position-based data is discarded on first load.)"""
        import hashlib
        self._fps = [hashlib.sha256(k.encode("utf-8")).hexdigest()[:12] for k in keys]

    def _fp(self, key_idx):
        return self._fps[key_idx] if 0 <= key_idx < len(self._fps) else str(key_idx)

    def _load(self):
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {"_v": 2}
            if d.get("_v") != 2:
                # old position-based ledger: keep only the learned per-model limits (model-level, still valid)
                try:
                    self.path.with_name(self.path.name + ".bak_v1").write_text(json.dumps(d), encoding="utf-8")
                except OSError:
                    pass
                return {"_v": 2, "_learned": d.get("_learned", {})}
            return d
        return {"_v": 2}

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data), encoding="utf-8")
        except OSError:
            pass

    def _entries(self, key_idx: int, model: str):
        return self._data.setdefault(self._fp(key_idx), {}).setdefault(model, [])

    def record(self, key_idx: int, model: str, tokens: int):
        self.release(key_idx, model)
        with _IO_LOCK:
            entries = self._entries(key_idx, model)
            entries.append([time.time(), tokens])
            cutoff = time.time() - 86400
            entries[:] = [e for e in entries if e[0] >= cutoff]
            self._save()

    def learn_limit(self, model: str, quota_id, quota_value):
        """Replaces a guessed RATE_LIMITS entry with the real number Google
        just told us it's enforcing, the first time we actually see it."""
        if not model or not quota_id or quota_value is None:
            return
        field = "rpd" if "perday" in quota_id.lower() else ("tpm" if "token" in quota_id.lower() else "rpm")
        with _IO_LOCK:
            learned = self._data.setdefault("_learned", {})
            entry = learned.setdefault(model, {})
            if entry.get(field) != quota_value:
                entry[field] = quota_value
                self._save()

    def limits_for(self, model: str):
        base = rate_limit_for(model) or {}
        with _IO_LOCK:
            learned = self._data.get("_learned", {}).get(model)
        if learned:
            merged = dict(base)
            merged.update(learned)
            return merged
        return base or None

    def mark_dead_until_reset(self, key_idx: int, model: str):
        """A confirmed PER-DAY quota violation for this exact key+model:
        remember it so nothing retries this combination again until the
        daily quota resets, instead of rotating back into a key we already
        know is dead for the rest of today."""
        with _IO_LOCK:
            dead = self._data.setdefault("_dead_until", {})
            dead[f"{self._fp(key_idx)}:{model}"] = _next_quota_reset().isoformat()
            self._save()

    def is_dead(self, key_idx: int, model: str) -> bool:
        with _IO_LOCK:
            until = self._data.get("_dead_until", {}).get(f"{self._fp(key_idx)}:{model}")
        if not until:
            return False
        try:
            until_dt = datetime.fromisoformat(until)
        except ValueError:
            return False
        now = datetime.now(until_dt.tzinfo) if until_dt.tzinfo else datetime.now()
        return now < until_dt

    def mark_key_dead(self, key_idx: int, reason: str = ""):
        """A confirmed key-wide auth failure (401 UNAUTHENTICATED, e.g. a
        deleted/disabled service account behind the API key): unlike a
        per-day quota hit, this key will never work again for ANY model,
        not just the one being called when it happened, and it won't come
        back at the next quota reset either. Persisted to disk so a dead
        key stays skipped across runs too, instead of every single call
        forever burning one full rotation slot re-discovering it's dead."""
        with _IO_LOCK:
            dead = self._data.setdefault("_dead_keys", {})
            if self._fp(key_idx) not in dead:
                dead[self._fp(key_idx)] = {"since": time.time(), "reason": reason[:200]}
                self._save()

    def is_key_dead(self, key_idx: int) -> bool:
        # 2026-10-03: a dead-key mark now expires after 24 h (it used to be permanent, so a fixed key stayed blocked forever)
        with _IO_LOCK:
            d = self._data.get("_dead_keys", {}).get(self._fp(key_idx))
        return bool(d) and (time.time() - d.get("since", 0)) < 86400

    def effectively_dead(self, key_idx: int, model: str) -> bool:
        """True if this key has NO chance of succeeding for this model right
        now, for either reason: a confirmed per-day quota knockout on this
        model specifically, or the key itself being wholly invalid. Used to
        fail a call fast, without spending an attempt (and a backoff sleep)
        proving what the ledger already knows."""
        return self.is_dead(key_idx, model) or self.is_key_dead(key_idx)

    def has_headroom(self, key_idx: int, model: str):
        """True/False if we can judge it; None ("unknown") if we have no
        limit data at all for this model -- unknown is always treated as
        headroom, never blocking on data we don't have."""
        if self.is_dead(key_idx, model) or self.is_key_dead(key_idx):
            return False
        limits = self.limits_for(model)
        if not limits:
            return None
        with _IO_LOCK:
            entries = list(self._entries(key_idx, model))
        now = time.time()
        last_min = [e for e in entries if now - e[0] <= 60]
        last_day = [e for e in entries if now - e[0] <= 86400]
        busy = self.inflight(key_idx, model)
        if busy >= 1:
            return False                       # one of our own requests is already running on this key: use an idle key
        rpm = len(last_min) + busy
        tpm = sum(e[1] for e in last_min)
        rpd = len(last_day) + busy
        if (rpm >= limits.get("rpm", float("inf")) or tpm >= limits.get("tpm", float("inf"))
                or rpd >= limits.get("rpd", float("inf"))):
            return False
        return True

    def oldest_expiry(self, key_idx: int, model: str):
        """Seconds until the oldest in-window (60s) entry ages out -- used
        to pick 'closest to freeing up' when no key currently has headroom."""
        with _IO_LOCK:
            entries = list(self._entries(key_idx, model))
        now = time.time()
        last_min = [e for e in entries if now - e[0] <= 60]
        if not last_min:
            return 0
        return max(0, 60 - (now - min(e[0] for e in last_min)))


class KeyRotator:
    """Holds the shared genai.Client per configured API key, plus the usage
    ledger. Sequential CLI runs and parallel GUI workers each get their own
    KeyCursor (see .cursor()) over this shared state -- a cursor's current-
    key index is never shared across threads."""

    def __init__(self, keys, cache_dir: Path):
        if not keys:
            raise ValueError("No API keys provided")
        seen = set()
        for k in keys:
            if k in seen:
                print("Warning: two configured API keys are identical -- "
                      "rotation will not help for that pair.")
            seen.add(k)
        self.keys = keys
        # Without an explicit timeout the underlying HTTP client will wait
        # forever on a connection that hangs (TCP accepted, server never
        # responds) -- confirmed live: a run sat with zero log output for
        # 4+ minutes on what should have been a 40s backoff sleep, meaning
        # the actual API call itself was stuck, not the retry logic. 20
        # minutes is generous enough for a real long-video analysis call
        # (Google's own ceiling is ~1hr of video at default res, ~2.75hr
        # at low res, but the call itself -- watching + writing a summary
        # -- normally finishes well under that) while guaranteeing a dead
        # connection eventually raises so call_with_retries' (now-capped)
        # backoff can actually run instead of the process just sitting
        # there with no visible error and nothing to recover.
        http_options = types.HttpOptions(timeout=20 * 60 * 1000)
        self.clients = [genai.Client(api_key=k, http_options=http_options) for k in keys]
        self.ledger = UsageLedger(cache_dir / "usage_ledger.json")
        self.ledger.set_keys(keys)

    def cursor(self, start: int = 0):
        return KeyCursor(self, start)


class KeyCursor:
    """A single, non-shared 'current key' pointer over a KeyRotator's
    clients. Never share one across threads."""

    def __init__(self, rotator: KeyRotator, start: int = 0):
        self.rotator = rotator
        self.n = len(rotator.clients)
        self.idx = start % self.n

    @property
    def client(self):
        return self.rotator.clients[self.idx]

    def set_start(self, n: int):
        self.idx = n % self.n

    def record_usage(self, model: str, tokens: int):
        self.rotator.ledger.record(self.idx, model, tokens)

    def pick_available(self, model: str):
        """Usage-aware selection: prefer a key with confirmed headroom for
        `model`; among ties, round-robin from the current index; if none
        have headroom, pick whichever frees up soonest rather than stalling."""
        if self.n == 1:
            return
        led = self.rotator.ledger
        order = [(self.idx + i) % self.n for i in range(self.n)]
        for i in order:
            if led.has_headroom(i, model) is not False:
                if i != self.idx:
                    print(f"  Switching to key #{i + 1} (more headroom for {model}).")
                self.idx = i
                led.reserve(self.idx, model)
                return
        # nothing idle: take the key with the fewest of our requests in flight, then the one that frees up soonest
        usable = [i for i in order if not led.effectively_dead(i, model)] or order
        best = min(usable, key=lambda i: (led.inflight(i, model), led.oldest_expiry(i, model)))
        if best != self.idx:
            print(f"  All keys busy or near limit for {model}; switching to key #{best + 1}.")
        self.idx = best
        led.reserve(self.idx, model)

    def rotate(self):
        self.idx = (self.idx + 1) % self.n
        return self.client


class _FixedCursor:
    """Wraps one already-chosen client so calls tied to an uploaded file
    (which only exists under that one key's project) can go through
    call_with_retries without any risk of rotating to a different key."""

    n = 1

    def __init__(self, rotator: KeyRotator, key_idx: int):
        self.rotator = rotator
        self.idx = key_idx

    @property
    def client(self):
        return self.rotator.clients[self.idx]

    def rotate(self):
        return self.client

    def pick_available(self, model):
        pass

    def record_usage(self, model, tokens):
        self.rotator.ledger.record(self.idx, model, tokens)


def call_with_retries(cursor, method_path, *args, attempts=3, backoff=5, rate_model=None, **kwargs):
    """Resolves `method_path` (e.g. 'files.upload', 'models.generate_content')
    against cursor.client fresh on every attempt, so a key rotation takes
    effect immediately. `cursor.n == 1` (a _FixedCursor, or a rotator with
    only one key) means "pinned" -- never rotates, just retries with
    backoff on the same key, matching the original single-key behavior
    exactly. `rate_model`, when given and more than one key exists, checks
    the usage ledger BEFORE the first attempt so the call starts on a key
    that actually has headroom instead of reacting only after a 429.

    On an actual 429, the error body is parsed for Google's own quota
    metric/value/retryDelay (parse_quota_error) so the ledger learns the
    real limit instead of trusting a possibly-stale guess. A confirmed
    PER-DAY violation marks that exact key+model dead until the quota
    resets, so it is never retried again this run (or later today) --
    without this, exhausting two keys on one model meant every subsequent
    call still burned a full rotation cycle re-discovering both were dead."""
    def _all_dead():
        return (rate_model and cursor.n > 1
                and all(cursor.rotator.ledger.effectively_dead(k, rate_model) for k in range(cursor.n)))

    if rate_model and cursor.n > 1:
        cursor.pick_available(rate_model)
        if _all_dead():
            raise RuntimeError(
                f"All {cursor.n} configured API keys are unusable for {rate_model} right now "
                f"(each is either out of daily quota or has invalid/disabled credentials) -- "
                f"not spending API calls proving that again; check the dead keys and/or wait "
                f"for the daily quota reset (midnight Pacific)."
            )
    last = None
    denied_keys = set()
    retry_delay_hint = None
    transient_wait_total = 0.0
    # 60s, not 5 min: a 503 ("high demand") on gemini-3.8-flash is a
    # Google-side capacity issue that key rotation can't fix (every key
    # hits the same overloaded model), and MODEL_FALLBACK_CHAIN's next
    # entries (3.7-flash, 3.6-flash, ...) are the SAME model family, not a
    # quality downgrade -- so failing over fast to a less-congested recent
    # Flash model beats sitting on a congested one for minutes at a time.
    TRANSIENT_WAIT_BUDGET = 60
    rotations_allowed = 1 if cursor.n == 1 else cursor.n
    max_attempts = attempts * rotations_allowed
    for i in range(max_attempts):
        fn = cursor.client
        for part in method_path.split("."):
            fn = getattr(fn, part)
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            last = e
            if rate_model and cursor.n > 1:
                cursor.rotator.ledger.release(cursor.idx, rate_model)   # this attempt is over: free the key
            # 2026-10-03: a 403 on TWO different keys means the VIDEO is inaccessible (members-only / private), not that the keys are
            # bad: fail this video fast instead of cycling every key and model on it (that burned quota on one video).
            if "403" in str(e) or "permission_denied" in str(e).lower():
                denied_keys.add(cursor.idx)
                if len(denied_keys) >= 2 or cursor.n == 1:
                    raise RuntimeError(f"403 PERMISSION_DENIED on {len(denied_keys)} key(s): the video is probably members-only or private ({e})") from e
            if cursor.n > 1 and (looks_like_rate_limit_error(e) or looks_like_permanent_error(e)):
                info = parse_quota_error(e) if looks_like_rate_limit_error(e) else None
                if info and rate_model:
                    cursor.rotator.ledger.learn_limit(rate_model, info.get("quota_id"), info.get("quota_value"))
                    if info.get("is_per_day"):
                        cursor.rotator.ledger.mark_dead_until_reset(cursor.idx, rate_model)
                if looks_like_key_dead_error(e):
                    cursor.rotator.ledger.mark_key_dead(cursor.idx, str(e))
                if info and info.get("retry_delay"):
                    retry_delay_hint = min(retry_delay_hint, info["retry_delay"]) if retry_delay_hint else info["retry_delay"]
                if _all_dead():
                    raise RuntimeError(
                        f"All {cursor.n} configured API keys are unusable for {rate_model} right now "
                        f"(each is either out of daily quota or has invalid/disabled credentials)."
                    ) from e
                print(f"  Key #{cursor.idx + 1} error ({e}); rotating to next key...")
                # Jump straight to the next key that isn't already a known
                # dead end for this model, instead of visiting every dead
                # key one-by-one (each a wasted network round trip) before
                # reaching one with an actual chance of succeeding.
                cursor.rotate()
                if rate_model:
                    cursor.pick_available(rate_model)
                if (i + 1) % cursor.n == 0 and i < max_attempts - 1:
                    wait = min(retry_delay_hint, 300) if retry_delay_hint else 15
                    print(f"  Cycled through all {cursor.n} keys without success; waiting {wait:.0f}s before trying again...")
                    time.sleep(wait)
                continue
            if looks_like_permanent_error(e):
                raise  # never retryable on this single key: this model/key combination will never succeed
            if i < max_attempts - 1:
                if looks_like_rate_limit_error(e):
                    info = parse_quota_error(e)
                    wait = min(info["retry_delay"], 300) if (info and info.get("retry_delay")) else min(30 * (2 ** i), 300)
                    print(f"  Rate limit hit ({e}); waiting {wait:.0f}s before retrying...")
                else:
                    if transient_wait_total >= TRANSIENT_WAIT_BUDGET:
                        print(f"  Transient error ({e}); already spent "
                              f"{transient_wait_total:.0f}s retrying this model, giving up on it now.")
                        raise
                    # Uncapped exponential backoff here was the actual cause
                    # of runs that looked "stuck": a persistent 503 (model
                    # overloaded) made this climb 40s -> 80s -> 160s ->
                    # 320s -> 640s -> ... with no ceiling, so a single call
                    # could end up sleeping for an hour+ before ever giving
                    # up. Now capped per-sleep AND by a total 5-minute
                    # budget across all transient retries in this call.
                    wait = min(backoff * (2 ** i), 60, TRANSIENT_WAIT_BUDGET - transient_wait_total)
                    transient_wait_total += wait
                    print(f"  Transient error ({e}); retrying in {wait:.0f}s...")
                time.sleep(wait)
    raise last


def _record_response(cursor, model, response, usage):
    if usage:
        usage.add(response)
    u = getattr(response, "usage_metadata", None)
    tokens = 0
    if u:
        tokens = (getattr(u, "prompt_token_count", 0) or 0) + (getattr(u, "candidates_token_count", 0) or 0)
    cursor.record_usage(model, tokens)


def wait_active(client, f, timeout=900):
    start = time.time()
    while True:
        s = getattr(getattr(f, "state", None), "name", str(getattr(f, "state", None)))
        print("File state:", s)
        if s == "ACTIVE":
            return f
        if s in ("FAILED", "ERROR"):
            raise RuntimeError("Gemini file processing failed: " + s)
        if time.time() - start > timeout:
            raise TimeoutError(f"Gemini file processing did not finish within {timeout}s.")
        time.sleep(5)
        f = client.files.get(name=f.name)


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def probe_duration(path: Path):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def url_metadata(url: str):
    """Best-effort (duration, title, id, extractor, channel, playlist_title,
    playlist_id) without downloading. Callers should pass the ORIGINAL,
    un-normalized source string so a `&list=...` param survives --
    normalize_youtube_url() strips it.

    `noplaylist` is forced for the main lookup so a lone video URL is never
    accidentally expanded into its whole playlist here -- but empirically
    (confirmed against a live yt-dlp call, not per any documented guarantee)
    `noplaylist` also wipes playlist_id/playlist_title from the returned info
    even when the URL carries `&list=...`. So when the URL has a list= param,
    a SEPARATE, non-noplaylist lookup (expand_playlist, extract_flat so it's
    cheap) resolves that playlist's identity first; the main noplaylist call
    still supplies duration/title/id for just the one video. This is what
    lets a video pasted individually (not via expand_sources) still resolve
    to its playlist's folder."""
    try:
        import yt_dlp
    except ImportError:
        return None, None, None, None, None, None, None
    channel = playlist_title = playlist_id = None
    if re.search(r"[?&]list=", url):
        _urls, channel, playlist_title, playlist_id = expand_playlist(url)
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noprogress": True, "noplaylist": True, **_cookie_opts()}) as ydl:
            info = ydl.extract_info(url, download=False)
        return (
            info.get("duration"), info.get("title"), info.get("id"), info.get("extractor"),
            channel or info.get("uploader") or info.get("channel"),
            playlist_title,
            playlist_id,
        )
    except Exception:
        return None, None, None, None, channel, playlist_title, playlist_id


def expand_playlist(url: str):
    """Returns (video_urls, channel, playlist_title, playlist_id) if `url` is
    a playlist/channel, else (None, None, None, None). channel/playlist_title
    come from the playlist/channel page itself, so they're fetched once per
    playlist rather than once per video."""
    try:
        import yt_dlp
    except ImportError:
        return None, None, None, None
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": "in_playlist", "noprogress": True, **_cookie_opts()}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception:
        return None, None, None, None
    if not info or info.get("_type") != "playlist":
        return None, None, None, None
    urls = []
    for e in info.get("entries") or []:
        if not e:
            continue
        u = e.get("url") or e.get("webpage_url")
        if u:
            urls.append(u)
    if not urls:
        return None, None, None, None
    channel = info.get("uploader") or info.get("channel")
    playlist_title = info.get("title")
    playlist_id = info.get("id")
    return urls, channel, playlist_title, playlist_id


def expand_sources(sources):
    """Returns a list of {"source", "channel", "playlist_title",
    "playlist_id"} dicts. The last three are populated only when `s` was
    itself a playlist/channel URL that got expanded -- a plain video URL
    (even one carrying &list=) passes through with them as None, and
    process_one() resolves its own channel/playlist from url_metadata()."""
    expanded = []
    for s in sources:
        if is_url(s):
            urls, channel, playlist_title, playlist_id = expand_playlist(s)
            if urls:
                print(f"Expanded playlist/channel into {len(urls)} video(s): {s}")
                is_real_playlist = is_curated_playlist_id(playlist_id)
                for u in urls:
                    expanded.append({
                        "source": u,
                        "channel": channel,
                        "playlist_title": playlist_title if is_real_playlist else None,
                        "playlist_id": playlist_id if is_real_playlist else None,
                    })
                continue
        expanded.append({"source": s, "channel": None, "playlist_title": None, "playlist_id": None})
    return expanded


def choose_plan(duration):
    """Returns 'single_default', 'single_low', 'chunked', or None (unknown duration)."""
    if duration is None:
        return None
    if duration <= SINGLE_PASS_DEFAULT_RES_MAX_SEC:
        return "single_default"
    if duration <= SINGLE_PASS_LOW_RES_MAX_SEC:
        return "single_low"
    return "chunked"


def looks_like_length_error(e) -> bool:
    """Google doesn't document a specific exception type/message for
    'video too long for context window', so this is a best-effort heuristic
    used only to decide whether a low-resolution retry is worth attempting."""
    s = str(e).lower()
    return any(k in s for k in (
        "token", "context length", "context window", "too long",
        "exceeds", "resource_exhausted", "invalid_argument", "too large",
    ))


def looks_like_rate_limit_error(e) -> bool:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code == 429:
        return True
    s = str(e).lower()
    return any(k in s for k in ("429", "resource_exhausted", "quota", "rate limit"))


def looks_like_permanent_error(e) -> bool:
    """401/403/404 mean this exact model-or-key combination will never work,
    no matter how many times we retry -- a discovered preview model this key
    can't access (403), or a retired model name (404, confirmed live: Google
    returns 404 NOT_FOUND with "no longer available to new users" for models
    it has sunset). Retrying wastes time for a guaranteed-repeat failure, so
    this is used to fail fast and move straight to the next model instead."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code in (401, 403, 404):
        return True
    s = str(e).lower()
    return any(k in s for k in (
        "403", "permission_denied", "does not have permission",
        "401", "unauthenticated", "api key not valid",
        "404", "not_found", "no longer available",
    ))


def looks_like_key_dead_error(e) -> bool:
    """Narrower than looks_like_permanent_error(): true only when the KEY
    ITSELF is unusable for every model (401 UNAUTHENTICATED -- e.g. the
    service account bound to this API key was deleted or disabled), as
    opposed to 403/404, which are typically model-specific (this key
    lacks access to one particular preview model, or that model was
    retired) and don't imply the key is bad for every other model too."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code == 401:
        return True
    s = str(e).lower()
    return any(k in s for k in (
        "401", "unauthenticated", "api key not valid",
        "account_state_invalid", "api key expired",
    ))


def detect_silences(path: Path, noise_db=SILENCE_NOISE_DB, min_dur=SILENCE_MIN_DURATION):
    cmd = ["ffmpeg", "-i", str(path), "-af", f"silencedetect=noise={noise_db}:d={min_dur}", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", proc.stderr)]
    return list(zip(starts, ends))


def pick_boundaries(duration, silences, target_len, search_window):
    n = max(1, round(duration / target_len))
    if n <= 1:
        return [0.0, duration]
    even_len = duration / n
    boundaries = [0.0]
    for i in range(1, n):
        ideal = i * even_len
        candidates = [
            (s + e) / 2 for s, e in silences
            if ideal - search_window <= (s + e) / 2 <= ideal + search_window
        ]
        chosen = min(candidates, key=lambda c: abs(c - ideal)) if candidates else ideal
        if chosen <= boundaries[-1] + 30 or chosen >= duration - 30:
            chosen = ideal  # guard against degenerate near-zero-length chunks
        boundaries.append(chosen)
    boundaries.append(duration)
    return boundaries


def cut_chunk(src: Path, start: float, end: float, out_path: Path):
    cmd = [
        "ffmpeg", "-y", "-ss", str(start), "-i", str(src),
        "-t", str(end - start), "-c", "copy", "-avoid_negative_ts", "make_zero",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def extract_recap(text: str):
    """Splits off a trailing 'RECAP: ...' line. Returns (clean_text, recap_str)."""
    lines = text.rstrip().splitlines()
    for i in range(len(lines) - 1, -1, -1):
        m = re.match(r"^RECAP:\s*(.+)$", lines[i].strip(), re.I)
        if m:
            clean = "\n".join(lines[:i]).rstrip()
            return clean, m.group(1).strip()
    return text, ""


def check_sections_present(text: str):
    expected = re.findall(r"^# (\d+)\.", SECTIONS_BLOCK, re.M)
    found = set(re.findall(r"^# (\d+)\.", text, re.M))
    return [n for n in expected if n not in found]


COOKIES_BROWSER = None   # e.g. "firefox", "edge", "chrome"  (--cookies-from-browser / config "cookies_from_browser")
COOKIES_FILE = None      # Netscape cookies.txt exported from a browser (--cookies-file / config "cookies_file")
_members_cache = {}


def _cookie_opts() -> dict:
    """yt-dlp options that make it act as the logged-in user, so members-only videos can be read. Empty when no cookies are configured."""
    if COOKIES_FILE:
        return {"cookiefile": str(COOKIES_FILE)}
    if COOKIES_BROWSER:
        name, _, prof = COOKIES_BROWSER.partition(":")   # "opera" or "opera:C:/path/to/profile folder"
        return {"cookiesfrombrowser": (name, prof) if prof else (name,)}
    return {}


def check_cookies() -> None:
    """Fail fast, with a plain message, if the configured browser cookies cannot be read (browser still open, wrong profile, encrypted store)."""
    if not (COOKIES_BROWSER or COOKIES_FILE):
        return
    try:
        import yt_dlp
        from yt_dlp.cookies import extract_cookies_from_browser
        if COOKIES_FILE:
            if not Path(COOKIES_FILE).exists():
                raise RuntimeError(f"cookies file not found: {COOKIES_FILE}")
            return
        name, _, prof = COOKIES_BROWSER.partition(":")
        jar = extract_cookies_from_browser(name, prof or None)
        n = sum(1 for c in jar if "youtube.com" in (c.domain or ""))
        if n == 0:
            raise RuntimeError("no YouTube cookies found in that profile: log in to YouTube there first")
        print(f"Browser login found ({n} YouTube cookies).")
    except Exception as e:
        msg = str(e)
        hint = ("Close the browser completely (also its tray icon) and run again, or export a cookies.txt and use --cookies-file."
                if "copy" in msg.lower() else "Check the browser name/profile, or export a cookies.txt and use --cookies-file.")
        raise SystemExit(f"Cannot read the browser login for members-only videos: {msg}"+chr(10)+hint)


def is_members_only(yt_url: str) -> bool:
    """True if this YouTube video is members-only (Gemini cannot read those by URL; they must be downloaded with the user's cookies and
    uploaded as a file). Only checked when cookies are configured; any failure counts as not members-only."""
    if not (COOKIES_BROWSER or COOKIES_FILE):
        return False
    if yt_url in _members_cache:
        return _members_cache[yt_url]
    res = False
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noprogress": True, "noplaylist": True, **_cookie_opts()}) as ydl:
            info = ydl.extract_info(yt_url, download=False)
        res = (info.get("availability") or "") in ("subscriber_only", "needs_auth", "premium_only")
    except Exception:
        res = False
    _members_cache[yt_url] = res
    return res


def download_with_ytdlp(url: str, out_dir: Path):
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError(
            "This link isn't YouTube, so it needs yt-dlp to download the video first.\n"
            'Install it with: py -m pip install -U yt-dlp'
        )
    ydl_opts = {
        "outtmpl": str(out_dir / "%(id)s.%(ext)s"),
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "noprogress": True,
        "restrictfilenames": True,
        **_cookie_opts(),
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info))
        if not path.exists():
            mp4 = path.with_suffix(".mp4")
            if mp4.exists():
                path = mp4
        return path, info.get("title")


def build_source(cursor, source: str, tmp_dir: Path, models):
    """Single-pass source prep only (never called for the chunked plan).
    Returns (content_part_or_file, display_source, title_hint, cleanup_fn,
    call_cursor). `call_cursor` is what the subsequent analysis call must
    use: the original rotating `cursor` for a YouTube URL (no file
    involved, free to rotate), or a cursor pinned to whichever single key
    the upload landed on (that file only exists under that key's project)."""
    if is_url(source):
        yt_url = normalize_youtube_url(source)
        if yt_url and is_members_only(yt_url):
            print("Members-only video: downloading with your browser login, then uploading the file...")
            source = yt_url
            yt_url = None
        if yt_url:
            part = types.Part(file_data=types.FileData(file_uri=yt_url))
            return part, yt_url, None, None, cursor
        print("Non-YouTube link detected; downloading with yt-dlp...")
        path, title = download_with_ytdlp(source, tmp_dir)
        print("Uploading:", path.name)
        f = call_with_retries(cursor, "files.upload", file=str(path), rate_model=models[0] if models else None)
        pinned = _FixedCursor(cursor.rotator, cursor.idx)
        f = wait_active(pinned.client, f)

        def cleanup():
            try:
                pinned.client.files.delete(name=f.name)
            except Exception:
                pass
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass

        return f, source, title, cleanup, pinned

    v = Path(source).resolve()
    print("Uploading:", v)
    f = call_with_retries(cursor, "files.upload", file=str(v), rate_model=models[0] if models else None)
    pinned = _FixedCursor(cursor.rotator, cursor.idx)
    f = wait_active(pinned.client, f)

    def cleanup():
        try:
            pinned.client.files.delete(name=f.name)
        except Exception:
            pass

    return f, str(v), v.stem, cleanup, pinned


def _source_context(is_youtube: bool, yt_url: str) -> str:
    if is_youtube:
        return (
            f"\nThe video source is this YouTube URL: {yt_url}\n"
            "Whenever you cite a moment, use HH:MM:SS. In the Key Concepts, "
            "Step-by-Step Procedures and Actionable Takeaways sections, also add a "
            f"clickable deep link right after the timestamp, formatted as "
            f"[HH:MM:SS]({yt_url}&t=<seconds>s).\n"
        )
    return "\n"


def generate_text(cursor, prompt: str, models, usage: "UsageTracker" = None):
    last_err = None
    for model in models:
        try:
            r = call_with_retries(cursor, "models.generate_content", model=model, contents=[prompt], rate_model=model)
            _record_response(cursor, model, r, usage)
            text = getattr(r, "text", None)
            if text:
                return text, model
            last_err = RuntimeError("Empty response")
        except Exception as e:
            last_err = e
            print(f"  {model} failed: {e}")
    raise RuntimeError(f"All models failed. Last error: {last_err}")


def generate_summary(cursor, part, is_youtube: bool, yt_url: str, models, resolution=None,
                      language: str = "English", usage: "UsageTracker" = None):
    ctx = _source_context(is_youtube, yt_url)
    prompt = PROMPT_TEMPLATE.format(source_context=ctx, sections=SECTIONS_BLOCK, language_line=_language_line(language))
    config = types.GenerateContentConfig(media_resolution=resolution) if resolution else None
    last_err = None
    for model in models:
        tag = f" ({resolution.name.lower()})" if resolution else ""
        try:
            print(f"Analyzing entire video with {model}{tag}...")
            kwargs = dict(model=model, contents=[part, prompt])
            if config:
                kwargs["config"] = config
            r = call_with_retries(cursor, "models.generate_content", rate_model=model, **kwargs)
            _record_response(cursor, model, r, usage)
            text = getattr(r, "text", None)
            if text:
                return text, model
            last_err = RuntimeError("Empty response")
        except Exception as e:
            last_err = e
            print(f"  {model} failed: {e}")
            if resolution != types.MediaResolution.MEDIA_RESOLUTION_LOW and looks_like_length_error(e):
                print("  Looks like a length/context error; retrying this model at low resolution...")
                try:
                    low_cfg = types.GenerateContentConfig(media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW)
                    r = call_with_retries(cursor, "models.generate_content", model=model, contents=[part, prompt],
                                           config=low_cfg, rate_model=model)
                    _record_response(cursor, model, r, usage)
                    text = getattr(r, "text", None)
                    if text:
                        return text, model
                except Exception as e2:
                    last_err = e2
                    print(f"  {model} (low res) also failed: {e2}")
    raise RuntimeError(f"All models failed. Last error: {last_err}")


def generate_chunk_summary(cursor, file_obj, models, start_sec: float, idx: int, total: int,
                            recap: str, language: str = "English", usage: "UsageTracker" = None):
    recap_block = f"Context carried over from the previous part: {recap}\n" if recap else ""
    prompt = CHUNK_NOTES_PROMPT_TEMPLATE.format(
        idx=idx, total=total, start_hms=fmt_hms(start_sec), recap_block=recap_block,
        language_line=_language_line(language),
    )
    last_err = None
    for model in models:
        try:
            print(f"  Analyzing part {idx}/{total} with {model}...")
            r = call_with_retries(cursor, "models.generate_content", model=model, contents=[file_obj, prompt], rate_model=model)
            _record_response(cursor, model, r, usage)
            text = getattr(r, "text", None)
            if text:
                return text, model
            last_err = RuntimeError("Empty response")
        except Exception as e:
            last_err = e
            print(f"  {model} failed: {e}")
    raise RuntimeError(f"All models failed on part {idx}. Last error: {last_err}")


# ---------------------------------------------------------------------------
# Config file
# ---------------------------------------------------------------------------

def load_config(script_dir: Path) -> dict:
    path = script_dir / "config.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"Warning: could not read config.json ({e}); ignoring it.")
        return {}


# ---------------------------------------------------------------------------
# Dynamic model discovery (additive-only: can never remove the safety net)
# ---------------------------------------------------------------------------

def discover_models(cursor, base_chain):
    try:
        listed = cursor.client.models.list()
        names = []
        for m in listed:
            name = (getattr(m, "name", "") or "").split("/")[-1]
            low = name.lower()
            if not name or ("flash" not in low and "pro" not in low):
                continue
            if any(bad in low for bad in ("embedding", "tts", "live", "image", "-8b", "vision", "audio", "omni")):
                continue
            names.append(name)
        extra = sorted({n for n in names if n not in base_chain}, reverse=True)
        # Appended, not prepended: the hardcoded chain is proven to work, while
        # discovery can surface preview/alias models this key has no access to.
        # Those get tried only as a last resort, never ahead of a known-good model.
        return base_chain + extra
    except Exception:
        return base_chain


# ---------------------------------------------------------------------------
# Cache / local library (also backs --search)
# ---------------------------------------------------------------------------

def library_path(cache_dir: Path) -> Path:
    return cache_dir / "library.jsonl"


def cache_key_for(source: str, is_youtube: bool, yt_url: str, meta_id, meta_extractor) -> str:
    if is_youtube:
        m = YOUTUBE_ID_RE.search(yt_url or source)
        return f"youtube:{m.group(1)}" if m else f"youtube:{yt_url or source}"
    if is_url(source):
        if meta_id:
            return f"{meta_extractor or 'url'}:{meta_id}"
        return f"url:{source}"
    p = Path(source).resolve()
    try:
        st = p.stat()
        return f"file:{p}:{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return f"file:{p}"


def load_library(cache_dir: Path):
    path = library_path(cache_dir)
    entries = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


def find_cached(cache_dir: Path, key: str):
    for entry in reversed(load_library(cache_dir)):
        if entry.get("key") == key:
            return entry
    return None


def append_library_entry(cache_dir: Path, entry: dict):
    path = library_path(cache_dir)
    with _IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def update_library_entry(cache_dir: Path, key: str, updates: dict):
    """Rewrites library.jsonl, merging `updates` into the LAST entry whose
    "key" matches (mirrors find_cached's "last match wins" semantics). Used
    to keep a cache hit's output_path in sync when the video's resolved
    channel/playlist folder has changed since it was first summarized,
    instead of leaving a stale path or creating a duplicate copy."""
    path = library_path(cache_dir)
    with _IO_LOCK:
        entries = load_library(cache_dir)
        target_idx = None
        for i in range(len(entries) - 1, -1, -1):
            if entries[i].get("key") == key:
                target_idx = i
                break
        if target_idx is None:
            return
        entries[target_idx].update(updates)
        with open(path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")


def search_library(cache_dir: Path, term: str, category: str = None):
    term_lower = term.lower() if term else None
    results = []
    for entry in load_library(cache_dir):
        if category and (entry.get("category") or "").lower() != category.lower():
            continue
        if not term_lower:
            results.append(entry)
            continue
        title = entry.get("title", "") or ""
        tags = " ".join(entry.get("tags") or [])
        cat = entry.get("category", "") or ""
        path = entry.get("output_path", "")
        hit = term_lower in title.lower() or term_lower in tags.lower() or term_lower in cat.lower()
        if not hit and path:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="ignore")
                hit = term_lower in text.lower()
            except OSError:
                hit = False
        if hit:
            results.append(entry)
    return results


# ---------------------------------------------------------------------------
# History log (also backs HISTORY.md)
# ---------------------------------------------------------------------------

def history_log_path(cache_dir: Path) -> Path:
    return cache_dir / "history_log.jsonl"


def append_history_entry(cache_dir: Path, entry: dict):
    path = history_log_path(cache_dir)
    with _IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_history(cache_dir: Path):
    path = history_log_path(cache_dir)
    entries = []
    if path.exists():
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


_STATUS_DISPLAY = {
    "success": "\u2705 Success",
    "failed": "\u274c Failed",
    "skipped_duplicate": "\U0001f501 Skipped (duplicate)",
}


def _md_link(text, target):
    safe_text = str(text).replace("[", "(").replace("]", ")")
    return f"[{safe_text}]({target})"


def _relative_or_absolute(path_str, base: Path):
    try:
        return str(Path(path_str).resolve().relative_to(base.resolve())).replace("\\", "/")
    except ValueError:
        return str(Path(path_str).resolve()).replace("\\", "/")


def regenerate_history_md(cache_dir: Path, script_dir: Path):
    """Rebuilds HISTORY.md from scratch out of history_log.jsonl, newest
    first. Cheap at personal-use scale; avoids incremental-append
    formatting drift. Written into script_dir (next to the .bat launchers
    and config.json) so it's easy to find, even though the underlying log
    lives in cache_dir with the rest of this tool's tracking data."""
    entries = load_history(cache_dir)
    entries.sort(key=lambda e: e.get("timestamp") or "", reverse=True)

    total = len(entries)
    succeeded = sum(1 for e in entries if e.get("status") == "success")
    failed = sum(1 for e in entries if e.get("status") == "failed")
    skipped = sum(1 for e in entries if e.get("status") == "skipped_duplicate")

    lines = [
        "# Gemini Video Summarizer — History",
        "",
        "_Auto-generated — do not hand-edit; regenerated after every video._",
        "",
        f"**Generated:** {datetime.now().astimezone().isoformat(timespec='seconds')}  ",
        f"**Tally:** {total} processed &middot; {succeeded} succeeded &middot; "
        f"{failed} failed &middot; {skipped} skipped (duplicate)",
        "",
        "| Date | Time | Title | Category | Status | Source | Summary |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in entries:
        ts = e.get("timestamp") or ""
        date_str, time_str = "?", ""
        try:
            dt = datetime.fromisoformat(ts)
            date_str, time_str = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")
        except ValueError:
            if ts:
                date_str = ts[:10]

        title = (e.get("title") or "\u2014").replace("|", "\\|")
        category = e.get("category")
        category_cell = f"`{category}`" if category else "\u2014"

        status = e.get("status")
        status_cell = _STATUS_DISPLAY.get(status, status or "?")
        if status == "failed" and e.get("error"):
            err = str(e["error"]).replace("|", "\\|").replace("\n", " ")
            if len(err) > 80:
                err = err[:77] + "..."
            status_cell += f" — {err}"
        elif status == "skipped_duplicate" and e.get("duplicate_of_timestamp"):
            status_cell += f" of {e['duplicate_of_timestamp']}"

        source = e.get("source") or ""
        if source.startswith("http://") or source.startswith("https://"):
            source_cell = _md_link("Watch", source)
        elif source:
            source_cell = f"`local file: {Path(source).name}`"
        else:
            source_cell = "\u2014"

        output_path = e.get("output_path")
        if output_path:
            rel = _relative_or_absolute(output_path, script_dir)
            summary_cell = _md_link("Open", rel)
        else:
            summary_cell = "\u2014"

        lines.append(f"| {date_str} | {time_str} | {title} | {category_cell} | {status_cell} | {source_cell} | {summary_cell} |")

    with _IO_LOCK:
        (script_dir / "HISTORY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Checkpoint / resume for the chunked path
# ---------------------------------------------------------------------------

def checkpoint_key(source_key: str, duration: float) -> str:
    raw = f"{source_key}|{duration}|{CHUNK_TARGET_SEC}|{SILENCE_MIN_DURATION}|{SILENCE_NOISE_DB}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def checkpoint_path(cache_dir: Path, key: str) -> Path:
    d = cache_dir / "checkpoints"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key}.json"


def load_checkpoint(path: Path):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
    return None


def save_checkpoint(path: Path, data: dict):
    with _IO_LOCK:
        path.write_text(json.dumps(data), encoding="utf-8")


def clear_checkpoint(path: Path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def process_chunked(cursor, source: str, is_youtube: bool, yt_url: str, duration: float, models,
                     tmp_dir: Path, cache_dir: Path, source_key: str, language: str, usage):
    if not has_ffmpeg():
        raise RuntimeError(
            f"This video is about {duration/3600:.1f} hours long, which needs to be split "
            "into parts to summarize well, but ffmpeg isn't installed.\n"
            "Install it (e.g. `winget install ffmpeg` on Windows, or from ffmpeg.org) and try again."
        )

    ckpt_key = checkpoint_key(source_key, duration)
    ckpt_file = checkpoint_path(cache_dir, ckpt_key)
    ckpt = load_checkpoint(ckpt_file)

    if ckpt and ckpt.get("boundaries"):
        boundaries = ckpt["boundaries"]
        completed = ckpt.get("completed", [])
        n = len(boundaries) - 1
        print(f"Resuming from checkpoint: {len(completed)}/{n} part(s) already done.")
    else:
        boundaries = None
        completed = []
        n = None

    # Only touch the source video at all if there's still cutting/analysis
    # left to do -- if a checkpoint shows every chunk already summarized and
    # only the merge step was pending, skip re-downloading entirely.
    needs_local_copy = boundaries is None or len(completed) < n
    downloaded = False
    local_path = None
    if needs_local_copy:
        if is_url(source):
            # A persistent (not tmp_dir) destination so yt-dlp can resume a
            # partial download, and so a crash mid-way through chunk analysis
            # doesn't force a full re-download on the next run -- only the
            # video file itself is re-cut from here, which is fast and local.
            downloads_dir = cache_dir / "downloads"
            downloads_dir.mkdir(parents=True, exist_ok=True)
            print(f"Video is ~{duration/3600:.1f}h long; downloading (resumable) so it can be split at natural pauses...")
            local_path, _title = download_with_ytdlp(yt_url if is_youtube else source, downloads_dir)
            downloaded = True
        else:
            local_path = Path(source).resolve()

        if boundaries is None:
            print("Detecting natural pauses in the audio (this can take a minute for long videos)...")
            silences = detect_silences(local_path)
            boundaries = pick_boundaries(duration, silences, CHUNK_TARGET_SEC, SILENCE_SEARCH_WINDOW_SEC)
            ckpt = {"boundaries": boundaries, "completed": completed}
            save_checkpoint(ckpt_file, ckpt)
            n = len(boundaries) - 1

    print(f"Splitting into {n} part(s) at natural pauses (no mid-topic cuts).")

    done_idx = {c["idx"] for c in completed}
    todo = [i for i in range(n) if (i + 1) not in done_idx]
    ck_lock = threading.Lock()
    model_used = completed[-1]["model"] if completed else None
    n_keys = getattr(cursor.rotator, "clients", None) and len(cursor.rotator.clients) or 1
    # PARALLEL PARTS (2026-10-03): with more than one key, independent parts run at the same time, each on its own key. Continuity
    # recap is only chained in sequential mode; the merge step reconciles the boundaries. Each part is checkpointed as soon as it
    # finishes, so a crash costs at most the parts in flight, and resume only redoes the missing ones.
    workers = max(1, min(n_keys, len(todo), 4))

    def do_part(i, key_start, recap_in):
        start, end = boundaries[i], boundaries[i + 1]
        chunk_path = tmp_dir / f"chunk_{i+1:02d}.mp4"
        cut_chunk(local_path, start, end, chunk_path)
        print(f"Part {i+1}/{n}: {fmt_hms(start)}-{fmt_hms(end)} - uploading...")
        cur = KeyCursor(cursor.rotator, key_start) if workers > 1 else cursor
        f = call_with_retries(cur, "files.upload", file=str(chunk_path), rate_model=models[0] if models else None)
        pinned = _FixedCursor(cur.rotator, cur.idx)
        f = wait_active(pinned.client, f)
        try:
            text, m = generate_chunk_summary(pinned, f, models, start, i + 1, n, recap_in, language, usage)
        finally:
            try:
                pinned.client.files.delete(name=f.name)
            except Exception:
                pass
            chunk_path.unlink(missing_ok=True)
        clean_text, recap_out = extract_recap(text)
        entry = {"idx": i + 1, "start": start, "end": end, "text": clean_text, "recap": recap_out, "model": m}
        with ck_lock:
            completed.append(entry)
            completed.sort(key=lambda c: c["idx"])
            ckpt["completed"] = completed
            save_checkpoint(ckpt_file, ckpt)
        return entry

    if workers > 1 and todo:
        from concurrent.futures import ThreadPoolExecutor
        print(f"Running {len(todo)} part(s) in parallel on {workers} keys.")
        errors = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(do_part, i, k, "") for k, i in enumerate(todo)]
            for fu in futs:
                try:
                    fu.result()
                except Exception as e:  # keep the other parts' progress; report after
                    errors.append(str(e))
        if errors:
            raise RuntimeError(f"{len(errors)} part(s) failed ({errors[0]}). Finished parts are saved; run again to redo only the missing ones.")
    else:
        recap = completed[-1]["recap"] if completed else ""
        for i in todo:
            entry = do_part(i, 0, recap)
            recap = entry["recap"]

    completed.sort(key=lambda c: c["idx"])
    notes_parts = [(c["start"], c["end"], c["text"]) for c in completed]
    model_used = model_used or (completed[0]["model"] if completed else None)

    if downloaded:
        try:
            local_path.unlink(missing_ok=True)
        except Exception:
            pass

    combined = "\n\n".join(
        f"--- Part {i+1} ({fmt_hms(s)}-{fmt_hms(e)}) ---\n{t}"
        for i, (s, e, t) in enumerate(notes_parts)
    )
    print("Merging all parts into one report...")
    merge_prompt = MERGE_PROMPT_TEMPLATE.format(
        total=n, sections=SECTIONS_BLOCK, combined_notes=combined, language_line=_language_line(language)
    )
    merge_models = list(reversed(models))  # prefer the cheapest model first for the text-only merge
    final_text, merge_model = generate_text(cursor, merge_prompt, merge_models, usage)

    try:
        qa_prompt = MERGE_QA_PROMPT.format(report=final_text, combined_notes=combined)
        qa_text, _qa_model = generate_text(cursor, qa_prompt, [merge_model], usage)
        if qa_text and qa_text.strip().upper() not in ("OK", "OK."):
            final_text += "\n\n## Merge QA Notes\n" + qa_text.strip()
    except Exception as e:
        print(f"  (Skipped merge QA check: {e})")

    clear_checkpoint(ckpt_file)
    return final_text, f"{model_used} (+ {merge_model} merge)"


def process_one(cursor, source: str, models, out_dir, tmp_dir: Path, cache_dir: Path, script_dir: Path,
                 language: str, force: bool, usage: "UsageTracker", batch_usage: "UsageTracker",
                 forced_channel: str = None, forced_playlist_title: str = None, forced_playlist_id: str = None):
    """Returns (md_path, was_skipped) -- was_skipped is True when this
    source was already in the library and got returned from cache instead
    of freshly generated (lets callers, e.g. the GUI queue, show a distinct
    [SKIPPED] status instead of conflating it with a fresh [DONE]).

    forced_channel/forced_playlist_* let a caller that already expanded a
    playlist/channel URL (see expand_sources) pass that context straight
    through instead of re-fetching it per video. When None (every GUI call,
    and any CLI source that wasn't expanded from a playlist URL), this
    function resolves them itself from the source's own metadata -- which is
    what lets an individually-queued video that carries &list=... still land
    in its playlist's folder."""
    is_youtube = is_url(source) and normalize_youtube_url(source) is not None
    yt_url = normalize_youtube_url(source) if is_youtube else None

    duration = None
    title_hint = None
    meta_id = meta_extractor = None
    channel = forced_channel
    playlist_title = forced_playlist_title
    playlist_id = forced_playlist_id
    if is_url(source):
        (duration, title_hint, meta_id, meta_extractor,
         meta_channel, meta_playlist_title, meta_playlist_id) = url_metadata(source)
        if channel is None:
            channel = meta_channel
        if forced_playlist_title is None:
            playlist_title = meta_playlist_title
            playlist_id = meta_playlist_id
    else:
        v = Path(source).resolve()
        if not v.is_file():
            raise FileNotFoundError(v)
        if v.suffix.lower() not in VIDEO_EXTS:
            raise ValueError(f"Unsupported video format: {v.suffix}")
        title_hint = v.stem
        if has_ffmpeg():
            try:
                duration = probe_duration(v)
            except Exception:
                duration = None

    key = cache_key_for(source, is_youtube, yt_url, meta_id, meta_extractor)
    if not force:
        cached = find_cached(cache_dir, key)
        if cached:
            out = cached.get("output_path")
            # Self-heal: if this video's channel/playlist now resolves
            # differently than when it was first summarized (e.g. it's since
            # been added to a playlist, or a channel renamed), move the
            # existing file into today's folder instead of leaving it stale
            # or creating a duplicate copy on a future --force run.
            if out:
                old_path = Path(out)
                folder = folder_name_for(channel, playlist_title, playlist_id, is_url(source))
                expected_dir = resolve_base_dir(source, out_dir, folder)
                if old_path.is_file() and old_path.parent != expected_dir:
                    new_path = expected_dir / old_path.name
                    try:
                        if not new_path.exists():
                            expected_dir.mkdir(parents=True, exist_ok=True)
                            old_path.rename(new_path)
                            update_library_entry(cache_dir, key, {"output_path": str(new_path)})
                            cached["output_path"] = str(new_path)
                            out = str(new_path)
                            print(f"  Folder changed since last run -- moved to {new_path}")
                    except OSError as e:
                        print(f"  Warning: could not move to updated folder ({e}); leaving at {old_path}")
            print(f"Already summarized on {cached.get('timestamp', '?')} -> {out} (use --force to redo)")
            append_history_entry(cache_dir, {
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source": cached.get("source") or source,
                "is_youtube": is_youtube,
                "title": cached.get("title"),
                "category": cached.get("category"),
                "tags": cached.get("tags"),
                "status": "skipped_duplicate",
                "output_path": out,
                "duplicate_of_timestamp": cached.get("timestamp"),
            })
            regenerate_history_md(cache_dir, script_dir)
            return (Path(out) if out else None), True

    plan = choose_plan(duration)

    if duration:
        n_chunks_est = max(1, round(duration / CHUNK_TARGET_SEC)) if plan == "chunked" else 1
        in_tok, out_tok = estimate_run_tokens(duration, plan, n_chunks_est)
        est_cost = estimate_cost(models[0], in_tok, out_tok)
        cost_str = f"~${est_cost:.3f}" if est_cost is not None else "unknown (model not in pricing table)"
        print(f"Estimated cost for this video: {cost_str} (approximate, verify at ai.google.dev/pricing)")

    if plan == "chunked":
        text, model_used = process_chunked(cursor, source, is_youtube, yt_url, duration, models, tmp_dir, cache_dir, key, language, usage)
        display_source = yt_url if is_youtube else (source if is_url(source) else str(Path(source).resolve()))
    else:
        resolution = types.MediaResolution.MEDIA_RESOLUTION_LOW if plan == "single_low" else None
        part, display_source, title_hint2, cleanup, call_cursor = build_source(cursor, source, tmp_dir, models)
        title_hint = title_hint2 or title_hint
        try:
            text, model_used = generate_summary(call_cursor, part, is_youtube, yt_url, models, resolution, language, usage)
        finally:
            if cleanup:
                cleanup()
        missing = check_sections_present(text)
        if missing:
            print(f"  Warning: summary may be missing section(s): {', '.join(missing)}")

    fields, text = extract_header_fields(text)
    title = fields.get("TITLE") or title_hint or "video"
    category = fields.get("CATEGORY") or "Other"
    if category not in CATEGORIES:
        category = "Other"  # never trust an off-list value verbatim into the header/library
    tags = [t.strip() for t in (fields.get("TAGS") or "").split(",") if t.strip()]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = folder_name_for(channel, playlist_title, playlist_id, is_url(source))
    base_dir = resolve_base_dir(source, out_dir, folder)
    stem = sanitize_filename(title, "video") + f"_{stamp}"
    base_dir.mkdir(parents=True, exist_ok=True)
    md_path = base_dir / f"{stem}.md"

    header = (
        f"# {title}\n\n"
        f"**Source:** {display_source}\n\n"
        f"**Category:** {category}\n\n"
        f"**Tags:** {', '.join(tags) if tags else '-'}\n\n"
        f"**Model:** {model_used}\n\n"
        f"**Generated:** {datetime.now().astimezone().isoformat(timespec='seconds')}\n\n"
    )
    md_path.write_text(header + text + "\n", encoding="utf-8")
    print("Markdown:", md_path)

    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    append_library_entry(cache_dir, {
        "key": key,
        "source": display_source,
        "title": title,
        "category": category,
        "tags": tags,
        "output_path": str(md_path),
        "duration": duration,
        "timestamp": timestamp,
        "model": model_used,
    })
    append_history_entry(cache_dir, {
        "timestamp": timestamp,
        "source": display_source,
        "is_youtube": is_youtube,
        "title": title,
        "category": category,
        "tags": tags,
        "status": "success",
        "output_path": str(md_path),
        "model": model_used,
        "duration": duration,
    })
    regenerate_history_md(cache_dir, script_dir)

    if usage and usage.calls:
        primary_model = (model_used or "").split(" ")[0]
        actual_cost = estimate_cost(primary_model, usage.prompt_tokens, usage.output_tokens)
        cost_str = f"~${actual_cost:.4f}" if actual_cost is not None else "unknown"
        print(f"Actual usage: {usage.prompt_tokens} input + {usage.output_tokens} output tokens ({cost_str})")
        if batch_usage is not None:
            batch_usage.prompt_tokens += usage.prompt_tokens
            batch_usage.output_tokens += usage.output_tokens
            batch_usage.calls += usage.calls

    return md_path, False


def parse_args():
    p = argparse.ArgumentParser(
        description="Summarize local video files or video links (YouTube, Shorts, playlists, and anything yt-dlp supports) with Gemini."
    )
    p.add_argument("sources", nargs="*", help="Video file path(s) and/or video URL(s). Not needed with --search/--category.")
    p.add_argument("--model", help="Force one specific Gemini model instead of the auto fallback/discovery chain.")
    p.add_argument("--out-dir", help="Directory to save summaries in (a 'summaries/<category>' subfolder is always created under it).")
    p.add_argument("--lang", help="Output language for the summary (default: English, or config.json's 'language').")
    p.add_argument("--force", action="store_true", help="Re-summarize even if this source is already in the cache.")
    p.add_argument("--search", metavar="TERM", help="Search your saved summaries for TERM and exit (no video processing). Combine with --category to filter.")
    p.add_argument("--category", metavar="CATEGORY", help="Filter --search to this category (or list a whole category on its own).")
    p.add_argument("--cache-dir", help="Override where the summary cache/library and checkpoints are stored.")
    p.add_argument("--list", metavar="FILE", help="Text file with one video URL per line: the queue to process.")
    p.add_argument("--workers", type=int, default=1, help="Process this many videos in parallel; each worker starts on a different API key.")
    p.add_argument("--cookies-from-browser", metavar="BROWSER", help="Read your logged-in YouTube session from this browser (firefox, edge, chrome...) so members-only videos can be downloaded. Close Chrome/Edge first; Firefox is the most reliable on Windows.")
    p.add_argument("--cookies-file", metavar="FILE", help="Alternative: a Netscape cookies.txt exported from a logged-in browser.")
    args = p.parse_args()
    if not args.search and not args.category and not args.sources and not args.list:
        p.error("at least one video file or URL is required (or use --search/--category)")
    return args


def main():
    args = parse_args()
    script_dir = Path(__file__).resolve().parent
    config = load_config(script_dir)
    global COOKIES_BROWSER, COOKIES_FILE
    COOKIES_BROWSER = args.cookies_from_browser or config.get("cookies_from_browser")
    COOKIES_FILE = args.cookies_file or config.get("cookies_file")
    check_cookies()

    cache_dir = Path(args.cache_dir or config.get("cache_dir") or DEFAULT_CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)

    if args.search or args.category:
        results = search_library(cache_dir, args.search or "", args.category)
        if not results:
            print("No saved summaries match.")
        else:
            print(f"{len(results)} match(es):")
            for r in results:
                print(f"  {r.get('timestamp', '?')}  [{r.get('category', '?')}]  {r.get('title', '?')}")
                print(f"    source: {r.get('source')}")
                print(f"    tags:   {', '.join(r.get('tags') or [])}")
                print(f"    file:   {r.get('output_path')}")
        return 0

    keys = discover_api_keys()
    if not keys:
        print('GEMINI_API_KEY is missing. Run: setx GEMINI_API_KEY "YOUR_API_KEY"')
        return 1

    language = args.lang or config.get("language") or "English"
    out_dir_raw = args.out_dir or config.get("out_dir")
    out_dir = Path(out_dir_raw).resolve() if out_dir_raw else None
    forced_model = args.model or config.get("model")

    rotator = KeyRotator(keys, cache_dir)
    if len(keys) > 1:
        print(f"{len(keys)} API keys configured; will alternate/load-balance across them.")
    cursor = rotator.cursor()
    models = [forced_model] if forced_model else discover_models(cursor, PRO_FALLBACK_CHAIN + MODEL_FALLBACK_CHAIN)

    all_sources = list(args.sources)
    if args.list:
        with open(args.list, encoding="utf-8") as fh:
            all_sources += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    sources = expand_sources(all_sources)
    try:
        sys.stdout.reconfigure(line_buffering=True)   # live progress even when output is redirected to a file
    except (AttributeError, ValueError):
        pass

    batch_usage = UsageTracker()
    ok, failed = [], []
    done_count = [0]
    count_lock = threading.Lock()
    n_workers = max(1, min(args.workers, len(keys), len(sources) or 1))
    if n_workers > 1:
        print(f"Queue: {len(sources)} videos, {n_workers} parallel workers.")

    def _work(i, item, tmp_dir):
        source = item["source"]
        wcursor = rotator.cursor(i % len(keys))   # each video's worker starts on a different key (round-robin)
        usage = UsageTracker()
        try:
            process_one(wcursor, source, models, out_dir, tmp_dir, cache_dir, script_dir, language, args.force, usage, batch_usage,
                        forced_channel=item.get("channel"), forced_playlist_title=item.get("playlist_title"),
                        forced_playlist_id=item.get("playlist_id"))
            with count_lock:
                ok.append(source)  # process_one already prints/logs whether this was skipped (cache hit) or freshly generated
                done_count[0] += 1
                print(f"[progress] {done_count[0]}/{len(sources)} done ({len(failed)} failed)")
        except Exception as e:
            print("ERROR:", source, "->", e)
            with count_lock:
                failed.append((source, str(e)))
                done_count[0] += 1
                print(f"[progress] {done_count[0]}/{len(sources)} done ({len(failed)} failed)")
            append_history_entry(cache_dir, {
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source": source,
                "is_youtube": is_url(source) and normalize_youtube_url(source) is not None,
                "title": None,
                "category": None,
                "tags": None,
                "status": "failed",
                "error": str(e),
            })
            regenerate_history_md(cache_dir, script_dir)

    with tempfile.TemporaryDirectory(prefix="gvs_") as tmp:
        tmp_dir = Path(tmp)
        if n_workers == 1:
            for i, item in enumerate(sources):
                print("\n" + "=" * 60)
                print("Source:", item["source"])
                _work(i, item, tmp_dir)
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=n_workers) as pool:
                futs = [pool.submit(_work, i, item, tmp_dir) for i, item in enumerate(sources)]
                for f in futs:
                    f.result()

    print("\n" + "=" * 60)
    print(f"DONE - {len(ok)} succeeded, {len(failed)} failed.")
    for s, e in failed:
        print(f"  FAILED: {s} -> {e}")
    if batch_usage.calls:
        print(f"Total usage this run: {batch_usage.prompt_tokens} input + {batch_usage.output_tokens} output tokens across {batch_usage.calls} API call(s).")
    pause_before_exit()
    return 1 if failed and not ok else 0


def pause_before_exit():
    """Keeps the console window open after a double-click launch. Verified
    live: stdin isn't always interactive (e.g. run from a non-console
    launcher, or redirected), and input() raises EOFError there -- that used
    to crash the run right after it had already finished successfully."""
    try:
        input("Press Enter to close...")
    except EOFError:
        pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print("\nERROR:", e)
        pause_before_exit()
        raise SystemExit(1)
