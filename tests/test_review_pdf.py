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
    doc.set_toc([[1, "About Agent Smith", 1]])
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
    assert all("smith" not in title.lower() for _lvl, title, _page in doc.get_toc())
    raw = b"".join(doc.xref_object(x).encode() for x in range(1, doc.xref_length()))
    assert b"Smith" not in raw
    doc.close()


def test_pdf_text_is_not_markup():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "If x<y and y>z use <div> & AT&T &lt;", fontsize=11)
    md = pdf.to_markdown(doc)
    from rayonite.engine import documents

    rendered = documents.markdown_to_html(md)
    assert "<div>" not in rendered and "<y" not in rendered
    assert "x&lt;y" in rendered and "&amp;lt;" in rendered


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
