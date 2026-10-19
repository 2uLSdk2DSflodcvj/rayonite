"""Regression tests for PDF review findings."""

from __future__ import annotations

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
    assert not [d for d in page.get_drawings() if d["type"] == "s"]  # the whole touched line is gone
    assert not list(page.widgets())
    assert not [a for a in page.annots() if "smith" in (a.info.get("content") or "").lower()]
    assert not [link for link in page.get_links() if "smith" in link.get("uri", "")]
    toc = doc.get_toc(simple=False)
    assert toc[0][1] == "About Agent █████"
    assert toc[0][3]["to"] == pymupdf.Point(72, 300) and toc[0][3]["zoom"] == 2  # destination kept
    raw = doc.tobytes(garbage=0, expand=255)  # every object, streams decompressed
    assert b"smith" not in raw.lower() and "Smith".encode("utf-16-be") not in raw
    doc.close()


def test_redaction_keeps_backgrounds_and_rules(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.draw_rect(page.rect, color=None, fill=(0.1, 0.1, 0.3))  # slide background
    page.insert_text((50, 100), "Salary of Agent Smith: 98,000", fontsize=14, color=(1, 1, 1))
    page.draw_line((40, 120), (560, 120), color=(1, 1, 1), width=1)  # table rule crossing the box
    page.draw_rect((200, 150, 260, 170), color=None, fill=(1, 0, 0))  # chart bar
    src = tmp_path / "slide.pdf"
    doc.save(str(src))
    doc.close()
    # Box over the amount and the end of the bar.
    box = {"0": [[230 / 600, 80 / 400, 140 / 600, 100 / 400]]}
    res = _run(pdf.redact, src, {"boxes": box})
    page = pymupdf.open(str(res.outputs[0]))[0]
    rects = [(d["type"], tuple(round(v) for v in d["rect"])) for d in page.get_drawings()]
    assert ("f", (0, 0, 600, 400)) in rects  # the background is back, underneath the text
    assert "Salary of" in page.get_text()
    assert ("s", (40, 120, 560, 120)) in rects
    assert ("f", (200, 150, 260, 170)) not in rects  # its end was hidden: the bar's length is secret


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
