"""Keeps notes complete: whole answers only, a check that puts missing points into their sections, and a join of long
videos that keeps every part's writing as it is. No network code here: the caller passes in the function that asks."""
import re

MAX_CONTINUATIONS = 4
ALSO = "Also in this video"
MAIN = ("walkthrough", "key points", "lessons")

CONTINUE = """Your answer to the request above was cut off at the length limit. Everything you had written is between the
markers. Write only what comes next, starting exactly at the cut, with no preamble and without repeating anything.
<<<
{done}
>>>"""

CHECK_PROMPT = """The notes below were made from this video. Go through the whole video again from start to end, including
the very last moments, and find everything in it that the notes leave out or get wrong: topics, points, names, numbers,
examples, steps and on-screen information.{offset}
Do not repeat what is already there and do not rewrite the notes. Answer with exactly NOTHING MISSING, or only with
blocks in this form:
ADD UNDER: <a heading line copied exactly from the notes>
<the missing material in Markdown; start each timeline item with its HH:MM:SS timestamp>
END
Only where the video itself is unclear (speech you cannot make out, a screen you cannot read), add one line:
COULD NOT VERIFY: <what and when>
{language_line}
NOTES:
<<<
{notes}
>>>"""

JOIN_PROMPT = """The notes on one long video are already written, section by section, and will be shown to the reader
exactly as they are. Do not rewrite or repeat them. Write ONLY:
{header}

{framing}
Then, only if two of the section headings listed below mean the same thing, one line for each such pair:
SAME: <heading to remove> = <heading to keep>
Never invent anything. {language_line}
SECTION HEADINGS: {headings}
{extra}
NOTES:
{notes}"""

_HEADING = re.compile(r"^#[ \t]+(?!#)(.+?)[ \t]*#*[ \t]*$", re.M)
# A block ends at END, at the next block, or where the answer ends: models sometimes leave END out.
_ADD = re.compile(r"^ADD UNDER:[ \t]*(.+?)[ \t]*\n(.*?)(?=^END[ \t]*$|^ADD UNDER:|^COULD NOT VERIFY:|^```|\Z)", re.M | re.S)
_MARKER = re.compile(r"^[ \t>*]*(ADD UNDER:|COULD NOT VERIFY:|END(?=[ \t*]*$))(.*)$", re.M | re.I)
_STAMP = re.compile(r"^\W{0,6}(?:\[)?(\d{1,2}):(\d{2})(?::(\d{2}))?")


class IncompleteAnswer(RuntimeError):
    pass


_DESCRIBED = re.compile(r"^(#{1,3}[ \t]+(?:In short|Walkthrough|Key points|Takeaways|Overview|Before you start|Lessons|Recap|"
                        r"Unclear or unverified))[ \t]+[-\u2013\u2014][ \t].*$", re.M | re.I)


def clean_headings(text: str) -> str:
    """Models sometimes copy the instruction after a heading ("# In short - 3 sentences"); only the name stays."""
    return _DESCRIBED.sub(r"\1", text)


def finish_reason(response) -> str:
    candidates = getattr(response, "candidates", None) or []
    reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    return str(getattr(reason, "name", reason) or "").upper()


def stitch(done: str, more: str) -> str:
    """Joins a continuation on, dropping anything it repeated from the end of what we have."""
    for n in range(min(len(done), len(more), 600), 11, -1):
        if done.endswith(more[:n]):
            return done + more[n:]
    return done + more


def whole_answer(send, contents) -> str:
    """send(contents) -> response. Returns the complete text, asking for the rest when it is cut off. A partial answer
    is never returned."""
    text, request = "", list(contents)
    for _ in range(MAX_CONTINUATIONS + 1):
        response = send(request)
        text = stitch(text, getattr(response, "text", None) or "")
        reason = finish_reason(response)
        if reason == "MAX_TOKENS":
            print("  The answer was cut off; asking for the rest...")
            request = list(contents) + [CONTINUE.format(done=text)]
            continue
        if reason not in ("", "STOP", "FINISH_REASON_UNSPECIFIED"):
            raise IncompleteAnswer(f"Gemini stopped early ({reason}), so nothing was saved.")
        if not text.strip():
            raise IncompleteAnswer("Gemini returned an empty answer.")
        return text
    raise IncompleteAnswer("The answer was still cut off after several tries, so nothing was saved.")


def _key(heading: str) -> str:
    return re.sub(r"[^\w]+", " ", heading).strip().lower()


def split_sections(text: str):
    """(what comes before the first "# " heading, [[heading, body], ...])"""
    found = list(_HEADING.finditer(text))
    if not found:
        return text.strip(), []
    ends = [m.start() for m in found[1:]] + [len(text)]
    return text[:found[0].start()].strip(), [[m.group(1).strip(), text[m.end():end].strip("\n")]
                                             for m, end in zip(found, ends)]


def assemble(preamble: str, sections) -> str:
    blocks = [preamble] if preamble else []
    blocks += [f"# {heading}\n{body.strip()}" for heading, body in sections if body.strip()]
    return "\n\n".join(blocks) + "\n"


def _seconds(line: str):
    m = _STAMP.match(line)
    if not m:
        return None
    a, b, c = m.groups()
    return int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)


def _insert(body: str, addition: str) -> str:
    """Into its place in the timeline when the addition starts with a time, otherwise at the end of the section."""
    addition = addition.strip("\n")
    at = _seconds(addition)
    if at is not None:
        lines = body.split("\n")
        for i, line in enumerate(lines):
            later = _seconds(line)
            if later is not None and later > at and not line.startswith((" ", "\t")):
                return "\n".join(lines[:i] + [addition] + lines[i:])
    after_table = body.rstrip().split("\n")[-1].startswith("|") and not addition.startswith("|")
    return body.rstrip() + ("\n\n" if after_table else "\n") + addition


def _place(sections, heading: str, text: str):
    for section in sections:
        if _key(section[0]) == _key(heading):
            section[1] = _insert(section[1], text)
            return
    for section in sections:
        if section[0] == ALSO:
            section[1] = _insert(section[1], text)
            return
    before = next((i for i, s in enumerate(sections) if _key(s[0]) in ("takeaways", "recap", "unclear or unverified")), len(sections))
    sections.insert(before, [ALSO, text.strip("\n")])


def apply_check(notes: str, answer: str):
    """Puts what the check found into the notes. Returns (notes, blocks added, [what could not be verified])."""
    answer = (answer or "").replace("\r\n", "\n").strip()
    answer = _MARKER.sub(lambda m: m.group(1).upper() + m.group(2).replace("*", ""), answer)  # "**Add under: X**" and such
    unverified = [m.strip() for m in re.findall(r"^COULD NOT VERIFY:[ \t]*(.+)$", answer, re.M)]
    blocks = [(h.lstrip("# ").strip(), t) for h, t in _ADD.findall(answer + "\n") if t.strip()]
    if not blocks:
        if "NOTHING MISSING" not in answer.upper() and not unverified:
            raise IncompleteAnswer("the check gave an answer that could not be read")
        return notes, 0, unverified
    preamble, sections = split_sections(notes)
    for heading, text in blocks:
        _place(sections, heading, text)
    return assemble(preamble, sections), len(blocks), unverified


def with_notice(notes: str, lines) -> str:
    """Warnings go above the first section, where the reader sees them first."""
    if not lines:
        return notes
    preamble, sections = split_sections(notes)
    warning = "\n".join(f"> **{line}**" if i == 0 else f"> {line}" for i, line in enumerate(lines))
    if not sections:
        return warning + "\n\n" + notes
    return assemble((preamble + "\n\n" + warning).strip(), sections)


def _table_header(lines):
    for i in range(len(lines) - 1):
        if lines[i].startswith("|") and re.match(r"^\|[\s:|-]+\|$", lines[i + 1]):
            return lines[i].replace(" ", "").lower()
    return None


def _join_bodies(first: str, second: str) -> str:
    """One after the other. A table that simply carries on into the next part loses its repeated header rows."""
    a, b = first.rstrip().split("\n"), second.strip("\n").split("\n")
    if a[-1].startswith("|") and b[0].startswith("|"):
        start = len(a) - 1
        while start and a[start - 1].startswith("|"):
            start -= 1
        if _table_header(a[start:]) == _table_header(b) and _table_header(b):
            return "\n".join(a + b[2:])
    return first.rstrip() + "\n\n" + second.strip("\n")


def join_parts(parts):
    """[notes of part 1, notes of part 2, ...] -> [[heading, body], ...] with every part's writing kept as it is."""
    order, merged = [], {}
    for text in parts:
        preamble, sections = split_sections(text.replace("\r\n", "\n"))
        if preamble:
            sections = [["Walkthrough", preamble]] + sections
        for heading, body in sections:
            key = _key(heading)
            if key not in merged:
                order.append(key)
                merged[key] = [heading, body.strip("\n")]
            else:
                merged[key][1] = _join_bodies(merged[key][1], body)
    order.sort(key=lambda k: 0 if k in MAIN else 2 if k == "unclear or unverified" else 1)
    return [merged[k] for k in order]


def finish_long(joined, answer: str, front=("In short",), back="Takeaways") -> str:
    """The joined sections, framed by the summary and takeaways written for the whole video."""
    answer = answer.replace("\r\n", "\n")
    same = re.findall(r"^SAME:[ \t]*(.+?)[ \t]*=[ \t]*(.+?)[ \t]*$", answer, re.M)
    answer = re.sub(r"^SAME:.*$\n?", "", answer, flags=re.M)
    sections = [list(s) for s in joined]
    for drop, keep in same:
        source = next((s for s in sections if _key(s[0]) == _key(drop)), None)
        target = next((s for s in sections if _key(s[0]) == _key(keep)), None)
        if source and target and source is not target and _key(source[0]) not in MAIN:
            target[1] = _join_bodies(target[1], source[1])
            sections.remove(source)
    preamble, written = split_sections(answer)
    heads = [_key(h) for h in front]
    short = sorted((s for s in written if _key(s[0]) in heads), key=lambda s: heads.index(_key(s[0])))
    takeaways = [s for s in written if _key(s[0]) == _key(back)]
    rest = [s for s in sections if _key(s[0]) not in heads + [_key(back)]]
    unclear = [s for s in rest if _key(s[0]) == "unclear or unverified"]
    return assemble(preamble, short + [s for s in rest if s not in unclear] + takeaways + unclear)
