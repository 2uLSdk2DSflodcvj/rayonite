"""True PDF redaction: what the boxes cover is removed from the file, not just hidden.

MuPDF removes the text, image pixels and vector paths under the boxes. Paths are removed whole as soon as
a box touches them (a signature, outlined text or a chart bar is otherwise recoverable from its path data),
so the visible parts of the shapes a box only clips are put back afterwards: plain rectangles and straight
lines as vectors, anything else as a picture of what was visible around the boxes.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

from rayonite.engine.base import Context, Result
from rayonite.i18n import _

PATCH_DPI = 150
PATCH_TILE_PIXELS = 8_000_000  # renders are made in strips of at most this many pixels
PATCH_MAX_PIXELS = 80_000_000  # beyond this (posters, plot rolls) the resolution is lowered


def _pymupdf():
    import pymupdf

    return pymupdf


def redact(ctx: Context, src: Path, params: dict) -> Result:
    from rayonite.engine.pdf import _save, open_pdf

    pymupdf = _pymupdf()
    doc = open_pdf(src, params.get("password"))
    boxes: dict = params.get("boxes") or {}
    terms = [t.strip() for t in (params.get("terms") or []) if t.strip()]
    count = 0
    deleted_fields: set[int] = set()
    boxed_pages: dict[int, set[str]] = {}  # page xref -> words the boxes cover
    for i, page in enumerate(doc):
        ctx.check()
        ctx.progress(i / doc.page_count * 0.8)
        areas = []
        for rect in boxes.get(str(i), []) + boxes.get(i, []):
            # Rects arrive normalised to the visible (rotated) page.
            r = pymupdf.Rect(rect[0] * page.rect.width, rect[1] * page.rect.height,
                             (rect[0] + rect[2]) * page.rect.width, (rect[1] + rect[3]) * page.rect.height)
            areas.append(r * page.derotation_matrix)
        if areas:
            words = page.get_text("words")
            boxed_pages[page.xref] = {token for w in words if any(pymupdf.Rect(w[:4]).intersects(a) for a in areas)
                                      for token in re.findall(r"\w+", _fold(w[4]))}
        areas += search(page, terms)
        areas = [a for a in areas if not a.is_empty]
        count += len(areas) + _remove_extras(page, areas, terms, deleted_fields)
        if not areas:
            continue
        # Work unrotated: areas, drawings and text are in unrotated coordinates, and PyMuPDF places new
        # content inconsistently on rotated pages with a crop box.
        rotation = page.rotation
        page.set_rotation(0)
        original = _page_copy(doc, i)
        try:
            drawings = page.get_drawings(extended=True)
            log = page.get_bboxlog()
            jpegs = {img[0] for img in page.get_images(full=True) if img[8] == "DCTDecode"}
            placed_before = page.get_image_info(xrefs=True)
            for r in areas:
                page.add_redact_annot(r, fill=(0, 0, 0))
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
            page = doc.reload_page(page)  # the Page caches its image list, now out of date
            removed = _removed_paint(log, page.get_bboxlog())
            done, missing = _redraw_line_art(page, areas, drawings, log)
            region = pymupdf.Rect()
            for j in removed - done:
                region |= pymupdf.Rect(log[j][1])
            for r in missing:  # paths MuPDF only partly removed (a barcode, a grid drawn as one path)
                region |= r
            # MuPDF blanks whole image pixels: around a box over a low-resolution image, a band of them.
            for info in page.get_image_info():
                placed = pymupdf.Rect(info["bbox"])
                if not info["width"] or not info["height"]:
                    continue
                ring = max(placed.width / info["width"], placed.height / info["height"]) + 2
                for a in areas:
                    if placed.intersects(a):
                        region |= (a + (-ring, -ring, ring, ring)) & placed
            if not region.is_empty:
                _patch_visible(page, areas, original, (region + (-2, -2, 2, 2)) & page.rect)
            _recompress_scans(page, jpegs, placed_before)
        finally:
            original.close()
            page.set_rotation(rotation)
    count += _scrub_document(doc, terms, boxed_pages, deleted_fields)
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


# ---------------------------------------------------------------------------
# Terms
# ---------------------------------------------------------------------------

def _variants(term: str) -> list[str]:
    """search_for() ignores case for ASCII only: try the usual spellings (Öztürk, ÖZTÜRK, and Turkish
    dotted/dotless i, which str.upper()/lower() do not map)."""
    tr_upper = term.replace("i", "İ").replace("ı", "I").upper()
    tr_lower = term.replace("I", "ı").replace("İ", "i").lower()
    forms = [term, term.lower(), term.upper(), term.title(), term.capitalize(), tr_upper, tr_lower,
             tr_upper[:1] + tr_lower[1:]]
    return list(dict.fromkeys(f for f in forms if f))


def search(page, terms: list[str]) -> list:
    hits, seen = [], set()
    for term in terms:
        for variant in _variants(term):
            for r in page.search_for(variant):
                key = tuple(round(v, 1) for v in r)
                if key not in seen:
                    seen.add(key)
                    hits.append(r)
    return hits


def _fold(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").casefold().replace("ı", "i")


def mentions(text, terms: list[str]) -> bool:
    text = _fold(str(text or ""))
    return any(_fold(term) in text for term in terms)


def scrub(text: str, terms: list[str]) -> str:
    folded = _fold(text)
    if len(folded) != len(text):  # casefold changed the length (ß…): fall back to a plain search
        for term in terms:
            text = re.sub(re.escape(term), "█████", text, flags=re.IGNORECASE)
        return text
    for term in terms:
        key = _fold(term)
        start = folded.find(key)
        while start >= 0 and key:
            text = text[:start] + "█████" + text[start + len(key):]
            folded = folded[:start] + "█████" + folded[start + len(key):]
            start = folded.find(key, start + 5)
    return text


# ---------------------------------------------------------------------------
# Form fields, annotations, links, bookmarks, alternate texts
# ---------------------------------------------------------------------------

def _remove_extras(page, areas: list, terms: list[str], deleted_fields: set[int]) -> int:
    """Delete the form fields, annotations and links that overlap a redacted area or contain a term:
    their values, note texts and URLs are not part of the page content that apply_redactions() cleans."""
    pymupdf = _pymupdf()
    doc = page.parent

    def touched(rect) -> bool:
        return any(rect.intersects(a) for a in areas)

    widgets = [w.xref for w in page.widgets()
               if touched(w.rect) or mentions(w.field_value, terms) or mentions(w.field_label, terms)
               or mentions(w.field_name, terms)]
    annots = []
    for annot in page.annots():
        if annot.type[0] in (pymupdf.PDF_ANNOT_REDACT, pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_WIDGET):
            continue
        info = annot.info
        if touched(annot.rect) or any(mentions(info.get(k), terms) for k in ("content", "title", "subject")):
            annots.append(annot.xref)
    # Links under a box go with apply_redactions(); get_links() rects are not in the same (unrotated) space.
    links = [link for link in page.get_links() if mentions(link.get("uri"), terms)]
    for xref in widgets:
        # The field object can outlive its widget (parent of several widgets, calculation order list).
        seen, x = set(), xref
        while x and x not in seen:
            seen.add(x)
            for key in ("V", "DV", "AP", "TU", "AA") if x == xref else ("V", "DV"):
                doc.xref_set_key(x, key, "null")
            for key in ("T", "TU"):
                kind, value = doc.xref_get_key(x, key)
                if kind == "string" and mentions(value, terms):
                    doc.xref_set_key(x, key, pymupdf.get_pdf_str(scrub(value, terms)))
            kind, value = doc.xref_get_key(x, "Parent")
            x = int(value.split()[0]) if kind == "xref" else 0
        deleted_fields.add(xref)
        page.delete_widget(page.load_widget(xref))
    for xref in annots:
        page.delete_annot(page.load_annot(xref))
    for link in links:
        page.delete_link(link)
    return len(widgets) + len(annots) + len(links)


_TEXT_KEYS = re.compile(rb"/(ActualText|Alt|E)(?=[\s(<])\s*")


def _pdf_string_end(data: bytes, start: int) -> int:
    """End (exclusive) of the PDF string token starting at data[start], or -1."""
    if data[start:start + 2] == b"<<":
        return -1  # a dictionary (/E in an /AA action), not a string
    if data[start:start + 1] == b"<":
        end = data.find(b">", start)
        return end + 1 if end >= 0 else -1
    if data[start:start + 1] != b"(":
        return -1
    depth, i = 0, start
    while i < len(data):
        c = data[i:i + 1]
        if c == b"\\":
            i += 2
            continue
        if c == b"(":
            depth += 1
        elif c == b")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _decode_pdf_string(token: bytes) -> str:
    if token.startswith(b"<"):
        digits = re.sub(rb"\s", b"", token[1:-1]).decode("ascii", "ignore")
        raw = bytes.fromhex(digits + "0" * (len(digits) % 2))
    else:
        body, raw, i = token[1:-1], bytearray(), 0
        escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}
        while i < len(body):
            c = body[i:i + 1]
            if c == b"\\" and i + 1 < len(body):
                nxt = body[i + 1:i + 2]
                octal = re.match(rb"[0-7]{1,3}", body[i + 1:i + 4])
                if octal:
                    raw.append(int(octal.group(), 8) & 0xFF)
                    i += 1 + len(octal.group())
                    continue
                if nxt in (b"\r", b"\n"):
                    i += 2
                    continue
                raw += escapes.get(nxt, nxt)
                i += 2
                continue
            raw += c
            i += 1
        raw = bytes(raw)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "replace")
    return raw.decode("latin-1")


def scrub_text_keys(data: bytes, terms: list[str], hidden_words: set[str] = frozenset()) -> bytes:
    """Delete the /ActualText, /Alt and /E entries (inline marked-content properties, nested dicts) whose
    string contains a term, and the /ActualText holding a word a box covered: text extraction then falls
    back to the glyphs, which redaction already cleaned."""
    out, pos = bytearray(), 0
    for m in _TEXT_KEYS.finditer(data):
        if m.start() < pos:
            continue
        start = m.end()
        end = _pdf_string_end(data, start)
        if end < 0:
            continue
        try:
            text = _decode_pdf_string(data[start:end])
        except ValueError:
            continue
        folded = _fold(text)
        tokens = set(re.findall(r"\w+", folded))
        # Substrings: the replacement text and the glyphs may split words differently (hyphens, ligatures).
        covered = m.group(1) == b"ActualText" and any(w in folded if len(w) > 1 else w in tokens
                                                       for w in hidden_words)
        if covered or mentions(text, terms):
            out += data[pos:m.start()]
            pos = end
    if not out:
        return data
    return bytes(out + data[pos:])


def _scrub_document(doc, terms: list[str], boxed_pages: dict[int, set[str]], deleted_fields: set[int]) -> int:
    pymupdf = _pymupdf()
    changed = 0
    if terms:
        for _level, title, _page, dest in doc.get_toc(simple=False):
            xref = dest.get("xref", 0)
            if not xref:
                continue
            if mentions(title, terms):
                doc.xref_set_key(xref, "Title", pymupdf.get_pdf_str(scrub(title, terms)))
                changed += 1
            if mentions(dest.get("uri"), terms):
                doc.xref_set_key(xref, "A", "null")
                changed += 1
    if deleted_fields:
        # Fields with calculation scripts stay referenced from /CO: drop them so the file loses them.
        catalog = doc.pdf_catalog()
        kind, value = doc.xref_get_key(catalog, "AcroForm/CO")
        if kind == "array":
            refs = re.findall(r"(\d+) 0 R", value)
            kept = [r for r in refs if int(r) not in deleted_fields]
            if len(kept) != len(refs):
                doc.xref_set_key(catalog, "AcroForm/CO", "[" + " ".join(f"{r} 0 R" for r in kept) + "]")
    if not terms and not boxed_pages:
        return changed
    # Alternate texts: in tagged structure elements and marked-content properties (objects), and inline
    # in the content streams. ActualText repeating a word a box covered goes too.
    page_streams: dict[int, set[str]] = {}
    for page in doc:
        if terms or page.xref in boxed_pages:
            hidden = boxed_pages.get(page.xref, set())
            for xref in page.get_contents() + [x[0] for x in page.get_xobjects()]:
                page_streams[xref] = page_streams.get(xref, set()) | hidden
    for xref in range(1, doc.xref_length()):
        try:
            is_stream = doc.xref_is_stream(xref)
            source = doc.xref_object(xref, compressed=True)
        except Exception:
            continue
        if xref in page_streams:
            if doc.xref_get_key(xref, "Subtype")[1] == "/Image":
                continue
            data = doc.xref_stream(xref) or b""
            new = scrub_text_keys(data, terms, page_streams[xref])
            if new != data:
                doc.update_stream(xref, new)
                changed += 1
        if is_stream or not re.search(r"/(ActualText|Alt|E)\b", source):
            continue
        kind, pg = doc.xref_get_key(xref, "Pg")
        hidden = boxed_pages.get(int(pg.split()[0]), set()) if kind == "xref" else set()
        new = scrub_text_keys(source.encode("latin-1", "replace"), terms, hidden)
        if new != source.encode("latin-1", "replace"):
            doc.update_object(xref, new.decode("latin-1"))
            changed += 1
    return changed


# ---------------------------------------------------------------------------
# Putting back the visible parts of removed shapes
# ---------------------------------------------------------------------------

def _page_copy(doc, index: int):
    pymupdf = _pymupdf()
    copy = pymupdf.open()
    copy.insert_pdf(doc, from_page=index, to_page=index, annots=False, links=False, widgets=False)
    return copy


def _point_key(value):
    if hasattr(value, "x"):
        return round(value.x, 1), round(value.y, 1)
    if hasattr(value, "ul"):
        return tuple(_point_key(p) for p in (value.ul, value.ur, value.ll, value.lr))
    if hasattr(value, "x0"):
        return tuple(round(v, 1) for v in value)
    return value


def _sig(d: dict) -> tuple:
    items = tuple((item[0], *(_point_key(v) for v in item[1:])) for item in d.get("items", []))
    return (d["type"], _point_key(d["rect"]), str(d.get("fill")), str(d.get("color")), d.get("width"),
            d.get("dashes"), d.get("fill_opacity"), d.get("stroke_opacity"), items)


def _strict(a, b) -> bool:
    """Do the interiors overlap? (A shared edge does not count.)"""
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def _minus(rect, holes: list) -> list:
    """rect minus the union of holes, as rectangles."""
    pymupdf = _pymupdf()
    pieces = [pymupdf.Rect(rect)]
    for h in holes:
        nxt = []
        for p in pieces:
            if not _strict(p, h):
                nxt.append(p)
                continue
            if p.y0 < h.y0:
                nxt.append(pymupdf.Rect(p.x0, p.y0, p.x1, h.y0))
            if h.y1 < p.y1:
                nxt.append(pymupdf.Rect(p.x0, h.y1, p.x1, p.y1))
            y0, y1 = max(p.y0, h.y0), min(p.y1, h.y1)
            if p.x0 < h.x0:
                nxt.append(pymupdf.Rect(p.x0, y0, h.x0, y1))
            if h.x1 < p.x1:
                nxt.append(pymupdf.Rect(h.x1, y0, p.x1, y1))
        pieces = nxt
    return [p for p in pieces if p.width > 0.01 and p.height > 0.01]


def _axis_line(p1, p2) -> bool:
    return abs(p1.x - p2.x) < 0.01 or abs(p1.y - p2.y) < 0.01


def _segment_parts(p1, p2, half: float, holes: list, offset: float = 0.0) -> list[tuple]:
    """Pieces (start, end, distance of start from p1 plus offset) of the straight horizontal/vertical
    stroke p1-p2, in its direction, that no hole overlaps (half its width either side, caps included)."""
    pymupdf = _pymupdf()
    horizontal = abs(p1.y - p2.y) < 0.01
    at = p1.y if horizontal else p1.x
    begin, finish = (p1.x, p2.x) if horizontal else (p1.y, p2.y)
    lo, hi = sorted((begin, finish))
    spans = [(lo, hi)]
    for h in holes:
        band = (pymupdf.Rect(lo - half, at - half, hi + half, at + half) if horizontal
                else pymupdf.Rect(at - half, lo - half, at + half, hi + half))
        if not _strict(band, h):
            continue
        cut0, cut1 = (h.x0, h.x1) if horizontal else (h.y0, h.y1)
        spans = [s for a, b in spans for s in ((a, min(b, cut0 - half)), (max(a, cut1 + half), b))
                 if s[1] - s[0] > 0.01]
    if begin > finish:
        spans = [(b, a) for a, b in reversed(spans)]

    def point(v):
        return pymupdf.Point(v, at) if horizontal else pymupdf.Point(at, v)

    return [(point(a), point(b), offset + abs(a - begin)) for a, b in spans]


def _plain_rect(d: dict):
    """The rectangle a path draws, if it is exactly one axis-aligned rectangle."""
    items = d["items"]
    if len(items) == 1 and items[0][0] == "re":
        return items[0][1]
    if len(items) == 1 and items[0][0] == "qu" and items[0][1].is_rectangular:
        q = items[0][1]
        if _axis_line(q.ul, q.ur) and _axis_line(q.ul, q.ll):
            return q.rect
    if len(items) != 4 or any(item[0] != "l" for item in items):
        return None
    r = d["rect"]
    corners = {(round(x, 2), round(y, 2)) for x in (r.x0, r.x1) for y in (r.y0, r.y1)}
    points = {(round(pt.x, 2), round(pt.y, 2)) for item in items for pt in item[1:]}
    if points == corners and all(_axis_line(item[1], item[2]) for item in items):
        return r
    return None


def _clip_region(clips: list):
    """Intersection of rectangular clips, or None when a clip has another shape."""
    pymupdf = _pymupdf()
    region = pymupdf.Rect(-1e9, -1e9, 1e9, 1e9)
    for c in clips:
        if not c.get("items") or _plain_rect({"items": c["items"], "rect": c["scissor"]}) is None:
            return None
        region &= c["scissor"]
    return region


def _visible_parts(d: dict, holes: list, clip) -> list[tuple] | None:
    """What of a plain shape lies outside the holes, as ("rect", Rect) and ("line", p1, p2, dash offset)
    parts;
    None when the shape is not a plain rectangle or straight horizontal/vertical line."""
    stroke, fill = "s" in d["type"], "f" in d["type"]
    half = max((d.get("width") or 0) / 2, 0.25)
    items = d["items"]
    if len(items) == 1 and items[0][0] == "l" and not fill:
        if not _axis_line(items[0][1], items[0][2]):
            return None
        segments = [(items[0][1], items[0][2], 0.0)]
        rect = None
    else:
        rect = _plain_rect(d)
        if rect is None:
            return None
        corners = [rect.tl, rect.tr, rect.br, rect.bl, rect.tl]
        lengths = [rect.width, rect.height, rect.width, rect.height]
        segments = [(corners[k], corners[k + 1], sum(lengths[:k])) for k in range(4)] if stroke else []
    parts: list[tuple] = []
    if fill and rect is not None:
        parts += [("rect", p) for p in _minus(rect & clip, holes)]
    for p1, p2, offset in segments:
        for a, b, at in _segment_parts(p1, p2, half, holes, offset):
            piece = _clip_segment(a, b, at, clip)
            if piece:
                parts.append(("line", *piece))
    return parts


def _clip_segment(a, b, offset: float, clip):
    """The part of the horizontal/vertical segment a-b inside the rectangular clip (dash offset kept)."""
    pymupdf = _pymupdf()
    horizontal = abs(a.y - b.y) < 0.01
    if horizontal and not clip.y0 <= a.y <= clip.y1 or not horizontal and not clip.x0 <= a.x <= clip.x1:
        return None
    lo, hi = (clip.x0, clip.x1) if horizontal else (clip.y0, clip.y1)
    start, end = (a.x, b.x) if horizontal else (a.y, b.y)
    new_start, new_end = min(max(start, lo), hi), min(max(end, lo), hi)
    if abs(new_end - new_start) < 0.01:
        return None

    def point(v):
        return pymupdf.Point(v, a.y) if horizontal else pymupdf.Point(a.x, v)

    return point(new_start), point(new_end), offset + abs(new_start - start)


def _redraw_line_art(page, areas: list, drawings: list[dict], log: list) -> tuple[set[int], list]:
    """Redraw the parts outside the boxes of the plain shapes apply_redactions() removed. Shapes that
    nothing painted earlier overlaps (page, slide, cell backgrounds) go back underneath everything, shapes
    nothing was painted over go on top, lines on top minus whatever was painted over them; the boxes are
    then painted again. Returns the sequence numbers of the shapes whose visible part is fully back, and
    the bounds of the removed shapes whose visible part is not."""
    pymupdf = _pymupdf()
    shapes, stack = [], []
    done: set[int] = set()
    for d in drawings:
        if d["type"] in ("clip", "group"):
            stack[d["level"]:] = [d]
            continue
        d["clips"] = [c for c in stack[:d["level"]] if c["type"] == "clip"]
        shapes.append(d)
    remaining = Counter(_sig(d) for d in page.get_drawings(extended=True) if d["type"] not in ("clip", "group"))
    painting = [(kind.startswith(("fill-", "stroke-")), pymupdf.Rect(r)) for kind, r in log]
    under, over, moved, missing = [], [], set(), []
    for d in shapes:
        if remaining[_sig(d)]:
            remaining[_sig(d)] -= 1
            continue
        stroke_half = max((d.get("width") or 0) / 2, 0.5) if "s" in d["type"] else 0
        missing.append((d["seqno"], pymupdf.Rect(d["rect"]) + (-stroke_half, -stroke_half, stroke_half, stroke_half)))
        if d.get("fill_opacity") == 0 and d.get("stroke_opacity") == 0:
            continue
        clip = _clip_region(d["clips"])
        parts = _visible_parts(d, areas, clip) if clip is not None else None
        if not parts:
            continue
        half = max((d.get("width") or 0) / 2, 0.25) if "s" in d["type"] else 0
        bounds = [pymupdf.Rect(p[1]) if p[0] == "rect"
                  else pymupdf.Rect(p[1], p[2]).normalize() + (-half, -half, half, half) for p in parts]
        seq = d["seqno"]
        earlier = [j for j in range(min(seq, len(painting)))
                   if painting[j][0] and any(_strict(painting[j][1], b) for b in bounds)]
        if all(j in moved for j in earlier):
            under.append((d, parts))
            moved.add(seq)
            done.add(seq)
            continue
        later = [painting[j][1] for j in range(seq + 1, len(painting)) if painting[j][0]]
        if not any(_strict(r, b) for r in later for b in bounds):
            over.append((d, parts))  # nothing was painted over it: on top is where it was
            done.add(seq)
        elif "s" in d["type"] and all(p[0] == "line" for p in parts):
            lines = []
            for _kind, a, b, offset in parts:
                lines += [("line", *piece) for piece in _segment_parts(a, b, half, later, offset)]
            if lines:
                over.append((d, lines))
        # Other fills: the picture patch shows their visible part.
    for d, parts in reversed(under):
        _draw_parts(page, d, parts, overlay=False)
    for d, parts in over:
        _draw_parts(page, d, parts, overlay=True)
    if over:
        for a in areas:
            page.draw_rect(a, color=None, fill=(0, 0, 0), width=0)
    return done, [r for seq, r in missing if seq not in done]


def _removed_paint(before: list, after: list) -> set[int]:
    """Indices in the drawing log of the paths, shadings and images that redaction took away."""
    def key(entry):
        return entry[0], tuple(round(v, 1) for v in entry[1])

    remaining = Counter(key(e) for e in after)
    removed = set()
    for j, entry in enumerate(before):
        if remaining[key(entry)]:
            remaining[key(entry)] -= 1
        elif entry[0].startswith(("fill-", "stroke-")) and "text" not in entry[0]:
            removed.add(j)
    return removed


def _recompress_scans(page, jpegs: set[int], placed_before: list[dict]) -> None:
    """MuPDF stores the images it blanked as new lossless Flate images: a JPEG scan grows several times.
    Store as JPEG again the new images placed where a JPEG was."""
    pymupdf = _pymupdf()
    doc = page.parent
    old = {info["xref"] for info in placed_before}
    jpeg_places = {tuple(round(v, 1) for v in info["bbox"]) for info in placed_before if info["xref"] in jpegs}
    for xref, smask, _w, _h, bpc, _cs, _alt, _name, filt, *_rest in page.get_images(full=True):
        if xref in old or filt == "DCTDecode" or smask or bpc != 8:
            continue
        if not any(tuple(round(v, 1) for v in r) in jpeg_places for r in page.get_image_rects(xref)):
            continue
        try:
            pix = pymupdf.Pixmap(doc, xref)
            if pix.alpha or pix.n not in (1, 3):
                continue
            page.replace_image(xref, stream=pix.tobytes("jpeg", jpg_quality=90))
        except Exception:
            continue


def _draw_parts(page, d: dict, parts: list[tuple], overlay: bool) -> None:
    def opacity(key):
        value = d.get(key)
        return 1 if value is None else value

    rects = [part[1] for part in parts if part[0] == "rect"]
    if rects:
        # One path for all the pieces: separate fills would show hairline seams where they meet.
        shape = page.new_shape()
        for r in rects:
            shape.draw_rect(r)
        shape.finish(color=None, fill=d.get("fill"), fill_opacity=opacity("fill_opacity"), width=0)
        shape.commit(overlay=overlay)
    lines = [part[1:] for part in parts if part[0] == "line"]
    if not lines:
        return
    cap = d.get("lineCap") or 0
    if isinstance(cap, (tuple, list)):
        cap = max(cap)
    pattern = re.match(r"\[\s*([^\]]*?)\s*\]\s*([-\d.]+)", d.get("dashes") or "")
    dashed = bool(pattern and pattern.group(1))
    # A dashed piece continues the pattern where it was on the original line.
    groups = [[line] for line in lines] if dashed else [lines]
    for group in groups:
        dashes = f"[{pattern.group(1)}] {float(pattern.group(2)) + group[0][2]:g}" if dashed else None
        shape = page.new_shape()
        for a, b, _offset in group:
            shape.draw_line(a, b)
        shape.finish(color=d.get("color"), fill=None, width=d.get("width") or 0, dashes=dashes,
                     stroke_opacity=opacity("stroke_opacity"), lineCap=int(cap),
                     lineJoin=int(d.get("lineJoin") or 0), closePath=False)
        shape.commit(overlay=overlay)


def _text_free(doc):
    """The single page of doc, unrotated, without its text, and without image smoothing (an interpolated
    image would bleed the colour of hidden pixels into the visible ones next to a box)."""
    pymupdf = _pymupdf()
    page = doc[0]
    page.set_rotation(0)
    page.add_redact_annot(page.rect, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                          text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    for img in page.get_images(full=True):
        doc.xref_set_key(img[0], "Interpolate", "false")
    return page


def _render(page, zoom: float, clip):
    import numpy as np

    pymupdf = _pymupdf()
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, annots=False, alpha=False)
    pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    return pixels, (pix.x, pix.y)


def _patch_visible(page, areas: list, original, region) -> None:
    """Whatever else the boxes removed (gradient or patterned fills, curves, clipped shapes) within region:
    put back a picture of what the original page showed there, without its text. The picture is black in
    and around the boxes, so nothing hidden is stored."""
    pymupdf = _pymupdf()
    if region.is_empty:
        return
    zoom = PATCH_DPI / 72
    pixels = region.width * region.height * zoom * zoom
    if pixels > PATCH_MAX_PIXELS:
        zoom *= (PATCH_MAX_PIXELS / pixels) ** 0.5
    current = _page_copy(page.parent, page.number)
    try:
        before, after = _text_free(original), _text_free(current)
        # Horizontal strips keep each render small whatever the page size.
        strip = max(1.0, PATCH_TILE_PIXELS / (region.width * zoom * zoom))
        y = region.y0
        while y < region.y1:
            band = pymupdf.Rect(region.x0, y, region.x1, min(region.y1, y + strip))
            _patch_band(page, areas, before, after, band, zoom)
            y = band.y1
    finally:
        current.close()


def _patch_band(page, areas: list, original_page, current_page, region, zoom: float) -> None:
    import numpy as np

    pymupdf = _pymupdf()
    before, origin = _render(original_page, zoom, region)
    after, _origin = _render(current_page, zoom, region)
    if before.shape != after.shape:
        return
    diff = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    del after
    alpha = np.clip(diff.astype(np.int32) * 4, 0, 255).astype(np.uint8)
    alpha[diff < 6] = 0
    height, width = alpha.shape
    boxes = np.zeros(alpha.shape, dtype=bool)
    margins = np.zeros(alpha.shape, dtype=bool)
    shift = pymupdf.Matrix(zoom, zoom) * pymupdf.Matrix(1, 0, 0, 1, -origin[0], -origin[1])
    for a in areas:
        r = a * shift
        x0, y0 = max(0, int(r.x0) - 1), max(0, int(r.y0) - 1)
        x1, y1 = min(width, int(r.x1) + 2), min(height, int(r.y1) + 2)
        if x0 >= x1 or y0 >= y1:
            continue
        boxes[y0:y1, x0:x1] = True
        # Pixels just outside a box blend in what it hides (anti-aliasing): paint them like the box.
        margins[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = True
    margins &= ~boxes & (diff >= 6)
    del diff
    colours = before.copy()
    colours[margins | boxes] = 0
    alpha[margins] = 255
    alpha[boxes] = 0
    # Without text, the original picture is exactly what the page showed: on top it restores the look
    # whatever the stacking order was. Where text remains, the picture goes underneath instead.
    text = np.zeros(alpha.shape, dtype=bool)
    for block in page.get_text("dict", flags=0, clip=region)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                r = pymupdf.Rect(span["bbox"]) * shift
                text[max(0, int(r.y0) - 1):int(r.y1) + 2, max(0, int(r.x0) - 1):int(r.x1) + 2] = True
    for overlay, part in ((False, np.where(text, alpha, 0)), (True, np.where(text, 0, alpha))):
        _insert_patch(page, colours, part.astype(np.uint8), zoom, origin, overlay)


def _insert_patch(page, colours, alpha, zoom: float, origin: tuple, overlay: bool) -> None:
    import numpy as np
    from PIL import Image

    pymupdf = _pymupdf()
    ys, xs = np.nonzero(alpha)
    if not len(xs):
        return
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    mask = alpha[y0:y1, x0:x1]
    # Only the pixels the mask shows are kept: an extracted image must not carry anything else.
    crop = np.where(mask[:, :, None] > 0, colours[y0:y1, x0:x1], 0).astype(np.uint8)
    colour, mask_png = io.BytesIO(), io.BytesIO()
    Image.fromarray(np.ascontiguousarray(crop)).save(colour, "JPEG", quality=92)
    Image.fromarray(np.ascontiguousarray(mask)).save(mask_png, "PNG")
    rect = pymupdf.Rect((origin[0] + x0) / zoom, (origin[1] + y0) / zoom,
                        (origin[0] + x1) / zoom, (origin[1] + y1) / zoom)
    # Both renders are unrotated, like the coordinates insert_image() takes.
    page.insert_image(rect, stream=colour.getvalue(), mask=mask_png.getvalue(), overlay=overlay,
                      keep_proportion=False)
