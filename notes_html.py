"""Turns saved notes (Markdown) into one self-contained page: contents list, Share, Copy, Save as PDF, light and dark.

The text comes from a model that watched a video, so it is treated as untrusted: everything is escaped first, only http
and https links become links, the page loads nothing from the internet, and only its own script may run."""
import base64
import hashlib
import html
import os
import re
from pathlib import Path

from appdir import local_time

_SYMBOLS = {"rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒", "leftrightarrow": "↔", "to": "→", "times": "×",
            "div": "÷", "pm": "±", "approx": "≈", "neq": "≠", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "cdot": "·",
            "infty": "∞", "degree": "°", "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ",
            "theta": "θ", "lambda": "λ", "mu": "μ", "pi": "π", "sigma": "σ", "Sigma": "Σ", "sum": "∑", "sqrt": "√"}
_META = re.compile(r"^\*\*(Source|Category|Style|Tags|Model|Generated):\*\*[ \t]*(.*)$")
_ITEM = re.compile(r"^([ \t]*)([-*+]|\d{1,3}[.)])[ \t]+(.*)$")
_STAMP = re.compile(r"(?<![\w:/=.\[])(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?![\w:\]])")


def plain_symbols(text: str) -> str:
    """Maths written as codes, such as $\\rightarrow$, becomes the character a reader expects."""
    swap = lambda m: _SYMBOLS.get(m.group(1), m.group(0))
    text = re.sub(r"\$\s*\\([A-Za-z]+)\s*\$", swap, text)
    return re.sub(r"\\([A-Za-z]+)(?![A-Za-z{])", swap, text)


def _inline(text: str, video: str) -> str:
    kept = []

    def keep(markup):
        kept.append(markup)
        return f"\x00{len(kept) - 1}\x00"

    def link(label, url):
        return keep(f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{label}</a>')

    text = text.replace("\x00", "")
    text = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = plain_symbols(text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)",
                  lambda m: link(html.escape(m.group(1)), m.group(2)), text)
    text = re.sub(r"https?://[^\s<>\"'\x00]*[^\s<>\"'\x00.,;:!?)\]]", lambda m: link(html.escape(m.group(0)), m.group(0)), text)
    if video:  # a plain time becomes a link to that moment of the video
        def moment(m):
            seconds = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            return link(m.group(0), f"{video}{'&' if '?' in video else '?'}t={seconds}s")
        text = _STAMP.sub(moment, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"<em>\1</em>", text)
    for _ in range(2):  # a link label may itself hold a kept piece
        text = re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return text


def _cells(line: str):
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _is_table(lines, i) -> bool:
    return (lines[i].lstrip().startswith("|") and i + 1 < len(lines)
            and bool(re.match(r"^[ \t]*\|?[ \t]*:?-{2,}[-:| \t]*$", lines[i + 1])))


def _list(lines, i, video):
    """A list with its nested lists, starting at line i. Returns (markup, next line)."""
    first = _ITEM.match(lines[i])
    indent, ordered = len(first.group(1).expandtabs(4)), first.group(2)[0].isdigit()
    items = []
    while i < len(lines):
        m = _ITEM.match(lines[i])
        if m:
            level = len(m.group(1).expandtabs(4))
            if level < indent:
                break
            if level >= indent + 2 and items:
                inner, i = _list(lines, i, video)
                items[-1] += inner
                continue
            if m.group(2)[0].isdigit() != ordered:
                break
            items.append(_inline(m.group(3), video))
            i += 1
        elif lines[i].strip() and lines[i].startswith((" ", "\t")) and items:
            items[-1] += " " + _inline(lines[i].strip(), video)
            i += 1
        elif not lines[i].strip() and i + 1 < len(lines) and _ITEM.match(lines[i + 1]):
            i += 1
        else:
            break
    tag = "ol" if ordered else "ul"
    start = f' start="{int(first.group(2)[:-1])}"' if ordered and first.group(2)[:-1] != "1" else ""
    return f"<{tag}{start}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>", i


def to_html(markdown: str, video: str = ""):
    """(markup, [(anchor, heading)]) for the body of a summary. "# " headings are its sections."""
    lines = markdown.replace("\r\n", "\n").split("\n")
    out, contents, i = [], [], 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.lstrip().startswith("```"):
            end = next((j for j in range(i + 1, len(lines)) if lines[j].lstrip().startswith("```")), len(lines))
            out.append(f"<pre><code>{html.escape(chr(10).join(lines[i + 1:end]))}</code></pre>")
            i = end + 1
        elif m := re.match(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", line):
            level = min(len(m.group(1)) + 1, 5)
            if level == 2:
                anchor = f"s{len(contents) + 1}"
                contents.append((anchor, m.group(2)))
                out.append(f'<h2 id="{anchor}">{_inline(m.group(2), "")}</h2>')
            else:
                out.append(f"<h{level}>{_inline(m.group(2), video)}</h{level}>")
            i += 1
        elif re.match(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$", line):
            out.append("<hr>")
            i += 1
        elif _is_table(lines, i):
            rows, j = [_cells(line)], i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(_cells(lines[j]))
                j += 1
            head = "".join(f"<th>{_inline(c, video)}</th>" for c in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{_inline(c, video)}</td>" for c in r) + "</tr>" for r in rows[1:])
            out.append(f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
            i = j
        elif line.lstrip().startswith(">"):
            quoted = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                quoted.append(re.sub(r"^[ \t]*>[ \t]?", "", lines[i]))
                i += 1
            out.append("<blockquote>" + "<br>".join(_inline(q, video) for q in quoted if q) + "</blockquote>")
        elif _ITEM.match(line):
            markup, i = _list(lines, i, video)
            out.append(markup)
        else:
            paragraph = []
            while i < len(lines) and lines[i].strip() and not (
                    _ITEM.match(lines[i]) or _is_table(lines, i) or lines[i].lstrip().startswith(("#", ">", "```"))):
                paragraph.append(_inline(lines[i].strip(), video))
                i += 1
            if not paragraph:  # a line that only looks like a heading or the like
                paragraph, i = [_inline(line, video)], i + 1
            out.append("<p>" + "<br>".join(paragraph) + "</p>")
    return "\n".join(out), contents


_STYLE = """
:root{--paper:#fff;--ink:#1d1d1f;--soft:#5f6368;--line:#d9dbe0;--panel:#f5f6f8;--link:#0b57d0;--warn:#fff4d6;--warnline:#c98a00}
:root[data-theme=dark]{--paper:#141517;--ink:#e6e6e8;--soft:#a0a4ab;--line:#34363b;--panel:#1d1f22;--link:#8ab4f8;--warn:#332a12;--warnline:#d9a520}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font:17px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans",sans-serif}
a{color:var(--link)}
.bar{position:sticky;top:0;z-index:2;display:flex;flex-wrap:wrap;gap:6px;justify-content:flex-end;padding:8px 16px;background:var(--paper);border-bottom:1px solid var(--line)}
button,.menu a{font:inherit;font-size:14px;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 12px;cursor:pointer;text-decoration:none}
button:hover,.menu a:hover{border-color:var(--soft)}
:focus-visible{outline:2px solid var(--link);outline-offset:2px}
.menu{position:absolute;right:16px;top:100%;display:flex;flex-direction:column;gap:4px;padding:8px;min-width:200px;background:var(--paper);border:1px solid var(--line);border-radius:8px;box-shadow:0 8px 24px #0003}
.menu[hidden]{display:none}
.menu button,.menu a{text-align:left}
.said{margin-right:auto;align-self:center;font-size:14px;color:var(--soft)}
.page{max-width:1100px;margin:0 auto;padding:24px 20px 64px;display:grid;grid-template-columns:220px minmax(0,1fr);gap:40px}
nav{position:sticky;top:64px;align-self:start;font-size:14px;max-height:calc(100vh - 80px);overflow:auto}
nav a{display:block;padding:4px 0;color:var(--soft);text-decoration:none}
nav a:hover{color:var(--ink)}
article{max-width:75ch;overflow-wrap:break-word}
h1{font-size:28px;line-height:1.25;margin:0 0 8px}
h2{font-size:21px;margin:36px 0 10px;padding-bottom:4px;border-bottom:1px solid var(--line);scroll-margin-top:60px}
h3{font-size:18px;margin:24px 0 8px}
h4,h5{font-size:16px;margin:18px 0 6px}
.facts{margin:0;font-size:14px;color:var(--soft)}
p,ul,ol{margin:0 0 12px}
ul,ol{padding-left:22px}
li{margin:3px 0}
.table{overflow-x:auto;margin:0 0 16px}
table{border-collapse:collapse;width:100%;font-size:15px}
th,td{border:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}
th{background:var(--panel)}
code,pre{font-family:ui-monospace,Consolas,"DejaVu Sans Mono",monospace;font-size:14px;background:var(--panel);border-radius:4px}
code{padding:1px 4px}
pre{padding:12px;overflow-x:auto}
pre code{padding:0}
blockquote{margin:0 0 16px;padding:10px 14px;background:var(--warn);border-left:4px solid var(--warnline)}
hr{border:0;border-top:1px solid var(--line)}
@media (max-width:820px){.page{grid-template-columns:minmax(0,1fr);gap:16px}.bar{justify-content:flex-start}.facts{overflow-wrap:anywhere}nav{position:static;max-height:none;border-bottom:1px solid var(--line);padding-bottom:8px}}
@media print{
:root,:root[data-theme=dark]{--paper:#fff;--ink:#000;--soft:#444;--line:#bbb;--panel:#f2f2f2;--link:#000;--warn:#f2f2f2;--warnline:#666}
.bar,nav{display:none}
.page{display:block;max-width:none;padding:0}
article{max-width:none}
body{font-size:11pt}
h2,h3,h4{break-after:avoid}
tr,li,blockquote,pre{break-inside:avoid}
.table{overflow:visible}
pre{white-space:pre-wrap}
}
@page{margin:16mm}
"""

_SCRIPT = """
(function () {
  var root = document.documentElement, $ = function (id) { return document.getElementById(id); };
  var menu = $('menu'), said = $('said'), notes = $('notes'), title = document.title, video = document.body.dataset.video;
  function remember(v) { try { if (v) localStorage.setItem('gvs-theme', v); return localStorage.getItem('gvs-theme'); } catch (e) { return null; } }
  root.dataset.theme = remember() || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  $('theme').onclick = function () { root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'; remember(root.dataset.theme); };
  $('pdf').onclick = function () { window.print(); };
  function say(t) { said.textContent = t; clearTimeout(say.t); say.t = setTimeout(function () { said.textContent = ''; }, 4000); }
  function short() {
    var h = notes.querySelector('h2'), p = h && h.nextElementSibling;
    return [title, p && p.tagName === 'P' ? p.innerText : '', video].filter(Boolean).join('\\n\\n');
  }
  function copy(text) {
    function old() {
      var t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select();
      var ok = document.execCommand('copy'); t.remove(); say(ok ? 'Copied' : 'Could not copy');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { say('Copied'); }, old);
    else old();
  }
  function page() { return '<!doctype html>\\n' + root.outerHTML; }
  function name() { return (title.replace(/[\\\\/:*?"<>|]+/g, ' ').trim() || 'notes') + '.html'; }
  function open(on) {
    menu.hidden = !on; $('share').setAttribute('aria-expanded', on);
    if (on) {
      var text = short();
      $('mail').href = 'mailto:?subject=' + encodeURIComponent(title) + '&body=' + encodeURIComponent(text.slice(0, 1500));
      $('whatsapp').href = 'https://wa.me/?text=' + encodeURIComponent(text.slice(0, 1500));
      $('telegram').href = 'https://t.me/share/url?url=' + encodeURIComponent(video || ' ') + '&text=' + encodeURIComponent(text.slice(0, 1500));
    }
  }
  $('copy').onclick = function () { copy([title, notes.innerText, video].filter(Boolean).join('\\n\\n')); };
  $('share').onclick = function (e) { e.stopPropagation(); open(menu.hidden); };
  $('apps').hidden = !navigator.share;
  $('apps').onclick = function () {
    var data = {title: title, text: short()};
    try {
      var file = new File([page()], name(), {type: 'text/html'});
      if (navigator.canShare && navigator.canShare({files: [file]})) data.files = [file];
    } catch (e) {}
    navigator.share(data).catch(function (e) { if (e.name !== 'AbortError') say('This browser could not share. Use another option.'); });
  };
  $('summary').onclick = function () { copy(short()); };
  $('save').onclick = function () {
    var a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([page()], {type: 'text/html'}));
    a.download = name(); document.body.appendChild(a); a.click(); a.remove(); say('Saved a copy to send as a file');
  };
  document.addEventListener('click', function (e) { if (!menu.hidden && e.target !== $('share')) open(false); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') open(false); });
})();
"""

_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode("utf-8")).digest()).decode("ascii")


def page(markdown: str) -> str:
    """The whole page for one saved summary."""
    lines = markdown.replace("\r\n", "\n").split("\n")
    title, meta, start = "Notes", {}, 0
    for i, line in enumerate(lines):
        if i == 0 and line.startswith("# "):
            title, start = line[2:].strip(), 1
        elif m := _META.match(line):
            meta[m.group(1)], start = m.group(2).strip(), i + 1
        elif line.strip():
            break
    source = meta.get("Source", "")
    online = source.lower().startswith(("http://", "https://"))
    video = source if online and re.search(r"//(www\.|m\.)?(youtube\.com|youtu\.be)/", source) else ""
    body, contents = to_html("\n".join(lines[start:]), video)
    facts = []
    if online:
        facts.append(f'<a href="{html.escape(source)}" target="_blank" rel="noopener noreferrer">Watch the video</a>')
    elif source:  # only the file's name: a full path would tell whoever receives the notes where your files are
        facts.append(html.escape(re.split(r"[\\/]", source)[-1]))
    if re.match(r"\d{4}-\d\d-\d\dT", meta.get("Generated", "")):  # older notes saved the raw date
        meta["Generated"] = local_time(meta["Generated"])
    facts += [html.escape(meta[k]) for k in ("Category", "Style", "Generated", "Tags") if meta.get(k, "-") != "-"]
    nav = "".join(f'<a href="#{a}">{_inline(h, "")}</a>' for a, h in contents)
    csp = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{_SCRIPT_HASH}'; base-uri 'none'; "
           "form-action 'none'")
    t = html.escape(plain_symbols(title))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<title>{t}</title>
<style>{_STYLE}</style>
</head>
<body data-video="{html.escape(source if online else "")}">
<div class="bar">
<span class="said" id="said" role="status"></span>
<button id="copy" type="button">Copy to clipboard</button>
<button id="share" type="button" aria-haspopup="true" aria-expanded="false">Share</button>
<button id="pdf" type="button" title="Choose &quot;Save as PDF&quot; as the printer">Save as PDF</button>
<button id="theme" type="button">Light / dark</button>
<div class="menu" id="menu" hidden>
<button id="apps" type="button">Share with apps...</button>
<a id="whatsapp" target="_blank" rel="noopener noreferrer">WhatsApp</a>
<a id="telegram" target="_blank" rel="noopener noreferrer">Telegram</a>
<a id="mail">Email</a>
<button id="summary" type="button">Copy short summary</button>
<button id="save" type="button">Save a copy to send</button>
</div>
</div>
<div class="page">
<nav aria-label="Contents">{nav}</nav>
<article>
<h1>{t}</h1>
<p class="facts">{" · ".join(facts)}</p>
<div id="notes">
{body}
</div>
</article>
</div>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def write(md_path, target=None) -> Path:
    """Saves the page (beside the Markdown file unless told otherwise). Written to a temporary file first, so it is never
    half there."""
    md_path = Path(md_path)
    target = Path(target) if target else md_path.with_suffix(".html")
    temporary = target.with_name(target.name + ".part")
    temporary.write_text(page(md_path.read_text(encoding="utf-8-sig")), encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    return target


def ensure(path) -> Path:
    """The page for a saved summary, made now if it is missing or older (older summaries have none yet). No API use."""
    path = Path(path)
    if path.suffix.lower() != ".md" or not path.is_file():
        return path
    target = path.with_suffix(".html")
    if target.is_file() and target.stat().st_mtime >= path.stat().st_mtime:
        return target
    return write(path)
