"""Text documents: DOCX, ODT, RTF, TXT, Markdown, HTML, EPUB, PDF.

Everything goes through an HTML intermediate; LibreOffice is used when it is
installed for the conversions where layout fidelity matters.
"""

from __future__ import annotations

import base64
import datetime as dt
import html as htmllib
import io
import re
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from rayonite import filetypes
from rayonite.engine import office
from rayonite.engine.base import Context, EngineError, Result
from rayonite.i18n import _

BASE_TARGETS = ["pdf", "docx", "md", "txt", "html", "epub"]
OFFICE_TARGETS = ["odt", "rtf"]
OFFICE_SOURCES = {"docx", "doc", "odt", "rtf", "docm", "dotx", "pages"}
# Characters XML (so DOCX and EPUB) cannot hold, e.g. the ESC of ANSI colours in a log file.
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_XML_NAME = re.compile(r"[A-Za-z_][\w.-]*\Z")  # tag or attribute name without a namespace prefix
_BLOCK_TAGS = {"address", "article", "aside", "blockquote", "dd", "details", "dialog", "div", "dl", "dt", "fieldset",
               "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr",
               "li", "main", "nav", "ol", "p", "pre", "section", "table", "ul"}

CSS = """
body { font-family: 'Inter', 'Segoe UI', 'Helvetica Neue', Arial, sans-serif; font-size: 11pt;
       line-height: 1.55; color: #1f1a17; max-width: 46em; margin: 2.5em auto; padding: 0 1.2em; }
h1, h2, h3, h4 { line-height: 1.25; color: #111; margin: 1.4em 0 0.5em; }
h1 { font-size: 1.9em; } h2 { font-size: 1.45em; } h3 { font-size: 1.2em; }
p { margin: 0 0 0.85em; }
img { max-width: 100%; height: auto; }
pre, code { font-family: 'JetBrains Mono', Consolas, 'DejaVu Sans Mono', monospace; font-size: 0.92em; }
pre { background: #f6f3f0; padding: 0.8em 1em; border-radius: 6px; overflow-x: auto; white-space: pre-wrap; }
blockquote { margin: 1em 0; padding: 0.2em 1em; border-left: 3px solid #ff7a2e; color: #5a4d44; }
table { border-collapse: collapse; margin: 1em 0; }
th, td { border: 1px solid #d9d0c9; padding: 0.35em 0.7em; text-align: left; vertical-align: top; }
th { background: #faf3ec; }
a { color: #e8590c; }
"""

PDF_CSS = """
body { font-family: sans-serif; font-size: 11pt; line-height: 1.45; color: #1f1a17; }
h1 { font-size: 20pt; margin-top: 12pt; } h2 { font-size: 16pt; margin-top: 10pt; } h3 { font-size: 13pt; }
p { margin-bottom: 7pt; }
pre { font-family: monospace; font-size: 9pt; background-color: #f4f1ee; }
code { font-family: monospace; }
blockquote { margin-left: 14pt; color: #5a4d44; }
th { background-color: #f3ede8; }
"""


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    if own in ("doc", "pages") and not office.available():
        return []
    targets = BASE_TARGETS + (OFFICE_TARGETS if office.available() else [])
    return [t for t in targets if t != own]


# ---------------------------------------------------------------------------
# Readers -> HTML body
# ---------------------------------------------------------------------------

def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", "replace")


def markdown_to_html(md: str) -> str:
    import markdown

    return markdown.markdown(md, extensions=["extra", "sane_lists"], output_format="xhtml")


def text_to_html(text: str) -> str:
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    parts = []
    for block in blocks:
        if not block.strip():
            continue
        lines = [htmllib.escape(line) for line in block.split("\n")]
        parts.append("<p>" + "<br/>".join(lines) + "</p>")
    return "\n".join(parts)


def read_as_html(ctx: Context, src: Path) -> tuple[str, str]:
    """Return (html_body, title)."""
    ext = filetypes.normalized_format(src)
    title = filetypes.stem(src)
    if ext in ("docx", "docm", "dotx"):
        import mammoth

        with src.open("rb") as fh:
            result = mammoth.convert_to_html(fh)
        return result.value, _docx_title(src) or title
    if ext == "md":
        return markdown_to_html(read_text_file(src)), title
    if ext == "txt":
        return text_to_html(read_text_file(src)), title
    if ext == "html":
        return _html_body(read_text_file(src), src.parent)
    if ext == "epub":
        return read_epub(src)
    if ext == "rtf" and not office.available():
        from striprtf.striprtf import rtf_to_text

        return text_to_html(rtf_to_text(read_text_file(src))), title
    if ext == "odt" and not office.available():
        return _odt_html(src), title
    if ext in OFFICE_SOURCES or ext in ("odt", "rtf"):
        converted = office.convert(ctx, src, "docx")
        import mammoth

        with converted.open("rb") as fh:
            return mammoth.convert_to_html(fh).value, title
    raise EngineError(_("Unsupported document format."))


def _docx_title(path: Path) -> str | None:
    try:
        from docx import Document

        return Document(str(path)).core_properties.title or None
    except Exception:
        return None


def _html_body(text: str, base_dir: Path) -> tuple[str, str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "iframe", "form", "nav"]):
        tag.decompose()
    base = base_dir.resolve()
    for img in soup.find_all("img"):
        src = img.get("src", "")
        # Only images from the page's own folder: a crafted page must not pull other local files in, nor make
        # Windows reach a host ('//host/x.png', '\\host\share\x.png') just to resolve the path.
        if src and not src.startswith(("data:", "http:", "https:")) and not Path(src).anchor:
            local = (base_dir / src).resolve()
            if local.is_relative_to(base) and local.is_file() and filetypes.category(local) == filetypes.IMAGE:
                img["src"] = _data_uri(local.read_bytes(), local.suffix)
    body = soup.body or soup
    return body.decode_contents(), title


def _data_uri(data: bytes, suffix: str) -> str:
    mime = {".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}.get(
        suffix.lower(), "image/jpeg")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _odt_html(src: Path) -> str:
    from odf import teletype
    from odf.opendocument import load
    from odf.text import H, P

    doc = load(str(src))
    parts = []
    for element in doc.text.childNodes:
        if element.qname == H().qname:
            parts.append(f"<h2>{htmllib.escape(teletype.extractText(element))}</h2>")
        elif element.qname == P().qname:
            parts.append(f"<p>{htmllib.escape(teletype.extractText(element))}</p>")
    return "\n".join(parts)


def read_epub(src: Path) -> tuple[str, str]:
    from bs4 import BeautifulSoup

    with zipfile.ZipFile(src) as zf:
        container = BeautifulSoup(zf.read("META-INF/container.xml"), "xml")
        opf_path = container.find("rootfile")["full-path"]
        opf = BeautifulSoup(zf.read(opf_path), "xml")
        base = PurePosixPath(opf_path).parent
        title_tag = opf.find("dc:title") or opf.find("title")
        title = title_tag.get_text(strip=True) if title_tag else filetypes.stem(src)
        manifest = {item["id"]: item for item in opf.find_all("item")}
        parts = []
        for ref in opf.find_all("itemref"):
            item = manifest.get(ref.get("idref"))
            if item is None or "html" not in item.get("media-type", ""):
                continue
            path = (base / item["href"]).as_posix()
            try:
                content = zf.read(path)
            except KeyError:
                continue
            soup = BeautifulSoup(content, "html.parser")
            chapter_dir = PurePosixPath(path).parent
            for img in soup.find_all("img"):
                ref_src = img.get("src", "")
                img_path = _normalize_posix(chapter_dir / ref_src)
                try:
                    img["src"] = _data_uri(zf.read(img_path), PurePosixPath(img_path).suffix)
                except KeyError:
                    img.decompose()
            body = soup.body or soup
            parts.append(body.decode_contents())
    return "\n".join(parts), title


def _normalize_posix(path: PurePosixPath) -> str:
    out: list[str] = []
    for part in path.parts:
        if part == "..":
            if out:
                out.pop()
        elif part not in (".", ""):
            out.append(part)
    return "/".join(out)


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------

def wrap_html(body: str, title: str) -> str:
    return (f"<!DOCTYPE html>\n<html>\n<head>\n<meta charset=\"utf-8\"/>\n"
            f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"/>\n"
            f"<title>{htmllib.escape(title)}</title>\n<style>{CSS}</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n")


def html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    blocks = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "tr"]):
        if el.find_parent(["li", "blockquote", "pre"]) and el.name not in ("li",):
            continue
        if el.name == "tr":
            blocks.append("\t".join(c.get_text(" ", strip=True) for c in el.find_all(["td", "th"])))
        elif el.name == "li":
            blocks.append("• " + el.get_text(" ", strip=True))
        elif el.name == "pre":
            blocks.append(el.get_text())
        else:
            blocks.append(el.get_text(" ", strip=True))
    if not blocks:
        return soup.get_text("\n").strip() + "\n"
    return "\n\n".join(b for b in blocks if b.strip()) + "\n"


def html_to_markdown(html: str) -> str:
    from markdownify import markdownify

    md = markdownify(html, heading_style="ATX", bullets="-", strip=["script", "style"])
    md = re.sub(r"!\[([^\]]*)\]\(data:[^)]+\)", r"![\1](image)", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"


def _extract_images(html: str, folder: Path) -> str:
    """Replace data URIs by files in `folder` (for renderers that need real files)."""
    counter = [0]

    def repl(match: re.Match) -> str:
        mime, data = match.group(1), match.group(2)
        ext = {"image/png": "png", "image/gif": "gif", "image/jpeg": "jpg", "image/webp": "webp",
               "image/svg+xml": "svg"}.get(mime, "png")
        counter[0] += 1
        name = f"img{counter[0]}.{ext}"
        raw = base64.b64decode(data)
        if ext in ("webp", "svg", "gif"):
            try:
                from rayonite.engine import images

                path = folder / f"img{counter[0]}.png"
                tmp = folder / name
                tmp.write_bytes(raw)
                images.save(images.load(tmp), path, "png", keep_metadata=False)
                return f'src="{path.name}"'
            except Exception:
                return 'src=""'
        (folder / name).write_bytes(raw)
        return f'src="{name}"'

    return re.sub(r'src="data:(image/[\w+.-]+);base64,([^"]+)"', repl, html)


def _box_inline_images(soup) -> None:
    """Put inline content holding an image in its own <div> when it sits among blocks: otherwise MuPDF's
    Story silently drops about a page of the text after such an image when it does not fit on the page."""
    from bs4 import Tag

    for parent in [soup, *soup.find_all(True)]:
        children = list(parent.children)
        if not any(getattr(c, "name", None) in _BLOCK_TAGS for c in children):
            continue
        run: list = []
        for node in [*children, None]:
            if node is not None and getattr(node, "name", None) not in _BLOCK_TAGS:
                run.append(node)
                continue
            if any(isinstance(n, Tag) and (n.name == "img" or n.find("img")) for n in run):
                div = soup.new_tag("div")
                run[0].insert_before(div)
                for n in run:
                    div.append(n.extract())
            run = []


def _drop_xml_illegal(soup) -> None:
    """Characters XML cannot hold, removed once parsed: references such as &#27; (kept as is in Markdown
    output) only become characters then."""
    for s in soup.find_all(string=_XML_ILLEGAL):
        s.replace_with(type(s)(_XML_ILLEGAL.sub("", s)))
    for tag in soup.find_all(True):
        for attr, value in tag.attrs.items():
            tag[attr] = (_XML_ILLEGAL.sub("", value) if isinstance(value, str)
                         else [_XML_ILLEGAL.sub("", v) for v in value])


def _xml_qname(name: str, declared: set[str]) -> bool:
    """Whether a tag or attribute name is valid XML with its namespace prefix, if any, declared."""
    prefix, _sep, local = name.rpartition(":")
    return bool(_XML_NAME.match(local) and (not prefix or (prefix in declared and _XML_NAME.match(prefix))))


def html_to_pdf(ctx: Context, html: str, out: Path, title: str = "") -> None:
    import pymupdf
    from bs4 import BeautifulSoup

    folder = ctx.temp_dir()
    html = _extract_images(html, folder)
    soup = BeautifulSoup(html, "html.parser")
    content_width = pymupdf.paper_rect("a4").width - 2 * 56
    for img in soup.find_all("img"):
        path = folder / img.get("src", "")
        if path.parent == folder and path.is_file():  # an extracted image, never a page's '//host/x.png'
            try:
                from PIL import Image

                with Image.open(path) as im:
                    w = im.width * 0.75
                if w > content_width:
                    img["width"] = str(int(content_width))
                    if img.has_attr("height"):
                        del img["height"]
            except Exception:
                pass
    _box_inline_images(soup)
    archive = pymupdf.Archive(str(folder))
    story = pymupdf.Story(html=str(soup), user_css=PDF_CSS, archive=archive)
    writer = pymupdf.DocumentWriter(str(out))
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (56, 56, -56, -56)
    more = True
    pages = 0
    while more:
        ctx.check()
        device = writer.begin_page(mediabox)
        more, _filled = story.place(where)
        story.draw(device)
        writer.end_page()
        pages += 1
        if pages > 5000:
            break
    writer.close()
    if title:
        doc = pymupdf.open(str(out))
        doc.set_metadata({"title": title, "producer": "Rayonite"})
        doc.saveIncr()
        doc.close()


def html_to_docx(html: str, out: Path, title: str = "") -> None:
    from bs4 import BeautifulSoup
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    if title:
        doc.core_properties.title = _XML_ILLEGAL.sub("", title)
    soup = BeautifulSoup(html, "html.parser")
    _drop_xml_illegal(soup)
    root = soup.body or soup
    writer = _DocxWriter(doc)
    for child in list(root.children):
        writer.block(child)
    doc.save(str(out))


class _DocxWriter:
    BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre", "blockquote", "table", "hr",
              "div", "section", "article", "main", "header", "footer", "figure", "img", "dl"}

    def __init__(self, doc):
        self.doc = doc
        from docx.shared import Inches

        section = doc.sections[0]
        self.max_width = section.page_width - section.left_margin - section.right_margin or Inches(6)

    def block(self, node, list_level: int = 0) -> None:
        from bs4 import NavigableString, Tag

        if isinstance(node, NavigableString):
            text = str(node)
            if text.strip() and type(node).__name__ == "NavigableString":
                p = self.doc.add_paragraph()
                self._run(p, re.sub(r"\s+", " ", text).strip(), {})
            return
        if not isinstance(node, Tag):
            return
        name = node.name
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            p = self.doc.add_heading(level=min(int(name[1]), 9))
            self.inline(p, node, {})
        elif name == "p":
            if node.find(self.BLOCKS - {"img"}):
                for child in list(node.children):
                    self.block(child, list_level)
                return
            p = self.doc.add_paragraph()
            self.inline(p, node, {})
        elif name in ("ul", "ol"):
            style = "List Bullet" if name == "ul" else "List Number"
            if list_level:
                style += f" {min(3, list_level + 1)}"
            for li in node.find_all("li", recursive=False):
                p = self.doc.add_paragraph(style=style)
                self.inline(p, li, {}, skip={"ul", "ol"})
                for sub in li.find_all(["ul", "ol"], recursive=False):
                    self.block(sub, list_level + 1)
        elif name == "pre":
            from docx.shared import Pt

            p = self.doc.add_paragraph()
            run = p.add_run(node.get_text())
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
        elif name == "blockquote":
            for child in list(node.children):
                if getattr(child, "name", None) == "p":
                    p = self.doc.add_paragraph(style="Quote")
                    self.inline(p, child, {})
                else:
                    self.block(child, list_level)
        elif name == "table":
            self.table(node)
        elif name == "hr":
            self.doc.add_paragraph("")
        elif name == "img":
            p = self.doc.add_paragraph()
            self.image(p.add_run(), node)
        elif name == "br":
            self.doc.add_paragraph("")
        elif name in self.BLOCKS or name in ("body", "html", "dl", "dd", "dt", "figcaption", "span", "center"):
            if name in ("span", "dd", "dt", "figcaption") and not node.find(self.BLOCKS):
                p = self.doc.add_paragraph()
                self.inline(p, node, {})
                return
            for child in list(node.children):
                self.block(child, list_level)
        else:
            p = self.doc.add_paragraph()
            self.inline(p, node, {})

    def inline(self, paragraph, node, fmt: dict, skip: set | None = None) -> None:
        from bs4 import NavigableString, Tag

        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child).__name__ != "NavigableString":
                    continue
                text = re.sub(r"\s+", " ", str(child))
                if text:
                    self._run(paragraph, text, fmt)
                continue
            if not isinstance(child, Tag) or (skip and child.name in skip):
                continue
            name = child.name
            sub = dict(fmt)
            if name in ("b", "strong"):
                sub["bold"] = True
            elif name in ("i", "em", "cite"):
                sub["italic"] = True
            elif name == "u":
                sub["underline"] = True
            elif name in ("s", "del", "strike"):
                sub["strike"] = True
            elif name in ("code", "kbd", "samp"):
                sub["code"] = True
            elif name == "a":
                sub["link"] = True
            elif name == "sup":
                sub["sup"] = True
            elif name == "sub":
                sub["sub"] = True
            elif name == "br":
                paragraph.add_run().add_break()
                continue
            elif name == "img":
                self.image(paragraph.add_run(), child)
                continue
            self.inline(paragraph, child, sub, skip)

    def _run(self, paragraph, text: str, fmt: dict):
        from docx.shared import Pt, RGBColor

        if not paragraph.runs:
            text = text.lstrip()
            if not text:
                return None
        run = paragraph.add_run(text)
        run.bold = fmt.get("bold") or None
        run.italic = fmt.get("italic") or None
        if fmt.get("underline") or fmt.get("link"):
            run.underline = True
        if fmt.get("link"):
            run.font.color.rgb = RGBColor(0xE8, 0x59, 0x0C)
        if fmt.get("strike"):
            run.font.strike = True
        if fmt.get("code"):
            run.font.name = "Consolas"
            run.font.size = Pt(10)
        if fmt.get("sup"):
            run.font.superscript = True
        if fmt.get("sub"):
            run.font.subscript = True
        return run

    def image(self, run, node) -> None:
        from docx.shared import Emu

        src = node.get("src", "")
        m = re.match(r"data:image/[\w+.-]+;base64,(.*)", src, re.S)
        if not m:
            return
        try:
            from PIL import Image

            raw = base64.b64decode(m.group(1))
            with Image.open(io.BytesIO(raw)) as im:
                width_px = im.width
                if im.format not in ("PNG", "JPEG", "GIF", "BMP"):
                    buf = io.BytesIO()
                    im.convert("RGBA").save(buf, "PNG")
                    raw = buf.getvalue()
            width = min(int(self.max_width), int(width_px / 96 * 914400))
            run.add_picture(io.BytesIO(raw), width=Emu(width))
        except Exception:
            return

    def table(self, node) -> None:
        rows = node.find_all("tr")
        if not rows:
            return
        cols = max(len(r.find_all(["td", "th"])) for r in rows)
        if cols == 0:
            return
        table = self.doc.add_table(rows=len(rows), cols=cols)
        try:
            table.style = "Table Grid"
        except Exception:
            pass
        for r, row in enumerate(rows):
            for c, cell in enumerate(row.find_all(["td", "th"])):
                target = table.cell(r, c).paragraphs[0]
                self.inline(target, cell, {"bold": True} if cell.name == "th" else {})


def write_epub(html: str, out: Path, title: str, author: str = "", language: str = "en") -> None:
    from bs4 import BeautifulSoup
    from bs4.element import CData, PreformattedString

    title, author = _XML_ILLEGAL.sub("", title), _XML_ILLEGAL.sub("", author)
    soup = BeautifulSoup(html, "html.parser")
    _drop_xml_illegal(soup)
    # Chapters are XHTML: drop comments and declarations (Word's <![if !vml]>), and the namespace prefixes
    # (Word's <o:p>, v:shapes="...") that would be undeclared there. CDATA is valid XML and holds text.
    # xlink: (SVG) and epub: are declared on each chapter, as HTML and EPUB sources declare them on a root we drop.
    for node in soup.find_all(string=lambda s: isinstance(s, PreformattedString) and not isinstance(s, CData)):
        node.extract()
    for tag in soup.find_all(True):
        declared = {"xml", "xlink", "epub"}
        declared.update(a[6:] for t in (tag, *tag.parents) for a, v in t.attrs.items() if a.startswith("xmlns:") and v)
        if not _xml_qname(tag.name, declared):
            tag.unwrap()
            continue
        for attr in list(tag.attrs):
            if not _xml_qname(attr, declared | {"xmlns"}) or (attr.startswith("xmlns:") and not tag[attr]):
                del tag[attr]
    images: list[tuple[str, bytes, str]] = []
    for img in soup.find_all("img"):
        m = re.match(r"data:(image/[\w+.-]+);base64,(.*)", img.get("src", ""), re.S)
        if not m:
            img.decompose()
            continue
        mime = m.group(1)
        ext = {"image/png": "png", "image/gif": "gif", "image/jpeg": "jpg", "image/svg+xml": "svg",
               "image/webp": "webp"}.get(mime, "png")
        name = f"images/img{len(images) + 1}.{ext}"
        images.append((name, base64.b64decode(m.group(2)), mime))
        img["src"] = name
        if not img.get("alt"):
            img["alt"] = ""
    # Split into chapters at h1 (or h2 when there is no h1).
    level = "h1" if soup.find("h1") else "h2" if soup.find("h2") else None
    chapters: list[tuple[str, list]] = []
    current: list = []
    current_title = title
    for node in list(soup.children):
        if level and getattr(node, "name", None) == level:
            if current and any(str(n).strip() for n in current):
                chapters.append((current_title, current))
            current = [node]
            current_title = node.get_text(" ", strip=True) or title
        else:
            current.append(node)
    if current and any(str(n).strip() for n in current):
        chapters.append((current_title, current))
    if not chapters:
        chapters = [(title, [])]
    book_id = f"urn:uuid:{uuid.uuid4()}"
    modified = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    esc = htmllib.escape
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>\n<container version="1.0" '
                    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                    '</rootfiles></container>', compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", CSS.replace("max-width: 46em; margin: 2.5em auto;", "margin: 0;"),
                    compress_type=zipfile.ZIP_DEFLATED)
        manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                    '<item id="css" href="style.css" media-type="text/css"/>']
        spine = []
        nav_items = []
        for i, (chapter_title, nodes) in enumerate(chapters, 1):
            body = "".join(n.decode(formatter="minimal") if hasattr(n, "decode") else esc(str(n)) for n in nodes)
            doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
                   '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
                   f'xmlns:xlink="http://www.w3.org/1999/xlink" xml:lang="{language}"><head><meta charset="utf-8"/>'
                   f'<title>{esc(chapter_title)}</title><link rel="stylesheet" href="style.css"/></head>'
                   f'<body>{body}</body></html>')
            zf.writestr(f"OEBPS/chapter{i}.xhtml", doc, compress_type=zipfile.ZIP_DEFLATED)
            manifest.append(f'<item id="c{i}" href="chapter{i}.xhtml" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            nav_items.append(f'<li><a href="chapter{i}.xhtml">{esc(chapter_title)}</a></li>')
        for j, (name, data, mime) in enumerate(images, 1):
            zf.writestr(f"OEBPS/{name}", data, compress_type=zipfile.ZIP_DEFLATED)
            manifest.append(f'<item id="i{j}" href="{name}" media-type="{mime}"/>')
        nav = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
               '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
               f'<head><meta charset="utf-8"/><title>{esc(title)}</title></head><body>'
               f'<nav epub:type="toc" id="toc"><h1>{esc(title)}</h1><ol>{"".join(nav_items)}</ol></nav>'
               '</body></html>')
        zf.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        opf = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               f'<dc:identifier id="bookid">{book_id}</dc:identifier><dc:title>{esc(title)}</dc:title>'
               f'<dc:language>{language}</dc:language>'
               + (f'<dc:creator>{esc(author)}</dc:creator>' if author else "") +
               f'<meta property="dcterms:modified">{modified}</meta></metadata>'
               f'<manifest>{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>')
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    own = filetypes.normalized_format(src)
    if office.available() and (target in OFFICE_TARGETS or (own in OFFICE_SOURCES and target in ("pdf", "docx"))):
        source = src
        if own not in OFFICE_SOURCES:
            # LibreOffice reads Markdown as plain text, cannot open EPUB and has no RTF export for HTML.
            body, title = read_as_html(ctx, src)
            source = ctx.temp_dir() / f"{filetypes.stem(src)}.docx"
            html_to_docx(body, source, title)
        produced = office.convert(ctx, source, target)
        out = ctx.out(src, target)
        out.write_bytes(produced.read_bytes())
        return Result([out])
    if target in OFFICE_TARGETS:
        raise EngineError(_("This conversion needs LibreOffice to be installed."))
    ctx.progress(0.1)
    if own == "md" and target == "txt":
        body, title = markdown_to_html(read_text_file(src)), filetypes.stem(src)
    else:
        body, title = read_as_html(ctx, src)
    ctx.check()
    ctx.progress(0.5)
    out = ctx.out(src, target)
    if target == "html":
        out.write_text(wrap_html(body, title), encoding="utf-8")
    elif target == "md":
        out.write_text(html_to_markdown(body), encoding="utf-8")
    elif target == "txt":
        out.write_text(html_to_text(body), encoding="utf-8")
    elif target == "docx":
        html_to_docx(body, out, title)
    elif target == "pdf":
        html_to_pdf(ctx, body, out, title)
    elif target == "epub":
        write_epub(body, out, title)
    else:
        raise EngineError(_("Unsupported conversion."))
    return Result([out])


def word_count(ctx: Context, src: Path, params: dict | None = None) -> Result:
    body, _title = read_as_html(ctx, src)
    text = html_to_text(body)
    words = len(re.findall(r"\w+", text))
    chars = len(text.strip())
    minutes = max(1, round(words / 230))
    msg = _("{words} words · {chars} characters · ~{minutes} min read").format(words=f"{words:,}".replace(",", " "),
                                                                               chars=f"{chars:,}".replace(",", " "),
                                                                               minutes=minutes)
    return Result(message=msg, copy_text=None)
