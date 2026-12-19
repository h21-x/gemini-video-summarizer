"""The notes in the file types the user picked. Everything is made from the saved Markdown on this computer, so another
file type never costs a request. Word and plain text are written here; PDF is printed by a browser already installed."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import notes_html

FORMATS = {"html": "Web page (.html)", "pdf": "PDF (.pdf)", "docx": "Word (.docx)", "txt": "Text (.txt)",
           "md": "Markdown (.md)"}
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)")
_LOCAL = re.compile(r"^(\*\*Source:\*\*[ \t]*)(?![ \t]*https?://)(.+)$", re.M)


def shareable(markdown: str) -> str:
    """Without the folder path of a local video: the file may be sent to someone else."""
    return _LOCAL.sub(lambda m: m.group(1) + re.split(r"[\\/]", m.group(2).strip())[-1], markdown.replace("\r\n", "\n"))


def _bare(text: str) -> str:
    text = _LINK.sub(lambda m: m.group(1) if re.fullmatch(r"[\d:]+", m.group(1)) else f"{m.group(1)} ({m.group(2)})", text)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text)
    text = re.sub(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"\1", text)
    return re.sub(r"`([^`\n]+)`", r"\1", notes_html.plain_symbols(text))


def to_text(markdown: str) -> str:
    out = []
    for line in shareable(markdown).split("\n"):
        if re.match(r"^[ \t]*\|?[ \t]*:?-{2,}[-:| \t]*$", line) and "|" in line:
            continue
        if m := re.match(r"^(#{1,6})[ \t]+(.*)$", line):
            title = _bare(m.group(2))
            out += [title.upper() if len(m.group(1)) == 1 else title]
            continue
        line = re.sub(r"^[ \t]*>[ \t]?", "", line)
        if line.startswith("|"):
            line = "   ".join(c.strip() for c in line.strip("|").split("|"))
        out.append(_bare(line))
    return "\n".join(out).strip() + "\n"


def plain_notes(md_path) -> str:
    """The notes as plain text, ready to paste anywhere."""
    return to_text(Path(md_path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------

def _runs(text: str) -> str:
    out = []
    for i, piece in enumerate(re.split(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", _LINK.sub(
            lambda m: m.group(1) if re.fullmatch(r"[\d:]+", m.group(1)) else f"{m.group(1)} ({m.group(2)})", text))):
        if piece:
            piece = re.sub(r"`([^`\n]+)`", r"\1", notes_html.plain_symbols(piece))
            piece = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", piece)
            bold = "<w:rPr><w:b/></w:rPr>" if i % 2 else ""
            out.append(f'<w:r>{bold}<w:t xml:space="preserve">{escape(piece)}</w:t></w:r>')
    return "".join(out)


def _paragraph(text: str, style: str = "", extra: str = "") -> str:
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + extra
    return f"<w:p>{'<w:pPr>' + props + '</w:pPr>' if props else ''}{_runs(text)}</w:p>"


def _table(rows) -> str:
    cell = lambda c, head: f"<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/></w:tcPr>{_paragraph(f'**{c}**' if head and c else c)}</w:tc>"
    lines = "".join("<w:tr>" + "".join(cell(c, i == 0) for c in r) + "</w:tr>" for i, r in enumerate(rows))
    edges = "".join(f'<w:{e} w:val="single" w:sz="4" w:color="999999"/>' for e in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{edges}</w:tblBorders></w:tblPr>{lines}</w:tbl>' + "<w:p/>"


def _body(markdown: str) -> str:
    lines, out, i, first = shareable(markdown).split("\n"), [], 0, True
    while i < len(lines):
        line = lines[i]
        if not line.strip() or re.match(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$", line):
            i += 1
            continue
        if m := re.match(r"^(#{1,6})[ \t]+(.*)$", line):
            level = len(m.group(1))
            out.append(_paragraph(m.group(2), "Title" if first and level == 1 else f"Heading{min(level, 3)}"))
        elif notes_html._is_table(lines, i):
            rows, j = [notes_html._cells(line)], i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(notes_html._cells(lines[j]))
                j += 1
            width = max(len(r) for r in rows)
            out.append(_table([r + [""] * (width - len(r)) for r in rows]))
            i = j
            continue
        elif item := notes_html._ITEM.match(line):
            depth = len(item.group(1).expandtabs(4)) // 2
            mark = item.group(2) if item.group(2)[0].isdigit() else "•"
            indent = f'<w:ind w:left="{360 + 360 * min(depth, 4)}" w:hanging="270"/>'
            out.append(_paragraph(f"{mark} {item.group(3)}", "ListParagraph", indent))
        elif line.lstrip().startswith(">"):
            out.append(_paragraph(re.sub(r"^[ \t]*>[ \t]?", "", line), "Quote"))
        else:
            out.append(_paragraph(line.strip()))
        first = False
        i += 1
    return "".join(out)


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _styles() -> str:
    def style(ident, name, size, extra="", bold=False, before=0, after=120):
        return (f'<w:style w:type="paragraph" w:styleId="{ident}"><w:name w:val="{name}"/><w:qFormat/>'
                f'<w:pPr><w:spacing w:before="{before}" w:after="{after}"/>{extra}</w:pPr>'
                f'<w:rPr>{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr></w:style>')
    return (f'<?xml version="1.0" encoding="UTF-8"?><w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr>'
            '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Nirmala UI"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>'
            '</w:docDefaults>' + style("Normal", "Normal", 22) + style("Title", "Title", 36, bold=True)
            + style("Heading1", "heading 1", 30, '<w:keepNext/><w:outlineLvl w:val="0"/>', True, 280)
            + style("Heading2", "heading 2", 26, '<w:keepNext/><w:outlineLvl w:val="1"/>', True, 200)
            + style("Heading3", "heading 3", 23, '<w:keepNext/><w:outlineLvl w:val="2"/>', True, 160)
            + style("ListParagraph", "List Paragraph", 22, after=40)
            + style("Quote", "Quote", 22, '<w:ind w:left="360"/><w:shd w:val="clear" w:fill="FFF4D6"/>')
            + "</w:styles>")


def write_docx(markdown: str, target: Path):
    types = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{to}"/></Relationships>')
    document = (f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W}><w:body>{_body(markdown)}'
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/>'
                '</w:sectPr></w:body></w:document>')
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels.format(kind="officeDocument", to="word/document.xml"))
        z.writestr("word/_rels/document.xml.rels", rels.format(kind="styles", to="styles.xml"))
        z.writestr("word/styles.xml", _styles())
        z.writestr("word/document.xml", document)


# ---------------------------------------------------------------------------
# PDF, printed by an installed browser
# ---------------------------------------------------------------------------

def find_browsers():
    """Edge, Chrome, Chromium or Brave, which can print a page to PDF without opening a window."""
    if sys.platform == "win32":
        roots = [os.environ.get(v) for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        places = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                  r"BraveSoftware\Brave-Browser\Application\brave.exe"]
        found = [Path(root) / place for place in places for root in roots if root]
    elif sys.platform == "darwin":
        found = [Path(f"/Applications/{n}.app/Contents/MacOS/{n}") for n in ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser")]
    else:
        found = [Path(p) for n in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge", "brave-browser")
                 if (p := shutil.which(n))]
    return [p for p in found if p.is_file()]


def write_pdf(page: Path, target: Path, browsers=None):
    """Tries each browser in turn: some installations refuse to print without a window."""
    for browser in browsers if browsers is not None else find_browsers():
        with tempfile.TemporaryDirectory(prefix="gvs_pdf_", ignore_cleanup_errors=True) as profile:
            temporary = Path(profile) / "notes.pdf"
            try:
                subprocess.run([str(browser), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                                "--no-first-run", f"--user-data-dir={profile}", f"--print-to-pdf={temporary}",
                                Path(page).resolve().as_uri()], check=True, timeout=90, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                continue
            if temporary.is_file() and temporary.stat().st_size > 1000:
                shutil.move(str(temporary), str(target))
                return
    raise RuntimeError("No browser here can print it automatically. Open the notes and click 'Save as PDF'.")


# ---------------------------------------------------------------------------

def chosen(formats) -> list:
    """The known types among `formats`; at least one, Markdown if none was."""
    return [f for f in FORMATS if f in formats] or ["md"]


def export(md_path, formats, folder=None):
    """Makes the chosen file types from the notes, in `folder` (default: beside them). Returns ({format: path}, [problems]).
    If none of them could be made, the Markdown file is made instead, so there is always a file to open."""
    md_path = Path(md_path)
    folder = Path(folder or md_path.parent)
    made, problems = {}, []
    for fmt in chosen(formats):
        try:
            target = folder / f"{md_path.stem}.{fmt}"
            if fmt == "md" and target == md_path:
                made[fmt] = target
                continue
            if target.is_file() and target.stat().st_mtime >= md_path.stat().st_mtime:
                made[fmt] = target
                continue
            folder.mkdir(parents=True, exist_ok=True)
            markdown = md_path.read_text(encoding="utf-8-sig")
            if fmt == "html":
                made[fmt] = notes_html.write(md_path, target)
                continue
            temporary = target.with_name(target.name + ".part")
            if fmt == "md":
                temporary.write_text(markdown, encoding="utf-8")
            elif fmt == "txt":
                temporary.write_text(to_text(markdown), encoding="utf-8")
            elif fmt == "docx":
                write_docx(markdown, temporary)
            else:
                write_pdf(notes_html.ensure(md_path), temporary)
            os.replace(temporary, target)
            made[fmt] = target
        except Exception as e:
            problems.append(f"{FORMATS[fmt]} file not made: {e}")
    if not made and "md" not in chosen(formats):
        folder.mkdir(parents=True, exist_ok=True)
        made["md"] = folder / f"{md_path.stem}.md"
        made["md"].write_text(md_path.read_text(encoding="utf-8-sig"), encoding="utf-8")
        problems.append("The Markdown file was saved instead.")
    return made, problems
