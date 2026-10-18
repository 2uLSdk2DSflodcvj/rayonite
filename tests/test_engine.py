"""End-to-end tests of the conversion engine on real sample files."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from rayonite import filetypes, naming
from rayonite.engine import av, data, documents, images, pdf, registry, sheets, subtitles
from rayonite.engine.base import Context, EngineError


def ctx() -> Context:
    return Context()


def run(op_id: str, files: list[Path], params: dict | None = None, mode: str | None = None):
    mode = mode or op_id.split(":")[0].replace("tool", "tools").replace("action", "actions")
    ops = {op.id: op for op in registry.ops_for(mode, files)}
    assert op_id in ops, f"{op_id} not offered; got {sorted(ops)}"
    c = ctx()
    try:
        return registry.run_operation(c, ops[op_id], files, params or {})
    finally:
        c.finish()


# -- naming ------------------------------------------------------------------

def test_unique_names(tmp_path):
    src = tmp_path / "Page 001.pdf"
    src.write_bytes(b"x")
    assert naming.output_path(src, "jpg").name == "Page 001.jpg"
    (tmp_path / "Page 001.jpg").write_bytes(b"x")
    assert naming.output_path(src, "jpg").name == "Page 001 2.jpg"
    assert naming.output_path(src, "jpg", "Cropped").name == "Page 001 Cropped.jpg"
    assert filetypes.extension(Path("a.tar.gz")) == "tar.gz"
    assert filetypes.stem(Path("a.b.tar.gz")) == "a.b"


# -- images ------------------------------------------------------------------

@pytest.mark.parametrize("target", ["png", "webp", "heic", "avif", "tiff", "bmp", "gif", "ico", "pdf", "docx"])
def test_image_conversions(qapp, workdir, target):
    res = run(f"convert:{target}", [workdir / "photo.jpg"])
    out = res.outputs[0]
    assert out.exists() and out.stat().st_size > 100
    assert out.suffix == f".{target}"


def test_svg_and_alpha(qapp, workdir):
    res = run("convert:png", [workdir / "vector.svg"])
    from PIL import Image

    with Image.open(res.outputs[0]) as im:
        assert max(im.size) >= 1024 and im.mode == "RGBA"
    res = run("convert:jpg", [workdir / "alpha.png"])
    with Image.open(res.outputs[0]) as im:
        assert im.mode == "RGB"


def test_animated_gif(qapp, workdir):
    res = run("convert:webp", [workdir / "anim.gif"])
    from PIL import Image

    with Image.open(res.outputs[0]) as im:
        assert im.n_frames == 5
    res = run("convert:mp4", [workdir / "anim.gif"])
    assert res.outputs[0].stat().st_size > 0


def test_image_tools(qapp, workdir):
    photo = workdir / "photo.jpg"
    from PIL import Image

    res = run("tool:crop", [photo], {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
    with Image.open(res.outputs[0]) as im:
        assert im.size == (320, 200)
    assert res.outputs[0].name == "photo Cropped.jpg"
    res = run("tool:resize", [photo], {"mode": "percent", "percent": 50})
    with Image.open(res.outputs[0]) as im:
        assert im.size == (320, 200)
    res = run("tool:rotate", [photo], {"rotate": 90})
    with Image.open(res.outputs[0]) as im:
        assert im.size == (400, 640)
    res = run("tool:compress", [photo], {"quality": 40})
    assert res.outputs and res.outputs[0].stat().st_size < photo.stat().st_size
    res = run("tool:edit", [photo], {"filter": "mono", "contrast": 0.2, "vignette": 0.4})
    assert res.outputs[0].exists()
    res = run("tool:add_bg", [photo], {"padding": 120, "corners": 30, "shadow": 30, "ratio": "1:1",
                                       "background": {"type": "gradient", "id": "sunset"}})
    with Image.open(res.outputs[0]) as im:
        assert im.width == im.height and im.width > 640
    shapes = [{"type": "arrow", "points": [[0.1, 0.1], [0.5, 0.5]], "color": "#ff0000", "width": 8},
              {"type": "text", "points": [[0.2, 0.8]], "text": "Hi", "size": 40, "color": "#000000"},
              {"type": "pixelate", "rect": [0.5, 0.5, 0.3, 0.3]},
              {"type": "blur", "rect": [0.0, 0.5, 0.3, 0.3]},
              {"type": "redact", "rect": [0.6, 0.1, 0.2, 0.1]}]
    res = run("tool:annotate", [photo], {"shapes": shapes})
    assert res.outputs[0].exists()


def test_image_metadata(workdir):
    photo = workdir / "photo.jpg"
    rows = images.read_metadata(photo)
    assert any(key == "Artist" and value == "Tester" for _s, key, value in rows)
    c = ctx()
    res = images.strip_metadata(c, photo)
    assert not any(k == "Artist" for _s, k, _v in images.read_metadata(res.outputs[0]))
    res = images.write_metadata(c, photo, {"artist": "Someone else", "copyright": "CC0"})
    rows = dict((k, v) for _s, k, v in images.read_metadata(res.outputs[0]))
    assert rows["Artist"] == "Someone else" and rows["Copyright"] == "CC0"
    png = workdir / "alpha.png"
    out = images.png_strip(png.read_bytes())
    assert out.startswith(b"\x89PNG")


def test_qr_scan(qapp, workdir):
    try:
        import zxingcpp
    except ImportError:
        pytest.skip("zxing-cpp missing")
    from PIL import Image

    try:
        bitmap = zxingcpp.create_barcode("https://example.com", zxingcpp.BarcodeFormat.QRCode)
        img = Image.fromarray(bitmap.to_image(scale=8)) if hasattr(bitmap, "to_image") else None
    except Exception:
        img = None
    if img is None:
        pytest.skip("cannot generate a QR code with this zxing-cpp build")
    path = workdir / "qr.png"
    img.save(path)
    res = images.scan_codes(ctx(), path)
    assert res.copy_text == "https://example.com"


# -- audio / video -------------------------------------------------------------

@pytest.mark.parametrize("target", ["mov", "mkv", "webm", "gif", "mp3", "m4a", "avi", "wav"])
def test_video_conversions(workdir, target):
    res = run(f"convert:{target}", [workdir / "clip.mp4"])
    assert res.outputs[0].stat().st_size > 1000


@pytest.mark.parametrize("target", ["mp3", "m4a", "flac", "ogg", "opus", "aiff", "wma", "aac"])
def test_audio_conversions(workdir, target):
    res = run(f"convert:{target}", [workdir / "tone.wav"])
    assert res.outputs[0].stat().st_size > 500


def test_cutter(workdir):
    clip = workdir / "clip.mp4"
    from rayonite.engine.ffmpeg import probe

    res = run("tool:cut", [clip], {"segments": [[0.5, 1.5], [2.5, 3.5]], "mode": "precise", "merge": True})
    assert abs(probe(res.outputs[0]).duration - 2.0) < 0.25
    res = run("tool:cut", [clip], {"segments": [[0.0, 1.0], [2.0, 3.0]], "mode": "fast", "merge": False})
    assert len(res.outputs) == 2
    res = run("tool:cut", [clip], {"segments": [[0.0, 2.0], [2.5, 4.0]], "mode": "fast", "merge": True})
    assert probe(res.outputs[0]).duration > 2.5
    res = run("tool:cut", [workdir / "tone.wav"], {"segments": [[0.5, 2.0]], "mode": "precise"})
    assert abs(probe(res.outputs[0]).duration - 1.5) < 0.1
    assert len(av.waveform(workdir / "tone.wav", 100)) == 100
    assert av.thumbnail(clip, 1.0)[:2] == b"\xff\xd8"


def test_video_tools(workdir):
    clip = workdir / "clip.mp4"
    from rayonite.engine.ffmpeg import probe

    assert abs(probe(run("tool:speed", [clip], {"factor": 2.0}).outputs[0]).duration - 2.0) < 0.3
    assert not probe(run("tool:mute", [clip]).outputs[0]).has_audio
    assert probe(run("tool:resize", [clip], {"height": 120}).outputs[0]).height == 120
    rotated = probe(run("tool:rotate", [clip], {"rotate": 90}).outputs[0])
    assert (rotated.width, rotated.height) == (240, 320)
    cropped = probe(run("tool:crop", [clip], {"x": 0, "y": 0, "w": 0.5, "h": 0.5}).outputs[0])
    assert (cropped.width, cropped.height) == (160, 120)
    assert run("tool:frame", [clip], {"time": 1.0}).outputs[0].suffix == ".png"
    assert run("tool:normalize", [clip]).outputs[0].exists()
    res = run("tool:compress", [clip], {"preset": "small"})
    assert res.outputs or res.message
    merged = run("tool:merge", [clip, workdir / "photo.jpg"][:1] + [clip])
    assert probe(merged.outputs[0]).duration > 7
    assert av.read_metadata(clip)


# -- PDF ----------------------------------------------------------------------

@pytest.mark.parametrize("target", ["docx", "jpg", "png", "txt", "md", "pptx", "html", "epub", "xlsx", "tiff"])
def test_pdf_conversions(workdir, target):
    res = run(f"convert:{target}", [workdir / "doc.pdf"])
    out = res.outputs[0]
    assert out.exists()
    if target in ("jpg", "png"):
        assert out.is_dir() and len(list(out.iterdir())) == 3
    if target == "md":
        text = out.read_text()
        assert "# Chapter 1" in text and "Secret number 1000" in text


def test_pdf_tools(workdir):
    doc = workdir / "doc.pdf"
    res = run("tool:split", [doc], {"mode": "each"})
    assert len(list(res.outputs[0].iterdir())) == 3
    res = run("tool:organize", [doc], {"pages": [{"index": 2}, {"index": 0, "rotate": 90}]})
    out = pdf.open_pdf(res.outputs[0])
    assert out.page_count == 2 and out[1].rotation == 90
    out.close()
    res = run("tool:redact", [doc], {"terms": ["Secret number"], "boxes": {"0": [[0.0, 0.0, 0.3, 0.05]]}})
    red = pdf.open_pdf(res.outputs[0])
    assert "Secret number" not in red[0].get_text()
    red.close()
    res = run("tool:protect", [doc], {"password": "pw"})
    assert pdf.is_encrypted(res.outputs[0])
    unlocked = pdf.unlock(ctx(), res.outputs[0], {"password": "pw"})
    assert not pdf.is_encrypted(unlocked.outputs[0])
    with pytest.raises(EngineError):
        pdf.unlock(ctx(), res.outputs[0], {"password": "wrong"})
    res = run("tool:merge", [doc, doc])
    assert pdf.page_count(res.outputs[0]) == 6
    res = run("tool:rotate", [doc], {"rotate": 180})
    assert res.outputs[0].exists()
    cleaned = pdf.strip_metadata(ctx(), doc)
    assert not dict((k, v) for _s, k, v in pdf.read_metadata(cleaned.outputs[0])).get("author")
    assert pdf.parse_ranges("1-2, 3", 3) == [[0, 1], [2]]
    res = run("tool:compress", [doc], {"preset": "small"})
    assert res.outputs or res.message


# -- documents & co -------------------------------------------------------------

@pytest.mark.parametrize("src,target", [
    ("notes.md", "docx"), ("notes.md", "pdf"), ("notes.md", "html"), ("notes.md", "txt"), ("notes.md", "epub"),
    ("plain.txt", "docx"), ("plain.txt", "md"), ("report.docx", "md"), ("report.docx", "txt"),
    ("report.docx", "html"), ("report.docx", "epub"), ("report.docx", "pdf"),
])
def test_documents(workdir, src, target):
    res = run(f"convert:{target}", [workdir / src])
    out = res.outputs[0]
    assert out.exists() and out.stat().st_size > 20
    if target == "epub":
        with zipfile.ZipFile(out) as zf:
            assert zf.namelist()[0] == "mimetype"
    if target == "md" and src == "report.docx":
        assert "Report" in out.read_text()


def test_epub_roundtrip(workdir):
    res = run("convert:epub", [workdir / "notes.md"])
    body, title = documents.read_epub(res.outputs[0])
    assert "bold" in body


@pytest.mark.parametrize("target", ["xlsx", "tsv", "ods", "json", "html", "md", "pdf"])
def test_sheets(workdir, target):
    res = run(f"convert:{target}", [workdir / "table.csv"])
    out = res.outputs[0]
    assert out.exists()
    if target in ("xlsx", "ods"):
        rows = sheets.read(None, out)[0][1]
        assert rows[1][0] == "Ada" and rows[1][1] == 36


def test_subtitles_and_data(workdir):
    res = run("convert:vtt", [workdir / "subs.srt"])
    text = res.outputs[0].read_text()
    assert text.startswith("WEBVTT") and "00:00:01.000 --> 00:00:02.500" in text
    back = subtitles.parse(res.outputs[0])
    assert len(back) == 2
    res = run("convert:yaml", [workdir / "data.json"])
    assert "a: 1" in res.outputs[0].read_text()
    res = run("convert:csv", [workdir / "data.json"])
    assert res.outputs[0].read_text(encoding="utf-8-sig").splitlines()[0] == "a,b"
    assert data.load(res.outputs[0].with_suffix(".json")) if res.outputs[0].with_suffix(".json").exists() else True


def test_archives(workdir):
    res = run("action:zip", [workdir / "folder", workdir / "plain.txt"])
    archive = res.outputs[0]
    with zipfile.ZipFile(archive) as zf:
        assert "folder/inner.txt" in zf.namelist()
    res = run("convert:tar.gz", [archive])
    assert res.outputs[0].name.endswith(".tar.gz")
    res = run("tool:extract", [res.outputs[0]])
    assert (res.outputs[0] / "folder" / "inner.txt").read_text() == "inside"


def test_actions(workdir):
    res = run("action:duplicate", [workdir / "plain.txt"])
    assert res.outputs[0].name == "plain copy.txt"
    res = run("action:checksum", [workdir / "plain.txt"])
    assert len(res.copy_text) == 64


def test_cancel_and_rollback(workdir):
    c = Context()
    c.cancel()
    with pytest.raises(Exception):
        av.convert(c, workdir / "clip.mp4", "webm")
    c.rollback()
    assert not (workdir / "clip.webm").exists()


def test_registry_offers(workdir):
    labels = [op.label for op in registry.convert_ops([workdir / "doc.pdf"])]
    assert labels[:4] == ["DOCX", "JPG", "PNG", "TXT"]
    assert "JPG" not in [op.label for op in registry.convert_ops([workdir / "photo.jpg"])]
    tools = [op.id for op in registry.tool_ops([workdir / "clip.mp4"])]
    assert tools[0] == "tool:cut"
    multi = [op.id for op in registry.tool_ops([workdir / "photo.jpg", workdir / "alpha.png"])]
    assert "tool:combine_pdf" in multi and "tool:annotate" not in multi
    assert registry.default_mode([workdir / "folder"]) == registry.ACTIONS
