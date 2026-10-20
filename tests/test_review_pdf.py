"""Regression tests for PDF review findings."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from rayonite.engine import pdf
from rayonite.engine.base import Context


def _run(fn, *args):
    ctx = Context()
    try:
        return fn(ctx, *args)
    finally:
        ctx.finish()


def _secret_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 72), "Agent Smith signed here.", fontsize=12)
    page.draw_line((100, 300), (400, 300), width=3)  # a "signature" only partly under the box
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = "name"
    widget.field_value = "Agent Smith"
    widget.rect = pymupdf.Rect(72, 400, 300, 420)
    page.add_widget(widget)
    page.add_text_annot((500, 500), "Call Agent Smith tomorrow")
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 600, 200, 620),
                      "uri": "mailto:smith@example.com"})
    doc.set_toc([[1, "About Agent Smith", 1, {"kind": pymupdf.LINK_GOTO, "page": 0, "to": pymupdf.Point(72, 300),
                                              "zoom": 2}]])
    doc.save(str(path))
    doc.close()
    return path


def test_redaction_removes_hidden_copies(tmp_path):
    src = _secret_pdf(tmp_path / "secret.pdf")
    # Box over the left part of the line only; term search for the name.
    box = {"0": [[90 / 612, 290 / 792, 110 / 612, 20 / 792]]}
    res = _run(pdf.redact, src, {"boxes": box, "terms": ["smith"]})
    doc = pymupdf.open(str(res.outputs[0]))
    page = doc[0]
    assert "smith" not in page.get_text().lower()
    box_rect = pymupdf.Rect(90, 290, 200, 310)
    lines = [d["rect"] for d in page.get_drawings() if d["type"] == "s"]
    assert lines and all(r.x0 > box_rect.x1 for r in lines)  # only the visible part of the line came back
    assert not list(page.widgets())
    assert not [a for a in page.annots() if "smith" in (a.info.get("content") or "").lower()]
    assert not [link for link in page.get_links() if "smith" in link.get("uri", "")]
    toc = doc.get_toc(simple=False)
    assert toc[0][1] == "About Agent █████"
    assert toc[0][3]["to"] == pymupdf.Point(72, 300) and toc[0][3]["zoom"] == 2  # destination kept
    raw = doc.tobytes(garbage=0, expand=255)  # every object, streams decompressed
    assert b"smith" not in raw.lower() and "Smith".encode("utf-16-be") not in raw
    doc.close()


def _pixels(page, dpi=72):
    import numpy as np

    pix = page.get_pixmap(dpi=dpi)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).astype(int)


def test_redaction_keeps_what_stays_visible(tmp_path):
    import numpy as np

    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.draw_rect(page.rect, color=None, fill=(0.1, 0.1, 0.3))  # slide background
    page.insert_text((50, 100), "Salary of Agent Smith: 98,000", fontsize=14, color=(1, 1, 1))
    page.draw_line((40, 120), (560, 120), color=(1, 1, 1), width=1)  # table rule crossing the box
    page.draw_rect((200, 150, 260, 170), color=None, fill=(1, 0, 0))  # chart bar whose end is hidden
    shape = page.new_shape()  # a barcode: one path made of several rectangles
    for x in range(400, 440, 8):
        shape.draw_rect((x, 300, x + 4, 340))
    shape.finish(fill=(0, 0, 0), color=None)
    shape.commit()
    src = tmp_path / "slide.pdf"
    doc.save(str(src))
    doc.close()
    box = pymupdf.Rect(230, 80, 370, 180)
    boxes = {"0": [[box.x0 / 600, box.y0 / 400, box.width / 600, box.height / 400],
                   [405 / 600, 290 / 400, 10 / 600, 60 / 400]]}
    res = _run(pdf.redact, src, {"boxes": boxes})
    before, page = _pixels(pymupdf.open(str(src))[0]), pymupdf.open(str(res.outputs[0]))[0]
    after = _pixels(page)
    outside = np.ones(before.shape[:2], bool)
    outside[78:183, 228:373] = False
    outside[288:353, 403:418] = False
    assert np.abs(before - after).max(axis=2)[outside].max() < 40  # nothing visible was lost
    assert "Salary of" in page.get_text()
    # Nothing red is drawn under the box: the bar's hidden length is gone from the file.
    assert all(d["rect"].x1 <= box.x0 + 0.5 for d in page.get_drawings() if d.get("fill") == (1.0, 0.0, 0.0))


def test_redaction_union_of_boxes_and_gradients(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    shading = doc.get_new_xref()
    doc.update_object(shading, "<</ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 600 0] /Function "
                               "<</FunctionType 2 /Domain [0 1] /C0 [0.1 0.2 0.6] /C1 [0.9 0.9 1] /N 1>>>>")
    pattern = doc.get_new_xref()
    doc.update_object(pattern, f"<</Type /Pattern /PatternType 2 /Shading {shading} 0 R>>")
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, b"/Pattern cs /P0 scn 0 0 600 400 re f 1 0 0 rg 200 230 60 20 re f")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<</Pattern<</P0 {pattern} 0 R>>>>")
    src = tmp_path / "grad.pdf"
    doc.save(str(src))
    doc.close()
    # Two stacked boxes that together hide the end of the red bar (y 150..170 on screen).
    boxes = {"0": [[240 / 600, 140 / 400, 40 / 600, 20 / 400], [240 / 600, 160 / 400, 40 / 600, 20 / 400]]}
    res = _run(pdf.redact, src, {"boxes": boxes})
    out = pymupdf.open(str(res.outputs[0]))
    page = out[0]
    assert all(d["rect"].x1 <= 240.5 for d in page.get_drawings() if d.get("fill") == (1.0, 0.0, 0.0))
    assert abs(_pixels(page)[50, 100] - _pixels(pymupdf.open(str(src))[0])[50, 100]).max() < 40  # gradient kept
    raw = out.tobytes(garbage=0, expand=255)
    assert b"200 230 60 20 re" not in raw


def test_redaction_marked_content_and_form_scripts(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 50), "Visible", fontsize=12)
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, b"/Span <</ActualText (Agent \\(Smith\\))>> BDC BT /F1 12 Tf 50 200 Td "
                               b"(A. S.) Tj ET EMC")
    contents = doc.xref_get_key(page.xref, "Contents")
    doc.xref_set_key(page.xref, "Contents", f"[{contents[1].strip('[]')} {content} 0 R]")
    doc.save(str(tmp_path / "tagged.pdf"))
    doc.close()
    res = _run(pdf.redact, tmp_path / "tagged.pdf", {"terms": ["smith"]})
    out = pymupdf.open(str(res.outputs[0]))
    assert b"smith" not in out.tobytes(garbage=0, expand=255).lower()
    assert "Visible" in out[0].get_text()


def test_redaction_turkish_spelling(tmp_path):
    doc = pymupdf.open()
    font = Path(__file__).resolve().parents[1] / "rayonite" / "assets" / "fonts" / "Inter-Regular.otf"
    doc.new_page().insert_text((72, 72), "Sayın IŞIK ve Şahin", fontsize=12, fontname="inter", fontfile=str(font))
    doc.save(str(tmp_path / "tr.pdf"))
    doc.close()
    from rayonite.engine import redaction

    page = pymupdf.open(str(tmp_path / "tr.pdf"))[0]
    assert redaction.search(page, ["Işık"]) and redaction.search(page, ["ŞAHİN"])
    assert redaction.mentions("Sayın IŞIK", ["ışık"]) and redaction.scrub("Bay IŞIK", ["ışık"]) == "Bay █████"


def test_pdf_text_is_not_markup():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "If x<y and y>z use <div> & AT&T &lt;", fontsize=11)
    md = pdf.to_markdown(doc)
    from rayonite.engine import documents

    rendered = documents.markdown_to_html(md)
    assert "<div>" not in rendered and "<y" not in rendered
    assert "x&lt;y" in rendered and "&amp;lt;" in rendered
    attrs = pymupdf.open()
    attrs.new_page().insert_text((72, 72), "Report {: onclick=alert(1) }", fontsize=11)
    assert 'onclick="' not in documents.markdown_to_html(pdf.to_markdown(attrs))  # no attribute list


def test_pdf_to_tiff_and_pptx_pages(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=300, height=400)
    doc.new_page(width=400, height=300)  # landscape page in a portrait document
    src = tmp_path / "mixed.pdf"
    doc.save(str(src))
    doc.close()
    from PIL import Image

    tiff = _run(pdf.to_images, src, "tiff", 72).outputs[0]
    with Image.open(tiff) as im:
        assert im.n_frames == 2
        im.seek(1)
        assert im.size == (400, 300)
    from pptx import Presentation

    prs = Presentation(str(_run(pdf.to_pptx, src)))
    pic = list(prs.slides)[1].shapes[0]
    assert abs(pic.width / pic.height - 400 / 300) < 0.01


def test_pdf_to_xlsx_control_characters(tmp_path, monkeypatch):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "plain text", fontsize=11)
    src = tmp_path / "ctl.pdf"
    doc.save(str(src))
    doc.close()
    monkeypatch.setattr(pdf, "extract_text", lambda d: "bad\x01cell\x02 here\n")
    out = _run(pdf.to_xlsx, src)
    from openpyxl import load_workbook

    assert load_workbook(out).active["A1"].value == "badcell here"


def test_redaction_images_hold_nothing_under_boxes(tmp_path):
    """Every image of the output, read without its mask, is blank (one flat colour) under the boxes."""
    import io

    import numpy as np
    from PIL import Image, ImageDraw

    photo = Image.new("RGB", (300, 200), (230, 230, 240))
    ImageDraw.Draw(photo).ellipse((150, 40, 260, 160), fill=(220, 30, 30))
    buf = io.BytesIO()
    photo.save(buf, "JPEG", quality=90)
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    shading = doc.get_new_xref()
    doc.update_object(shading, "<</ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 600 0] /Function "
                               "<</FunctionType 2 /Domain [0 1] /C0 [0.1 0.2 0.6] /C1 [0.9 0.9 1] /N 1>>>>")
    pattern = doc.get_new_xref()
    doc.update_object(pattern, f"<</Type /Pattern /PatternType 2 /Shading {shading} 0 R>>")
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    # Gradient background, then a vector "signature" curve crossing the box.
    doc.update_stream(content, b"/Pattern cs /P0 scn 0 0 600 400 re f "
                               b"1 0 0 RG 3 w 60 100 m 120 160 180 40 240 100 c 300 160 360 40 420 100 c S")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<</Pattern<</P0 {pattern} 0 R>>>>")
    page.insert_image(pymupdf.Rect(300, 200, 600, 400), stream=buf.getvalue())
    src = tmp_path / "leak.pdf"
    doc.save(str(src))
    doc.close()
    box = pymupdf.Rect(200, 260, 470, 360)  # over the middle of the curve and half of the red disc
    res = _run(pdf.redact, src, {"boxes": {"0": [[box.x0 / 600, box.y0 / 400, box.width / 600, box.height / 400]]}})
    out = pymupdf.open(str(res.outputs[0]))
    page = out[0]
    inner = box + (1, 1, -1, -1)
    checked = 0
    for xref, *_rest in page.get_images(full=True):
        pix = pymupdf.Pixmap(out, xref)
        if pix.n - pix.alpha != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        for placed in page.get_image_rects(xref):
            hidden = inner & placed
            if hidden.is_empty:
                continue
            sx, sy = pix.width / placed.width, pix.height / placed.height
            x0, x1 = int((hidden.x0 - placed.x0) * sx), int((hidden.x1 - placed.x0) * sx)
            y0, y1 = int((hidden.y0 - placed.y0) * sy), int((hidden.y1 - placed.y0) * sy)
            under = pixels[y0:y1, x0:x1].reshape(-1, 3).astype(int)
            assert (under.max(axis=0) - under.min(axis=0)).max() < 40, f"image {xref} keeps content under the box"
            checked += 1
    assert checked  # the patch and the photo both overlap the box


def test_redaction_boxed_actual_text_and_smoothed_images(tmp_path):
    import io

    import numpy as np
    from PIL import Image

    # Replacement text split differently from the glyphs (hyphenation): the boxed number must go.
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((50, 50), "Header", fontsize=12)
    font = page.get_fonts()[0][4]
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, f"/Span <</ActualText (phone-number 5551234 extension)>> BDC BT /{font} 12 Tf "
                               f"50 300 Td (phone-num ber 5551234 exten sion) Tj ET EMC".encode())
    kind, value = doc.xref_get_key(page.xref, "Contents")
    doc.xref_set_key(page.xref, "Contents", f"[{value.strip('[]')} {content} 0 R]")
    doc.save(str(tmp_path / "hyphen.pdf"))
    doc.close()
    start = 50 + pymupdf.get_text_length("phone-num ber ", fontname="helv", fontsize=12)
    box = pymupdf.Rect(start - 1, 88, start + pymupdf.get_text_length("5551234", fontname="helv", fontsize=12) + 1, 104)
    res = _run(pdf.redact, tmp_path / "hyphen.pdf",
               {"boxes": {"0": [[box.x0 / 600, box.y0 / 400, box.width / 600, box.height / 400]]}})
    assert b"5551234" not in pymupdf.open(str(res.outputs[0])).tobytes(garbage=0, expand=255)

    # A smoothed low-resolution image: the ring put back around the box must not glow with a hidden pixel.
    outputs = {}
    for name, secret in (("secret", True), ("clean", False)):
        pixels = np.full((6, 8, 3), (60, 160, 60), np.uint8)
        if secret:
            pixels[2:4, 3:5] = (255, 0, 0)
        buf = io.BytesIO()
        Image.fromarray(pixels).save(buf, "PNG")
        doc = pymupdf.open()
        xref = doc.new_page(width=600, height=400).insert_image(pymupdf.Rect(100, 50, 500, 350), stream=buf.getvalue())
        doc.xref_set_key(xref, "Interpolate", "true")
        doc.save(str(tmp_path / f"{name}.pdf"))
        doc.close()
        box = pymupdf.Rect(248, 148, 352, 252)
        res = _run(pdf.redact, tmp_path / f"{name}.pdf",
                   {"boxes": {"0": [[box.x0 / 600, box.y0 / 400, box.width / 600, box.height / 400]]}})
        outputs[name] = _pixels(pymupdf.open(str(res.outputs[0]))[0])
    assert np.abs(outputs["secret"] - outputs["clean"]).max() < 12


def test_redaction_partly_removed_paths(tmp_path):
    import numpy as np

    # A barcode drawn as one path: the bars above a boxed tracking number stay.
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    shape, x = page.new_shape(), 40
    for k in range(70):
        width = 1 + k % 3
        shape.draw_rect(pymupdf.Rect(x, 40, x + width, 100))
        x += width + 1 + (k * 7) % 3
    shape.finish(color=None, fill=(0, 0, 0))
    shape.commit()
    page.insert_text((130, 108), "SMITH-4471", fontsize=10)
    doc.save(str(tmp_path / "label.pdf"))
    doc.close()
    res = _run(pdf.redact, tmp_path / "label.pdf", {"terms": ["SMITH-4471"]})
    bars = pymupdf.Rect(30, 30, 340, 90)  # above the box
    before = pymupdf.open(str(tmp_path / "label.pdf"))[0].get_pixmap(dpi=144, clip=bars)
    after = pymupdf.open(str(res.outputs[0]))[0].get_pixmap(dpi=144, clip=bars)
    a = np.frombuffer(before.samples, np.uint8).astype(int)
    b = np.frombuffer(after.samples, np.uint8).astype(int)
    assert (np.abs(a - b) > 100).mean() < 0.02  # only anti-aliasing differs


def test_redaction_one_field_among_several(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for name, value, y in (("name", "Agent Smith", 100), ("city", "Paris", 200)):
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name, widget.field_value = name, value
        widget.rect = pymupdf.Rect(72, y, 300, y + 20)
        page.add_widget(widget)
    doc.save(str(tmp_path / "form.pdf"))
    doc.close()
    box = {"0": [[70 / 612, 98 / 792, 232 / 612, 24 / 792]]}
    res = _run(pdf.redact, tmp_path / "form.pdf", {"boxes": box})
    out = pymupdf.open(str(res.outputs[0]))
    assert [(w.field_name, w.field_value) for w in out[0].widgets()] == [("city", "Paris")]
    res = _run(pdf.redact, tmp_path / "form.pdf", {"terms": ["smith"]})
    assert b"smith" not in pymupdf.open(str(res.outputs[0])).tobytes(garbage=0, expand=255).lower()
