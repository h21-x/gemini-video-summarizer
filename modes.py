"""Note styles, web research, Auto, and the choices a user saves as their default."""
import json
import os
import re

import completeness
from appdir import data_home

STYLES = {"standard": "Standard", "quick": "Quick Notes", "lesson": "Full Lesson", "auto": "Auto"}
WEB = {"off": "Off", "on": "On", "auto": "Auto"}
LANGUAGES = ("English", "Hindi", "Bengali", "Tamil", "Telugu", "Marathi", "Urdu", "Spanish", "French", "German",
             "Portuguese", "Russian", "Arabic", "Indonesian", "Japanese", "Korean", "Chinese")
DEFAULTS = {"style": "standard", "web": "off", "formats": ["html", "md"], "subject": "Auto", "language": "", "extra": "",
            "learned": {}}

# The sections of each style: the one holding the video in order, what goes before it and what closes the notes.
LAYOUT = {
    "standard": {"main": "Walkthrough", "front": ("In short",), "back": "Takeaways"},
    "quick": {"main": "Key points", "front": ("In short",), "back": "Takeaways"},
    "lesson": {"main": "Lessons", "front": ("Overview", "Before you start"), "back": "Recap"},
}

_STRUCTURE = {
    "standard": """# In short - 3 to 6 sentences: what this is and the bottom line.
# Walkthrough - the whole video in order, with HH:MM:SS timestamps.
Then one "# " heading for each playbook item that this video has material for.
# Takeaways - what to remember or do.""",
    "quick": """# In short - 2 or 3 sentences.
# Key points - every point of the video in order, one short bullet each with its HH:MM:SS timestamp. Shorten the
wording, never the coverage.
Then one "# " heading for each playbook item that this video has material for, as tables or short bullets.
# Takeaways - what to remember or do, one line each.""",
    "lesson": """# Overview - what the video teaches and what the reader will know by the end.
# Before you start - the few ideas needed to follow it, two or three simple lines each.
# Lessons - every topic in the video's order, each under its own "## " heading with its HH:MM:SS timestamp, in full
paragraphs of plain English. Explain each term where it first appears. Show every number, formula and step.
Then one "# " heading for each playbook item that this video has material for.
# Recap - key takeaways, a glossary of the terms, and 3 to 6 questions to test yourself.
Anything the video did not explain itself is marked (added).""",
}

_CHUNK_MAIN = {
    "standard": "# Walkthrough - everything in this clip, in order, with timestamps.",
    "quick": "# Key points - every point of this clip in order, one short bullet each with its timestamp. Shorten the "
             "wording, never the coverage.",
    "lesson": '# Lessons - every topic of this clip in order, each under its own "## " heading with its timestamp, in '
              "full paragraphs of plain English that explain each term. Mark anything you add yourself (added).",
}


def structure(style: str) -> str:
    return _STRUCTURE.get(style, _STRUCTURE["standard"])


def chunk_main(style: str) -> str:
    return _CHUNK_MAIN.get(style, _CHUNK_MAIN["standard"])


def framing(style: str) -> str:
    """For a long video: the parts that are written once, about the whole of it."""
    layout = LAYOUT.get(style, LAYOUT["standard"])
    about = {"In short": "3 to 6 sentences: what this video is and the bottom line.",
             "Overview": "what the video teaches and what the reader will know by the end.",
             "Before you start": "the few ideas needed to follow it, two or three simple lines each."}
    closing = "what to remember or do, drawn from the whole video." if layout["back"] == "Takeaways" else \
        "key takeaways, a glossary of the terms, and 3 to 6 questions to test yourself."
    return "\n".join([f"# {h} - {about[h]}" for h in layout["front"]] + [f"# {layout['back']} - {closing}"])


# ---------------------------------------------------------------------------
# Auto
# ---------------------------------------------------------------------------

_HOW_TO_PICK = """- STYLE is lesson for a course, tutorial or lecture someone wants to learn from; quick for a short update,
clip or list; standard for anything else or if unsure.
- WEB is yes only when facts in it go out of date or need checking (news, finance, software versions, health claims);
no for stories, music and personal videos, or if unsure."""


def auto_instructions(want_style: bool, want_web: bool) -> str:
    """Asked in the same request as the notes, so choosing costs nothing extra."""
    lines = []
    if want_style:
        lines.append("STYLE: <standard, quick or lesson>")
    if want_web:
        lines.append("WEB: <yes or no>")
    if not lines:
        return ""
    text = ("Also output these lines straight after TAGS:\n" + "\n".join(lines) + "\nWHY: <your reason, at most 15 words>\n"
            + _HOW_TO_PICK)
    if want_style:
        text += "\nThen write the report with the headings of the style you chose:\n\n" + "\n\n".join(
            f"For {name}:\n{_STRUCTURE[name]}" for name in ("standard", "quick", "lesson"))
    return text


def pick_prompt(title: str, duration, subject: str) -> str:
    """For a long video, whose style must be known before its parts are written."""
    minutes = f"{duration / 60:.0f} minutes" if duration else "unknown length"
    return (f"A video is titled: {title!r} ({minutes}; subject: {subject}). Answer with three lines only:\n"
            "STYLE: <standard, quick or lesson>\nWEB: <yes or no>\nWHY: <your reason, at most 15 words>\n" + _HOW_TO_PICK)


def read_choice(fields: dict):
    """(style or None, web wanted or None, reason) from the header lines of an answer."""
    words = (fields.get("STYLE") or "").strip().lower().split()
    style = words[0].strip(".,") if words else ""
    web = (fields.get("WEB") or "").strip().lower()
    return (style if style in LAYOUT else None,
            True if web.startswith("yes") else False if web.startswith("no") else None,
            (fields.get("WHY") or "").strip())


# ---------------------------------------------------------------------------
# Web research
# ---------------------------------------------------------------------------

_DEPTH = {
    "standard": "a few lines for a section that benefits from it",
    "quick": "only corrections and important updates, one line each",
    "lesson": "background, definitions and newer developments, as fully as helps a learner",
}

RESEARCH_PROMPT = """Search the web and add to these notes on a video: {depth}. Look for background, newer developments,
and places where a reliable source disagrees with the video. Never repeat or rewrite the notes, and write no links: the
sources are listed separately. Answer with exactly NOTHING MISSING if there is nothing worth adding, or only with blocks
in this form:
ADD UNDER: <a heading line copied exactly from the notes>
<what the web adds, short paragraphs or bullets>
END
{language_line}
NOTES:
<<<
{notes}
>>>"""


def research_prompt(notes: str, style: str, language_line: str) -> str:
    return RESEARCH_PROMPT.format(depth=_DEPTH.get(style, _DEPTH["standard"]), notes=notes, language_line=language_line)


def web_sources(response):
    """[(title, url)] of the pages the search really used."""
    out = []
    for candidate in (getattr(response, "candidates", None) or [])[:1]:
        meta = getattr(candidate, "grounding_metadata", None)
        for chunk in getattr(meta, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            url = getattr(web, "uri", "") or ""
            if url.startswith(("http://", "https://")) and url not in [u for _, u in out]:
                out.append(((getattr(web, "title", "") or "source").replace("[", "(").replace("]", ")"), url))
    return out


def add_research(notes: str, answer: str, sources):
    """Puts what the web adds into marked boxes under their sections, and lists the sources."""
    if not sources:  # without real search results it would be the model's memory dressed up as research
        return notes, 0

    def box(match):
        text = re.sub(r"\[([^\]]*)\]\(https?://[^)]*\)", r"\1", match.group(2))
        text = re.sub(r"https?://\S+", "", text).strip("\n")
        quoted = "\n".join("> " + line.lstrip("> ") for line in text.split("\n") if line.strip())
        return f"ADD UNDER: {match.group(1)}\n> **From the web**\n{quoted}\nEND"

    answer = completeness._ADD.sub(box, answer.replace("\r\n", "\n") + "\n")
    notes, added, _ = completeness.apply_check(notes, answer)
    if added:
        notes = notes.rstrip() + "\n\n# Web sources\n" + "\n".join(f"- [{t}]({u})" for t, u in sources[:15]) + "\n"
    return notes, added


# ---------------------------------------------------------------------------
# Saved choices
# ---------------------------------------------------------------------------

def settings_file():
    return data_home() / "settings.json"


def load_settings() -> dict:
    saved = dict(DEFAULTS, formats=list(DEFAULTS["formats"]), learned={})
    try:
        stored = json.loads(settings_file().read_text(encoding="utf-8"))
        saved.update({k: v for k, v in stored.items() if k in DEFAULTS and isinstance(v, type(DEFAULTS[k]))})
    except (OSError, ValueError, AttributeError):
        pass
    if saved["style"] not in STYLES:
        saved["style"] = "standard"
    if saved["web"] not in WEB:
        saved["web"] = "off"
    return saved


def save_settings(changes: dict):
    data = load_settings()
    data.update({k: v for k, v in changes.items() if k in DEFAULTS})
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def learned_for(channel):
    return load_settings()["learned"].get(channel or "") or {}


def learn(channel, style=None, web=None):
    """The user changed what Auto had chosen: do it their way for this channel from now on."""
    if not channel:
        return
    learned = load_settings()["learned"]
    entry = learned.get(channel, {})
    if style in LAYOUT:
        entry["style"] = style
    if web in ("on", "off"):
        entry["web"] = web
    if entry:
        learned[channel] = entry
        save_settings({"learned": learned})


def forget_learned():
    save_settings({"learned": {}})
