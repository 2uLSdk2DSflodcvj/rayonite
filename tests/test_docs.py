"""Regression tests for the documents / sheets / archives / integration review findings."""

from __future__ import annotations

import errno
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

from rayonite.config import settings
from rayonite.engine import actions, archives, data, documents, registry, sheets, slides, subtitles
from rayonite.engine.base import Context, EngineError


def _run(fn, *args):
    ctx = Context()
    try:
        return fn(ctx, *args)
    finally:
        ctx.finish()


# -- archives ------------------------------------------------------------------

def test_tar_ending_with_a_docx_is_not_read_as_zip(tmp_path):
    src = tmp_path / "bundle.tar"
    docx = io.BytesIO()
    with zipfile.ZipFile(docx, "w") as zf:
        zf.writestr("word/document.xml", "<d/>")
    with tarfile.open(src, "w") as tf:
        for name, payload in (("proj/README.txt", b"readme"), ("proj/report.docx", docx.getvalue()),
                              ("proj/notes.txt", b"notes")):
            info = tarfile.TarInfo(name)
            info.size, info.mtime = len(payload), 1_700_000_000
            tf.addfile(info, io.BytesIO(payload))
    assert zipfile.is_zipfile(src)  # the trap
    out = _run(archives.extract, src).outputs[0]
    assert sorted(p.name for p in (out / "proj").iterdir()) == ["README.txt", "notes.txt", "report.docx"]
    packed = _run(archives.convert, src, "zip").outputs[0]
    assert sorted(zipfile.ZipFile(packed).namelist()) == ["proj/README.txt", "proj/notes.txt", "proj/report.docx"]


def test_zip_misnamed_as_tgz_still_extracts(tmp_path):
    src = tmp_path / "release.tgz"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("a.txt", "A")
    assert (_run(archives.extract, src).outputs[0] / "a.txt").read_text() == "A"


def _no_zstd(*args, **kwargs):  # tarfile before Python 3.14
    raise tarfile.ReadError("file could not be opened successfully")


def test_tar_python_cannot_open_falls_back_to_tar_tool(tmp_path, monkeypatch):
    if not archives._tar_tool():
        pytest.skip("no tar program")
    src = tmp_path / "backup.tar.zst"
    with tarfile.open(src, "w") as tf:  # plain tar: the system tar reads it whatever the name says
        info = tarfile.TarInfo("top/a.txt")
        info.size, info.mtime = 5, 1_700_000_000
        tf.addfile(info, io.BytesIO(b"hello"))
    monkeypatch.setattr(archives.tarfile, "open", _no_zstd)
    out = _run(archives.extract, src).outputs[0]
    assert (out / "top" / "a.txt").read_text() == "hello"
    (tmp_path / "broken.tar.zst").write_bytes(b"not an archive at all" * 40)
    with pytest.raises(EngineError):
        _run(archives.extract, tmp_path / "broken.tar.zst")


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_tar_tool_drops_links_that_leave_the_folder(tmp_path, monkeypatch):
    if not archives._tar_tool():
        pytest.skip("no tar program")
    secret = tmp_path / "id_test"
    secret.write_text("PRIVATE KEY", encoding="utf-8")
    src = tmp_path / "album.tar.zst"
    with tarfile.open(src, "w") as tf:
        info = tarfile.TarInfo("photos/readme.txt")
        info.size, info.mtime = 3, 1_700_000_000
        tf.addfile(info, io.BytesIO(b"abc"))
        for name, target in (("holiday.jpg", str(secret)), ("up.jpg", "../../id_test"), ("chain.jpg", "holiday.jpg"),
                             ("latest.txt", "readme.txt")):
            link = tarfile.TarInfo(f"photos/{name}")
            link.type, link.linkname, link.mtime = tarfile.SYMTYPE, target, 1_700_000_000
            tf.addfile(link)
    monkeypatch.setattr(archives.tarfile, "open", _no_zstd)
    out = _run(archives.extract, src).outputs[0] / "photos"
    assert sorted(p.name for p in out.iterdir()) == ["latest.txt", "readme.txt"]
    assert (out / "latest.txt").read_text() == "abc"
    with zipfile.ZipFile(_run(archives.convert, src, "zip").outputs[0]) as zf:
        assert sorted(zf.namelist()) == ["photos/latest.txt", "photos/readme.txt"]


# -- subtitles -------------------------------------------------------------------

ASS = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, Bold, Italic, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,16,&Hffffff,0,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:00.50,Default,,0,0,0,,not shown
Dialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,Hello {\\i1}world{\\i0}
Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,Second, line\\Nbelow
"""


def test_ass_events_use_their_own_format_line(tmp_path):
    src = tmp_path / "in.ass"
    src.write_text(ASS, encoding="utf-8")
    cues = subtitles.parse(src)
    assert [(c.start, c.end, c.text) for c in cues] == [(1.0, 2.5, "Hello world"), (3.0, 4.0, "Second, line\nbelow")]
    srt = _run(subtitles.convert, src, "srt").outputs[0].read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:02,500\nHello world" in srt
    empty = tmp_path / "empty.ass"
    empty.write_text(ASS.split("Comment:")[0], encoding="utf-8")
    with pytest.raises(EngineError):
        subtitles.parse(empty)


def test_microdvd_sub_offers_nothing(tmp_path):
    src = tmp_path / "movie.sub"
    src.write_text("{0}{25}Hello\n", encoding="utf-8")
    assert registry.convert_ops([src]) == []


# -- documents -------------------------------------------------------------------

def _pdf_text(path: Path) -> str:
    import pymupdf

    with pymupdf.open(path) as doc:
        return "".join(page.get_text() for page in doc)


@pytest.mark.parametrize("wrapper", ["{img}", "<a href='x'>{img}</a>", "<div><p>Intro</p>{img}{paras}</div>"])
def test_pdf_keeps_text_after_an_inline_image(tmp_path, wrapper):
    from PIL import Image

    Image.new("RGB", (600, 900), (200, 100, 50)).save(tmp_path / "pic.png")
    paras = "".join(f"<p>Paragraph number {i} with some text.</p>" for i in range(1, 61))
    middle = wrapper.format(img='<img src="pic.png">', paras=paras)
    after = "" if "{paras}" in wrapper else paras
    src = tmp_path / "page.html"
    src.write_text(f"<html><body><h1>Title</h1><p>Intro.</p>{middle}{after}</body></html>", encoding="utf-8")
    text = _pdf_text(_run(documents.convert, src, "pdf").outputs[0])
    found = {int(n) for n in re.findall(r"Paragraph number (\d+)", text)}
    assert found == set(range(1, 61))


def _well_formed_epub(path: Path) -> dict[str, str]:
    from lxml import etree

    chapters = {}
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.endswith((".xhtml", ".opf", ".xml")):
                etree.fromstring(zf.read(name))  # raises on XML or namespace errors
                if "chapter" in name:
                    chapters[name] = zf.read(name).decode("utf-8")
    return chapters


def test_control_characters_do_not_break_docx_epub_xlsx(tmp_path):
    from docx import Document
    from openpyxl import load_workbook

    log = tmp_path / "log.txt"
    log.write_text("Start\n\x1b[32mOK\x1b[0m done\x07\n\nform\x0cfeed\n", encoding="utf-8")
    docx = _run(documents.convert, log, "docx").outputs[0]
    assert "[32mOK[0m done" in "".join(p.text for p in Document(str(docx)).paragraphs)
    _well_formed_epub(_run(documents.convert, log, "epub").outputs[0])
    notes = tmp_path / "notes.md"
    notes.write_text("# Title\x0c\n\nbell \x07 here\n", encoding="utf-8")
    _run(documents.convert, notes, "docx")
    csv_src = tmp_path / "ctl.csv"
    csv_src.write_text("a,b\nx\x1by,ok\n", encoding="utf-8")
    xlsx = _run(sheets.convert, csv_src, "xlsx").outputs[0]
    assert load_workbook(xlsx).active["A2"].value == "xy"


def test_control_character_references_are_dropped_too(tmp_path):
    from docx import Document

    src = tmp_path / "ent.md"
    src.write_text('# Title &#27;x\n\nESC &#27;[0m and form feed &#12; in <abbr title="a&#12;b">ab</abbr>\n',
                   encoding="utf-8")
    docx = _run(documents.convert, src, "docx").outputs[0]
    assert [p.text for p in Document(str(docx)).paragraphs] == ["Title x", "ESC [0m and form feed in ab"]
    chapters = _well_formed_epub(_run(documents.convert, src, "epub").outputs[0])
    assert '<abbr title="ab">' in "".join(chapters.values())


def test_word_html_gives_well_formed_epub(tmp_path):
    from PIL import Image

    Image.new("RGB", (10, 10), "red").save(tmp_path / "x.png")
    src = tmp_path / "word.html"
    src.write_text('<html xmlns:o="urn:schemas-microsoft-com:office:office"><body><!-- converted by Word -->'
                   '<p class=MsoNormal>Hello<o:p></o:p></p><![if !vml]><img src="x.png" v:shapes="i1"><![endif]>'
                   '<p>In <st1:place w:st="on">Paris</st1:place></p><div @click="go" xml:lang="fr">ok</div>'
                   "<p><math><![CDATA[x < y]]></math></p></body></html>", encoding="utf-8")
    chapters = _well_formed_epub(_run(documents.convert, src, "epub").outputs[0])
    body = "".join(chapters.values())
    assert "converted by Word" not in body and "Paris" in body and 'src="images/img1.png"' in body
    assert "<![CDATA[x < y]]>" in body


def test_epub_keeps_svg_links_and_declared_prefixes(tmp_path):
    src = tmp_path / "icons.html"
    src.write_text('<body><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
                   '<defs><circle id="c" r="5"/></defs><use xlink:href="#c" fill="red"/></svg>'
                   '<svg xmlns="http://www.w3.org/2000/svg"><use xlink:href="#c"/></svg>'
                   '<aside epub:type="footnote">n<o:p></o:p><x:y xmlns:x="urn:x" x:z="1">kept</x:y>'
                   '<xmlns:q>w</xmlns:q><b xmlns:e="" e:f="1">b</b></aside></body>', encoding="utf-8")
    body = "".join(_well_formed_epub(_run(documents.convert, src, "epub").outputs[0]).values())
    assert body.count('xlink:href="#c"') == 2 and 'epub:type="footnote"' in body
    assert "o:p" not in body and 'x:z="1"' in body and "kept</x:y>" in body


def test_html_embeds_only_images_from_its_folder(tmp_path):
    from PIL import Image

    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_test").write_text("-----BEGIN OPENSSH PRIVATE KEY-----", encoding="utf-8")
    page_dir = tmp_path / "Downloads"
    (page_dir / "ebook_files").mkdir(parents=True)
    (page_dir / "secret.txt").write_text("bank details", encoding="utf-8")
    Image.new("RGB", (8, 8), "blue").save(page_dir / "ebook_files" / "ok.png")
    Image.new("RGB", (8, 8), "green").save(tmp_path / "private.png")
    src = page_dir / "ebook.html"
    src.write_text(f'<p>a<img src="../.ssh/id_test"><img src="{tmp_path / "private.png"}">'
                   '<img src="secret.txt"><img src="ebook_files/ok.png"></p>', encoding="utf-8")
    epub = _run(documents.convert, src, "epub").outputs[0]
    with zipfile.ZipFile(epub) as zf:
        images = [zf.read(n) for n in zf.namelist() if n.startswith("OEBPS/images/")]
    assert len(images) == 1 and images[0].startswith(b"\x89PNG")


def test_html_image_paths_with_a_root_are_never_resolved(tmp_path, monkeypatch):
    touched = []

    def spy(real):
        def wrapper(self, *args, **kwargs):
            touched.append(str(self))
            return real(self, *args, **kwargs)
        return wrapper

    src = tmp_path / "page.html"
    src.write_text('<p><img src="//fileserver/share/a.png"><img src="/etc/hostname"><img src="b.png"></p>',
                   encoding="utf-8")
    # On Windows, resolving or stat-ing '//host/share/a.png' connects to that host.
    monkeypatch.setattr(Path, "resolve", spy(Path.resolve))
    monkeypatch.setattr(Path, "is_file", spy(Path.is_file))
    _run(documents.convert, src, "pdf")
    assert not [t for t in touched if "fileserver" in t or "hostname" in t]
    assert str(tmp_path / "b.png") in touched


def test_odt_rtf_from_markdown_and_epub_go_through_docx(tmp_path, monkeypatch):
    from docx import Document

    seen: list[Path] = []

    def fake_convert(ctx, src, fmt, filter_spec=None):
        seen.append(src)
        if src.suffix == ".docx":
            assert [p.style.name for p in Document(str(src)).paragraphs][0] == "Heading 1"
        produced = ctx.temp_dir() / f"{src.stem}.{fmt}"
        produced.write_bytes(b"converted")
        return produced

    monkeypatch.setattr(documents.office, "available", lambda: True)
    monkeypatch.setattr(documents.office, "convert", fake_convert)
    notes = tmp_path / "notes.md"
    notes.write_text("# Title\n\nSome **bold** text.\n", encoding="utf-8")
    book = _run(documents.convert, notes, "epub").outputs[0]
    for src in (notes, book):
        for target in ("odt", "rtf"):
            out = _run(documents.convert, src, target).outputs[0]
            assert out.read_bytes() == b"converted" and seen[-1].suffix == ".docx"
    report = tmp_path / "report.docx"
    doc = Document()
    doc.add_heading("Report", level=1)
    doc.save(str(report))
    _run(documents.convert, report, "odt")
    assert seen[-1] == report


# -- presentations -----------------------------------------------------------------

def _fake_office_pdf(pages: int):
    def convert(ctx, src, fmt, filter_spec=None):
        import pymupdf

        doc = pymupdf.open()
        for i in range(pages):
            doc.new_page(width=200, height=150).insert_text((20, 40), f"Slide {i + 1}")
        produced = ctx.temp_dir() / f"{src.stem}.pdf"
        doc.save(str(produced))
        return produced
    return convert


@pytest.mark.parametrize("mode", ["beside", "folder"])
def test_slides_to_images_land_once_across_drives(tmp_path, monkeypatch, mode):
    real_rename, tmpfs = os.rename, tmp_path / "tmpfs"
    tmpfs.mkdir()

    def cross_device_rename(a, b, *args, **kwargs):  # the temp dir is on another drive (tmpfs, C: vs D:)
        if Path(a).is_relative_to(tmpfs) != Path(b).is_relative_to(tmpfs):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(a, b, *args, **kwargs)

    monkeypatch.setattr(tempfile, "tempdir", str(tmpfs))
    monkeypatch.setattr(os, "rename", cross_device_rename)
    monkeypatch.setattr(slides.office, "available", lambda: True)
    out_dir = tmp_path / "out" if mode == "folder" else tmp_path
    if mode == "folder":
        settings().set("output_mode", "folder")
        settings().set("output_folder", str(out_dir))
    for name, pages in (("Deck", 3), ("One", 1)):
        (tmp_path / f"{name}.pptx").write_bytes(b"pptx")
        monkeypatch.setattr(slides.office, "convert", _fake_office_pdf(pages))
        _run(slides.convert, tmp_path / f"{name}.pptx", "jpg")
    produced = sorted(str(p.relative_to(out_dir)) for p in out_dir.rglob("*.jpg"))
    assert produced == ["Deck (JPG)/Deck 01.jpg", "Deck (JPG)/Deck 02.jpg", "Deck (JPG)/Deck 03.jpg", "One.jpg"]
    assert sorted(p.name for p in out_dir.iterdir() if p.is_dir() and "JPG" in p.name) == ["Deck (JPG)"]


# -- spreadsheets ----------------------------------------------------------------

def test_csv_values_are_not_rewritten(tmp_path):
    line = "1E5,2.50,1.10,3.00,+33612345678,12345678901234567890,1_000,02134,1.5,-3,0,0.1,=> next,1234567890123456"
    src = tmp_path / "items.csv"
    src.write_text("a,b,c,d,e,f,g,h,i,j,k,l,m,n\n" + line + "\n", encoding="utf-8")
    assert sheets.read_delimited(src)[1][8:12] == [1.5, -3, 0, 0.1]
    tsv = _run(sheets.convert, src, "tsv").outputs[0]
    assert tsv.read_text(encoding="utf-8-sig").splitlines()[1] == line.replace(",", "\t")
    row = json.loads(_run(sheets.convert, src, "json").outputs[0].read_text(encoding="utf-8"))[0]
    assert row["e"] == "+33612345678" and row["h"] == "02134" and row["i"] == 1.5
    assert row["n"] == "1234567890123456"  # 16 digits: a float would lose the last one in a spreadsheet


def test_csv_decimals_are_numbers_in_spreadsheets(tmp_path):
    from openpyxl import load_workbook

    src = tmp_path / "prices.csv"
    src.write_text("item,price\nTea,12.50\nCake,3.00\nPie,.75\nRef,0042\n", encoding="utf-8")
    ws = load_workbook(_run(sheets.convert, src, "xlsx").outputs[0]).active
    assert [(c.value, c.data_type) for c in ws["B"][1:]] == [(12.5, "n"), (3, "n"), (0.75, "n"), ("0042", "s")]
    ods = _run(sheets.convert, src, "ods").outputs[0]
    assert [row[1] for row in sheets.read(None, ods)[0][1][1:]] == [12.5, 3, 0.75, "0042"]
    tsv = _run(sheets.convert, src, "tsv").outputs[0]
    assert tsv.read_text(encoding="utf-8-sig").splitlines()[1:3] == ["Tea\t12.50", "Cake\t3.00"]
    rows = json.loads(_run(sheets.convert, src, "json").outputs[0].read_text(encoding="utf-8"))
    assert [row["price"] for row in rows] == [12.5, 3, 0.75, "0042"]  # not "12.50" next to 0.75


def test_utf16_csv_with_bom(tmp_path):
    from openpyxl import load_workbook

    src = tmp_path / "unicode.csv"
    src.write_bytes(b"\xff\xfe" + "Name,City\r\nJosé,Zürich\r\n".encode("utf-16-le"))
    assert sheets.read_delimited(src) == [["Name", "City"], ["José", "Zürich"]]
    xlsx = _run(sheets.convert, src, "xlsx").outputs[0]
    assert load_workbook(xlsx).active["B2"].value == "Zürich"


def test_xlsx_text_starting_with_equals_is_kept(tmp_path):
    from openpyxl import load_workbook

    src = tmp_path / "eq.csv"
    src.write_text("label\n==== Section A ====\n=> next\n", encoding="utf-8")
    ws = load_workbook(_run(sheets.convert, src, "xlsx").outputs[0]).active
    assert [(c.value, c.data_type) for c in ws["A"][1:]] == [("==== Section A ====", "s"), ("=> next", "s")]


def test_sheets_with_colliding_file_names_are_all_exported(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "A<B"
    wb.active.append(["x", 1])
    for name, value in (("A>B", 2), ("Sales", 3), ("Sales.", 4)):
        wb.create_sheet(name).append(["y", value])
    wb.save(tmp_path / "book.xlsx")
    folder = _run(sheets.convert, tmp_path / "book.xlsx", "csv").outputs[0]
    contents = sorted(p.read_text(encoding="utf-8-sig") for p in folder.iterdir())
    assert contents == ["x,1\n", "y,2\n", "y,3\n", "y,4\n"]


# -- data ------------------------------------------------------------------------

def test_xml_mixed_content_keeps_text(tmp_path):
    src = tmp_path / "m.xml"
    src.write_text('<doc><p>Hello <b>world</b> and goodbye</p><item id="1">Plain <i>x</i></item></doc>',
                   encoding="utf-8")
    assert data.load(src) == {"doc": {"p": {"b": "world", "#text": "Hello and goodbye"},
                                      "item": {"@id": "1", "i": "x", "#text": "Plain"}}}


# -- actions & integration -----------------------------------------------------------

def test_windows_terminal_gets_the_folder_through_cwd_only(tmp_path, monkeypatch):
    folder = tmp_path / "Rock;Pop O'Brien ‘x’"
    folder.mkdir()
    spawned: list[tuple[list[str], str | None]] = []
    monkeypatch.setattr(actions.sys, "platform", "win32")
    monkeypatch.setattr(actions.subprocess, "CREATE_NEW_CONSOLE", 0x10, raising=False)
    monkeypatch.setattr(actions, "_spawn", lambda cmd, cwd=None: spawned.append((cmd, cwd)) or True)
    monkeypatch.setattr(actions.subprocess, "Popen", lambda cmd, cwd=None, **kw: spawned.append((cmd, cwd)))
    for available in (("wt",), ("powershell",)):
        monkeypatch.setattr(actions.shutil, "which", lambda name, a=available: name if name in a else None)
        actions.open_terminal(folder)
    assert [cwd for _cmd, cwd in spawned] == [str(folder), str(folder)]
    assert all("Rock" not in arg for cmd, _cwd in spawned for arg in cmd)


def _parse_desktop_exec(value: str) -> list[str]:
    """Undo key-file escaping, %%, then the spec's double-quote quoting."""
    value = re.sub(r"\\(.)", lambda m: {"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(m.group(1), m.group(1)), value)
    value = value.replace("%%", "%")
    args = []
    for quoted, bare in re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', value):
        args.append(re.sub(r'\\(["`$\\])', r"\1", quoted) if quoted or not bare else bare)
    return args


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux desktop files")
def test_desktop_exec_survives_special_characters(tmp_path, monkeypatch):
    from rayonite import integration

    folder = tmp_path / "Apps 100% $HOME `x` \"q\" back\\slash it's"
    folder.mkdir()
    log = tmp_path / "ran.log"
    stub = folder / "Rayonite.AppImage"
    stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$0\" \"$@\" > '{log}'\n", encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("APPIMAGE", str(stub))
    entry = integration._desktop_entry("--background", autostart=True)
    exec_value = next(line[5:] for line in entry.splitlines() if line.startswith("Exec="))
    assert _parse_desktop_exec(exec_value)[-2:] == [str(stub), "--background"]
    if not shutil.which("gio"):
        return
    (tmp_path / "rayonite.desktop").write_text(entry, encoding="utf-8")
    subprocess.run(["gio", "launch", str(tmp_path / "rayonite.desktop")], check=True, capture_output=True, timeout=20)
    for _ in range(100):
        if log.exists() and log.read_text(encoding="utf-8").count("\n") >= 2:
            break
        time.sleep(0.05)
    assert log.read_text(encoding="utf-8").splitlines() == [str(stub), "--background"]
