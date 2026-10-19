"""PDF conversion & tools (PyMuPDF)."""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

from rayonite import filetypes
from rayonite.config import settings
from rayonite.engine.base import Context, EngineError, Result
from rayonite.i18n import _, suffix

TARGETS = ["docx", "jpg", "png", "txt", "md", "pptx", "html", "epub", "xlsx", "webp", "tiff"]


def _pymupdf():
    import pymupdf

    return pymupdf


def open_pdf(path: Path, password: str | None = None):
    pymupdf = _pymupdf()
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:
        raise EngineError(_("Could not open this PDF.") + f"\n{exc}")
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise EngineError(_("This PDF is password-protected."))
    return doc


def is_encrypted(path: Path) -> bool:
    try:
        doc = _pymupdf().open(str(path))
        locked = bool(doc.needs_pass)
        doc.close()
        return locked
    except Exception:
        return False


def page_count(path: Path) -> int:
    doc = open_pdf(path)
    n = doc.page_count
    doc.close()
    return n


def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    if target in ("jpg", "png", "webp", "tiff"):
        return to_images(ctx, src, target)
    handlers = {
        "txt": to_text, "md": to_markdown_file, "html": to_html, "docx": to_docx, "pptx": to_pptx,
        "epub": to_epub, "xlsx": to_xlsx,
    }
    if target not in handlers:
        raise EngineError(_("Unsupported conversion."))
    return Result([handlers[target](ctx, src)])


def to_images(ctx: Context, src: Path, fmt: str, dpi: int | None = None) -> Result:
    dpi = int(dpi or settings().get("pdf_dpi") or 300)
    doc = open_pdf(src)
    n = doc.page_count
    if n == 0:
        raise EngineError(_("This PDF has no pages."))
    quality = int(settings().get("jpg_quality") or 90)
    if fmt == "tiff":
        from PIL import Image, TiffImagePlugin

        out = ctx.out(src, "tiff")
        try:
            # One page in memory at a time: a 300 DPI page is about 25 MB.
            with open(out, "w+b") as fp:
                tiff = TiffImagePlugin.AppendingTiffWriter(fp)
                try:
                    for i, page in enumerate(doc):
                        ctx.check()
                        ctx.progress(i / n * 0.95)
                        pix = page.get_pixmap(dpi=dpi, alpha=False)
                        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                        im.save(tiff, "TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
                        tiff.newFrame()  # completes the page
                finally:
                    # The writer is a BytesIO whose destructor would finalise again once fp is closed.
                    io.BytesIO.close(tiff)
        finally:
            doc.close()
        return Result([out])
    folder = None if n == 1 else ctx.out_dir(src, fmt.upper())
    outputs = []
    width = len(str(n))
    for i, page in enumerate(doc):
        ctx.check()
        ctx.progress(i / n)
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        if folder is None:
            out = ctx.out(src, fmt)
        else:
            out = folder / f"{filetypes.stem(src)} {str(i + 1).zfill(max(2, width))}.{fmt}"
        if fmt == "png":
            pix.save(str(out))
        elif fmt == "jpg":
            pix.save(str(out), jpg_quality=quality)
        else:
            pix.pil_save(str(out), format="WEBP", quality=int(settings().get("webp_quality") or 88))
        outputs.append(out)
    doc.close()
    return Result([folder] if folder else outputs)


def extract_text(doc) -> str:
    return "\n\n".join(page.get_text("text").rstrip() for page in doc)


def to_text(ctx: Context, src: Path) -> Path:
    doc = open_pdf(src)
    ctx.progress(0.3)
    text = extract_text(doc)
    doc.close()
    out = ctx.out(src, "txt")
    out.write_text(text, encoding="utf-8")
    return out


_BULLET = re.compile(r"^\s*([•◦▪▫●○■□–—\-\*·])\s+")
_NUMBERED = re.compile(r"^\s*(\d{1,3}[.)])\s+")


def _md_escape(text: str) -> str:
    # A raw "<" would turn PDF text into HTML tags in the HTML/EPUB/DOCX exports, and "&lt;" into "<".
    text = re.sub(r"&(?=#?\w+;)", "&amp;", text).replace("<", "&lt;")
    return re.sub(r"([\\`*_\[\]#{}])", r"\\\1", text)  # braces: Markdown attribute lists


def to_markdown(doc, ctx: Context | None = None) -> str:
    pymupdf = _pymupdf()
    sizes: Counter = Counter()
    pages = []
    for page in doc:
        data = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
        pages.append(data.get("blocks", []))
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    sizes[round(span["size"])] += len(span["text"].strip())
    body = sizes.most_common(1)[0][0] if sizes else 11
    heading_sizes = sorted({sz for sz, count in sizes.items() if sz >= body * 1.18 and count}, reverse=True)[:4]
    levels = {sz: i + 1 for i, sz in enumerate(heading_sizes)}
    out: list[str] = []
    for page_index, blocks in enumerate(pages):
        if ctx:
            ctx.check()
        for block in blocks:
            lines: list[str] = []
            plain_lines: list[str] = []
            max_size = 0.0
            for line in block.get("lines", []):
                parts = []
                plain = []
                for span in line.get("spans", []):
                    text = span["text"]
                    if not text.strip():
                        parts.append(text)
                        plain.append(text)
                        continue
                    max_size = max(max_size, span["size"])
                    flags = span.get("flags", 0)
                    esc = _md_escape(text)
                    stripped = esc.strip()
                    lead = esc[: len(esc) - len(esc.lstrip())]
                    trail = esc[len(esc.rstrip()):]
                    if flags & 16 and stripped:
                        esc = f"{lead}**{stripped}**{trail}"
                    elif flags & 2 and stripped:
                        esc = f"{lead}*{stripped}*{trail}"
                    parts.append(esc)
                    plain.append(text)
                lines.append("".join(parts).strip())
                plain_lines.append("".join(plain).strip())
            text = _join_lines(lines)
            plain_text = _join_lines(plain_lines)
            if not plain_text:
                continue
            text = text.replace("****", "").replace("** **", " ")
            level = levels.get(round(max_size))
            if level and len(plain_text) < 160:
                out.append("#" * level + " " + _md_escape(plain_text))
            elif _BULLET.match(plain_text):
                out.append("- " + _BULLET.sub("", text, count=1))
            elif _NUMBERED.match(plain_text):
                out.append(text)
            else:
                out.append(text)
        if page_index < len(pages) - 1:
            out.append("")
    return "\n\n".join(x for x in out if x is not None).strip() + "\n"


def _join_lines(lines: list[str]) -> str:
    result = ""
    for line in lines:
        if not line:
            continue
        if not result:
            result = line
        elif result.endswith("-") and line[:1].islower():
            result = result[:-1] + line
        else:
            result += " " + line
    return result


def to_markdown_file(ctx: Context, src: Path) -> Path:
    doc = open_pdf(src)
    md = to_markdown(doc, ctx)
    doc.close()
    out = ctx.out(src, "md")
    out.write_text(md, encoding="utf-8")
    return out


def to_html(ctx: Context, src: Path) -> Path:
    from rayonite.engine import documents

    doc = open_pdf(src)
    md = to_markdown(doc, ctx)
    title = doc.metadata.get("title") or filetypes.stem(src)
    doc.close()
    out = ctx.out(src, "html")
    out.write_text(documents.wrap_html(documents.markdown_to_html(md), title), encoding="utf-8")
    return out


def to_epub(ctx: Context, src: Path) -> Path:
    from rayonite.engine import documents

    doc = open_pdf(src)
    md = to_markdown(doc, ctx)
    meta = doc.metadata
    doc.close()
    out = ctx.out(src, "epub")
    documents.write_epub(documents.markdown_to_html(md), out, title=meta.get("title") or filetypes.stem(src),
                         author=meta.get("author") or "")
    return out


def to_docx(ctx: Context, src: Path) -> Path:
    out = ctx.out(src, "docx")
    ctx.progress(0.05)
    try:
        import logging

        from rayonite.engine import cv2_shim

        cv2_shim.install()
        from pdf2docx import Converter

        logging.getLogger().setLevel(logging.ERROR)
        if is_encrypted(src):
            raise EngineError(_("This PDF is password-protected."))
        converter = Converter(str(src))
        try:
            converter.convert(str(out), multi_processing=False)
        finally:
            converter.close()
        ctx.check()
        return out
    except ImportError:
        pass
    from rayonite.engine import documents

    doc = open_pdf(src)
    md = to_markdown(doc, ctx)
    doc.close()
    documents.html_to_docx(documents.markdown_to_html(md), out)
    return out


def to_pptx(ctx: Context, src: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Emu

    doc = open_pdf(src)
    n = doc.page_count
    first = doc[0].rect
    prs = Presentation()
    prs.slide_width = Emu(int(first.width * 12700))
    prs.slide_height = Emu(int(first.height * 12700))
    blank = prs.slide_layouts[6]
    tmp = ctx.temp_dir()
    for i, page in enumerate(doc):
        ctx.check()
        ctx.progress(i / n)
        pix = page.get_pixmap(dpi=200, alpha=False)
        img = tmp / f"slide{i}.png"
        pix.save(str(img))
        slide = prs.slides.add_slide(blank)
        # Slides share page 1's size: fit other sizes and orientations without stretching them.
        scale = min(prs.slide_width / (page.rect.width * 12700), prs.slide_height / (page.rect.height * 12700))
        w, h = int(page.rect.width * 12700 * scale), int(page.rect.height * 12700 * scale)
        slide.shapes.add_picture(str(img), (prs.slide_width - w) // 2, (prs.slide_height - h) // 2, w, h)
        notes = page.get_text("text").strip()
        if notes:
            slide.notes_slide.notes_text_frame.text = notes[:5000]
    doc.close()
    out = ctx.out(src, "pptx")
    prs.save(str(out))
    return out


def to_xlsx(ctx: Context, src: Path) -> Path:
    from rayonite.engine import sheets

    doc = open_pdf(src)
    tables: list[tuple[str, list[list]]] = []
    n = doc.page_count
    for i, page in enumerate(doc):
        ctx.check()
        ctx.progress(i / n * 0.8)
        try:
            found = page.find_tables()
            for j, table in enumerate(found.tables):
                rows = table.extract()
                if rows:
                    tables.append((f"{_('Page')} {i + 1}" + (f" ({j + 1})" if j else ""), rows))
        except Exception:
            continue
    if not tables:
        rows = [[line] for line in extract_text(doc).splitlines() if line.strip()]
        tables = [(_("Text"), rows)]
    doc.close()
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    tables = [(name, [[ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in row] for row in rows])
              for name, rows in tables]
    out = ctx.out(src, "xlsx")
    sheets.write_xlsx(tables, out)
    return out


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

COMPRESS_LEVELS = {
    "high": {"dpi": 200, "quality": 80},
    "balanced": {"dpi": 150, "quality": 65},
    "small": {"dpi": 96, "quality": 45},
}


def _save(doc, out: Path, **kwargs) -> None:
    doc.save(str(out), garbage=4, deflate=True, clean=True, use_objstms=1, **kwargs)


def compress(ctx: Context, src: Path, params: dict) -> Result:
    level = COMPRESS_LEVELS.get(params.get("preset", "balanced"), COMPRESS_LEVELS["balanced"])
    doc = open_pdf(src, params.get("password"))
    ctx.progress(0.1)
    try:
        doc.rewrite_images(dpi_threshold=level["dpi"] + 20, dpi_target=level["dpi"], quality=level["quality"],
                           lossy=True, lossless=True, bitonal=False, color=True, gray=True)
    except Exception:
        pass
    ctx.check()
    ctx.progress(0.6)
    try:
        doc.subset_fonts()
    except Exception:
        pass
    out = ctx.out(src, "pdf", _("Compressed"))
    _save(doc, out)
    doc.close()
    before, after = src.stat().st_size, out.stat().st_size
    if after >= before:
        out.unlink(missing_ok=True)
        return Result(message=_("{name} is already well optimized.").format(name=src.name))
    return Result([out], message=f"{filetypes.human_size(before)} → {filetypes.human_size(after)} "
                                 f"(−{1 - after / before:.0%})")


def merge(ctx: Context, files: list[Path], params: dict | None = None) -> Result:
    from rayonite.engine.images import _natural_key, images_to_pdf

    pymupdf = _pymupdf()
    order = (params or {}).get("order")
    files = [Path(f) for f in order] if order else sorted(files, key=lambda p: _natural_key(p.name))
    result = pymupdf.open()
    tmp = None
    for i, path in enumerate(files):
        ctx.check()
        ctx.progress(i / len(files))
        if filetypes.category(path) == filetypes.IMAGE:
            tmp = tmp or ctx.temp_dir()
            converted = images_to_pdf(ctx, [path], tmp / f"img{i}.pdf")
            with pymupdf.open(str(converted)) as part:
                result.insert_pdf(part)
            continue
        part = open_pdf(path)
        result.insert_pdf(part)
        part.close()
    out = ctx.out(files[0], "pdf", _("Merged"))
    _save(result, out)
    result.close()
    return Result([out])


def parse_ranges(spec: str, count: int) -> list[list[int]]:
    """'1-3, 5, 8-' -> [[0,1,2],[4],[7..count-1]] (0-based)."""
    groups = []
    for part in re.split(r"[;,]", spec):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)", part)
        if m:
            start = int(m.group(1) or 1)
            end = int(m.group(2) or count)
        elif part.isdigit():
            start = end = int(part)
        else:
            raise EngineError(_("Invalid page range: {spec}").format(spec=part))
        start, end = max(1, start), min(count, end)
        if start > end:
            raise EngineError(_("Invalid page range: {spec}").format(spec=part))
        groups.append(list(range(start - 1, end)))
    if not groups:
        raise EngineError(_("Enter at least one page range."))
    return groups


def split(ctx: Context, src: Path, params: dict) -> Result:
    pymupdf = _pymupdf()
    doc = open_pdf(src, params.get("password"))
    n = doc.page_count
    mode = params.get("mode", "each")
    if mode == "each":
        groups = [[i] for i in range(n)]
    elif mode == "every":
        step = max(1, int(params.get("every", 2)))
        groups = [list(range(i, min(n, i + step))) for i in range(0, n, step)]
    else:
        groups = parse_ranges(str(params.get("ranges", "")), n)
    folder = ctx.out_dir(src, suffix("Split"))
    base = filetypes.stem(src)
    outputs = []
    for i, group in enumerate(groups):
        ctx.check()
        ctx.progress(i / len(groups))
        part = pymupdf.open()
        for page_index in group:
            part.insert_pdf(doc, from_page=page_index, to_page=page_index)
        label = f"{group[0] + 1}" if len(group) == 1 else f"{group[0] + 1}-{group[-1] + 1}"
        out = folder / f"{base} p{label}.pdf"
        _save(part, out)
        part.close()
        outputs.append(out)
    doc.close()
    return Result([folder], message=_("{n} files created.").format(n=len(outputs)))


def organize(ctx: Context, src: Path, params: dict) -> Result:
    """params: pages = [{"index": int, "rotate": int}, ...] in the new order."""
    pages = params.get("pages") or []
    if not pages:
        raise EngineError(_("The document would have no pages."))
    pymupdf = _pymupdf()
    doc = open_pdf(src, params.get("password"))
    result = pymupdf.open()
    for i, item in enumerate(pages):
        ctx.check()
        ctx.progress(i / len(pages))
        index = int(item["index"])
        result.insert_pdf(doc, from_page=index, to_page=index)
        extra = int(item.get("rotate", 0)) % 360
        if extra:
            page = result[-1]
            page.set_rotation((page.rotation + extra) % 360)
    if params.get("extract"):
        label = suffix("Extract")
    else:
        label = _("Edited")
    out = ctx.out(src, "pdf", label)
    _save(result, out)
    result.close()
    doc.close()
    return Result([out])


def rotate(ctx: Context, src: Path, params: dict) -> Result:
    angle = int(params.get("rotate", 90)) % 360
    doc = open_pdf(src, params.get("password"))
    for page in doc:
        page.set_rotation((page.rotation + angle) % 360)
    out = ctx.out(src, "pdf", _("Rotated"))
    _save(doc, out)
    doc.close()
    return Result([out])


def redact(ctx: Context, src: Path, params: dict) -> Result:
    """True redaction: covered text, vector graphics and image pixels are removed."""
    pymupdf = _pymupdf()
    doc = open_pdf(src, params.get("password"))
    boxes: dict = params.get("boxes") or {}
    terms = [t for t in (params.get("terms") or []) if t.strip()]
    count = 0
    for i, page in enumerate(doc):
        ctx.check()
        ctx.progress(i / doc.page_count * 0.8)
        areas = []
        for rect in boxes.get(str(i), []) + boxes.get(i, []):
            # Rects arrive normalised to the visible (rotated) page.
            r = pymupdf.Rect(rect[0] * page.rect.width, rect[1] * page.rect.height,
                             (rect[0] + rect[2]) * page.rect.width, (rect[1] + rect[3]) * page.rect.height)
            areas.append(r * page.derotation_matrix)
        areas += _search(page, terms)
        for r in areas:
            page.add_redact_annot(r, fill=(0, 0, 0))
        count += len(areas)
        count += _redact_extras(page, areas, terms)
        before = (page.get_drawings(), page.get_bboxlog()) if areas else None
        # Remove every path a box touches (signatures, outlined text, chart bars), then put back the
        # backgrounds and table rules whose hidden part can be inferred from what stays visible.
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
        if before:
            _restore_line_art(page, areas, *before)
    if terms:
        count += _scrub_document(doc, terms)
    if count == 0:
        doc.close()
        return Result(message=_("Nothing to redact."))
    catalog = doc.pdf_catalog()
    if doc.xref_get_key(catalog, "AcroForm/XFA")[0] != "null":
        doc.xref_set_key(catalog, "AcroForm/XFA", "null")  # XFA keeps its own copy of every form value
    doc.set_metadata({})
    try:
        doc.del_xml_metadata()
    except Exception:
        pass
    out = ctx.out(src, "pdf", _("Redacted"))
    _save(doc, out)
    doc.close()
    return Result([out], message=_("{n} areas redacted.").format(n=count))


def _scrub(text: str, terms: list[str]) -> str:
    for term in terms:
        text = re.sub(re.escape(term.strip()), "█████", text, flags=re.IGNORECASE)
    return text


def _mentions(text, terms: list[str]) -> bool:
    text = str(text or "").casefold()
    return any(term.strip().casefold() in text for term in terms)


def _search(page, terms: list[str]) -> list:
    """search_for() ignores case for ASCII only: also look for the usual case variants (Öztürk, ÖZTÜRK)."""
    hits, seen = [], set()
    for term in terms:
        term = term.strip()
        for variant in dict.fromkeys([term, term.lower(), term.upper(), term.title(), term.capitalize()]):
            for r in page.search_for(variant):
                key = tuple(round(v, 1) for v in r)
                if key not in seen:
                    seen.add(key)
                    hits.append(r)
    return hits


def _restore_line_art(page, areas: list, drawings: list[dict], log: list) -> None:
    """Redraw straight lines and plain rectangles that apply_redactions() removed because a box touched
    them, when no edge or line end lies inside a box: what the box hides is then given by what is visible.
    Shapes nothing painted earlier overlaps (page, slide, cell backgrounds) go back underneath everything;
    the others (table rules) go on top, and the boxes are painted again over them."""
    pymupdf = _pymupdf()

    def sig(d: dict) -> tuple:
        return d["type"], tuple(round(v, 1) for v in d["rect"]), str(d.get("fill")), str(d.get("color"))

    remaining = Counter(sig(d) for d in page.get_drawings())
    removed = []
    for d in drawings:
        if remaining[sig(d)]:
            remaining[sig(d)] -= 1
        else:
            removed.append(d)
    under, over, moved = [], [], set()
    for d in removed:
        bounds = _bounds(d)
        hit = [a for a in areas if _overlap(bounds, a)]
        if not hit or not _inferable(d, hit):
            continue
        earlier = [j for j in range(min(d["seqno"], len(log))) if log[j][0].startswith(("fill-", "stroke-"))
                   and _overlap(pymupdf.Rect(log[j][1]), bounds)]
        if all(j in moved for j in earlier):
            under.append(d)
            moved.add(d["seqno"])
        elif d["type"] == "s" or min(d["rect"].width, d["rect"].height) <= 3:
            over.append(d)
    for d in reversed(under):
        _redraw(page, d, overlay=False)
    for d in over:
        _redraw(page, d, overlay=True)
    if over:
        for a in areas:
            page.draw_rect(a, color=None, fill=(0, 0, 0), width=0)


def _bounds(d: dict):
    r = _pymupdf().Rect(d["rect"])
    if "s" in d["type"]:
        w = (d.get("width") or 1) / 2
        r = r + (-w, -w, w, w)
    return r


def _overlap(a, b) -> bool:
    # Rect.intersects() is False for the empty rect of a horizontal or vertical line.
    return a.x0 <= b.x1 and b.x0 <= a.x1 and a.y0 <= b.y1 and b.y0 <= a.y1


def _inferable(d: dict, areas: list) -> bool:
    """A single straight line with both ends outside every box, or a plain rectangle with no whole edge
    inside a box (a corner alone is still given by its two visible edges)."""
    items = d["items"]
    if len(items) == 1 and items[0][0] == "l" and d["type"] == "s":
        return not any(a.contains(pt) for a in areas for pt in items[0][1:])
    if not _plain_rect(d):
        return False
    r = d["rect"]
    corners = [r.tl, r.tr, r.br, r.bl]
    for a in areas:
        inside = [a.contains(pt) for pt in corners]
        if any(inside[i] and inside[(i + 1) % 4] for i in range(4)):
            return False
    return True


def _plain_rect(d: dict) -> bool:
    items = d["items"]
    if len(items) == 1:
        return items[0][0] == "re" or (items[0][0] == "qu" and items[0][1].is_rectangular)
    r = d["rect"]
    corners = {(round(x, 2), round(y, 2)) for x in (r.x0, r.x1) for y in (r.y0, r.y1)}
    points = {(round(pt.x, 2), round(pt.y, 2)) for item in items for pt in item[1:]}
    return len(items) == 4 and all(item[0] == "l" for item in items) and points <= corners


def _redraw(page, d: dict, overlay: bool) -> None:
    stroke = "s" in d["type"]
    common = {"color": d.get("color") if stroke else None, "width": (d.get("width") or 0) if stroke else 0,
              "dashes": d.get("dashes") if stroke else None, "stroke_opacity": d.get("stroke_opacity") or 1,
              "overlay": overlay}
    item = d["items"][0]
    if item[0] == "l" and len(d["items"]) == 1:
        page.draw_line(item[1], item[2], **common)
    else:
        page.draw_rect(d["rect"], fill=d.get("fill") if "f" in d["type"] else None,
                       fill_opacity=d.get("fill_opacity") or 1, **common)


def _redact_extras(page, areas: list, terms: list[str]) -> int:
    """Delete the form fields, annotations and links that overlap a redacted area or contain a term:
    their values, note texts and URLs are not part of the page content that apply_redactions() cleans."""
    pymupdf = _pymupdf()
    doc = page.parent

    def touched(rect) -> bool:
        return any(rect.intersects(a) for a in areas)

    widgets = [w.xref for w in page.widgets()
               if touched(w.rect) or _mentions(w.field_value, terms) or _mentions(w.field_label, terms)]
    annots = []
    for annot in page.annots():
        if annot.type[0] in (pymupdf.PDF_ANNOT_REDACT, pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_WIDGET):
            continue
        info = annot.info
        if touched(annot.rect) or any(_mentions(info.get(k), terms) for k in ("content", "title", "subject")):
            annots.append(annot.xref)
    # Links under a box go with apply_redactions(); get_links() rects are not in the same (unrotated) space.
    links = [link for link in page.get_links() if _mentions(link.get("uri"), terms)]
    for xref in widgets:
        # The field object can outlive its widget (parent of several widgets, calculation order list).
        seen, x = set(), xref
        while x and x not in seen:
            seen.add(x)
            for key in ("V", "DV") if x != xref else ("V", "DV", "AP"):
                doc.xref_set_key(x, key, "null")
            kind, value = doc.xref_get_key(x, "Parent")
            x = int(value.split()[0]) if kind == "xref" else 0
        page.delete_widget(page.load_widget(xref))
    for xref in annots:
        page.delete_annot(page.load_annot(xref))
    for link in links:
        page.delete_link(link)
    return len(widgets) + len(annots) + len(links)


def _scrub_document(doc, terms: list[str]) -> int:
    """Remove the terms from bookmark titles and links and from alternate texts (tagged PDFs)."""
    pymupdf = _pymupdf()
    changed = 0
    for _level, title, _page, dest in doc.get_toc(simple=False):
        xref = dest.get("xref", 0)
        if not xref:
            continue
        if _mentions(title, terms):
            doc.xref_set_key(xref, "Title", pymupdf.get_pdf_str(_scrub(title, terms)))
            changed += 1
        if _mentions(dest.get("uri"), terms):
            doc.xref_set_key(xref, "A", "null")
            changed += 1
    for xref in range(1, doc.xref_length()):
        for key in ("Alt", "ActualText", "E"):
            try:
                kind, value = doc.xref_get_key(xref, key)
            except Exception:
                break
            if kind == "string" and _mentions(value, terms):
                doc.xref_set_key(xref, key, pymupdf.get_pdf_str(_scrub(value, terms)))
                changed += 1
    return changed


def read_metadata(src: Path) -> list[tuple[str, str, str]]:
    doc = open_pdf(src)
    rows = [
        (_("File"), _("Size"), filetypes.human_size(src.stat().st_size)),
        (_("File"), _("Pages"), str(doc.page_count)),
    ]
    if doc.page_count:
        r = doc[0].rect
        rows.append((_("File"), _("Page size"), f"{r.width * 25.4 / 72:.0f} × {r.height * 25.4 / 72:.0f} mm"))
    rows.append((_("File"), "PDF", doc.metadata.get("format", "")))
    rows.append((_("File"), _("Encrypted"), _("Yes") if doc.is_encrypted else _("No")))
    for key, value in (doc.metadata or {}).items():
        if key in ("format", "encryption") or not value:
            continue
        rows.append((_("Document"), key, str(value)))
    try:
        xml = doc.get_xml_metadata()
        if xml:
            rows.append(("XMP", _("XMP data"), f"{len(xml)} bytes"))
    except Exception:
        pass
    doc.close()
    return rows


def strip_metadata(ctx: Context, src: Path, params: dict | None = None) -> Result:
    doc = open_pdf(src)
    doc.set_metadata({})
    try:
        doc.del_xml_metadata()
    except Exception:
        pass
    out = ctx.out(src, "pdf", _("Clean"))
    _save(doc, out)
    doc.close()
    return Result([out], message=_("Metadata removed."))


def write_metadata(ctx: Context, src: Path, fields: dict) -> Result:
    doc = open_pdf(src)
    meta = dict(doc.metadata or {})
    for key in ("title", "author", "subject", "keywords"):
        if key in fields:
            meta[key] = fields[key]
    doc.set_metadata({k: v for k, v in meta.items() if k in ("title", "author", "subject", "keywords",
                                                                 "creator", "producer", "creationDate", "modDate")})
    out = ctx.out(src, "pdf", _("Edited"))
    _save(doc, out)
    doc.close()
    return Result([out])


def protect(ctx: Context, src: Path, params: dict) -> Result:
    pymupdf = _pymupdf()
    password = params.get("password") or ""
    if len(password) < 1:
        raise EngineError(_("Enter a password."))
    doc = open_pdf(src)
    out = ctx.out(src, "pdf", _("Protected"))
    perms = int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_ACCESSIBILITY)
    doc.save(str(out), garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256,
             user_pw=password, owner_pw=params.get("owner_password") or password, permissions=perms)
    doc.close()
    return Result([out])


def unlock(ctx: Context, src: Path, params: dict) -> Result:
    pymupdf = _pymupdf()
    doc = open_pdf(src, params.get("password"))
    out = ctx.out(src, "pdf", _("Unlocked"))
    doc.save(str(out), garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
    doc.close()
    return Result([out])


def render_page(path: Path, index: int, width: int, password: str | None = None):
    """Render one page to a QImage of the given width (for thumbnails & previews)."""
    from PySide6.QtGui import QImage

    pymupdf = _pymupdf()
    doc = open_pdf(path, password)
    page = doc[index]
    zoom = width / max(1.0, page.rect.width)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
    doc.close()
    return img
