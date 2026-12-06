"""Regression tests for image review findings."""

from __future__ import annotations

import struct
import zlib

import pytest
from PIL import Image, ImageDraw, ImageOps, ImageSequence

from rayonite.config import settings
from rayonite.engine import images
from rayonite.engine.base import Context

XMP = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
       b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
       b' exif:GPSLatitude="48,51.4N" xmp:Rating="4"><exif:GPSLongitude>2,21.05E</exif:GPSLongitude>'
       b'</rdf:Description></rdf:RDF></x:xmpmeta>')


def _run(fn, *args):
    ctx = Context()
    try:
        return fn(ctx, *args)
    finally:
        ctx.finish()


def _exif(orientation=None):
    exif = Image.Exif()
    exif[0x013B] = "Alice"
    if orientation:
        exif[0x0112] = orientation
    exif.get_ifd(0x8825).update({1: "N", 2: (48.0, 51.0, 24.0), 3: "E", 4: (2.0, 21.0, 3.0)})
    exif.get_ifd(0x8769).update({0x9003: "2024:01:02 03:04:05"})
    return exif.tobytes()


def _photo(path, orientation=None, **kwargs):
    im = Image.new("RGB", (200, 100), (255, 0, 0))
    ImageDraw.Draw(im).rectangle((0, 0, 50, 100), fill=(0, 0, 255))
    im.save(path, exif=_exif(orientation), **kwargs)
    return path


def _displayed(path):
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).size


def _gps(path):
    with Image.open(path) as im:
        return dict(im.getexif().get_ifd(0x8825))


def _frames(path):
    with Image.open(path) as im:
        out = []
        for frame in ImageSequence.Iterator(im):
            frame.load()
            out.append((frame.info.get("duration"), frame.convert("RGBA").getpixel((0, 0))))
        return out, im.info.get("loop")


def _anim_gif(path):
    frames = []
    for i in range(4):
        f = Image.new("P", (80, 60), 0)
        f.putpalette([0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255] + [0] * 756)
        ImageDraw.Draw(f).rectangle((i * 10, 10, i * 10 + 30, 40), fill=1 + i % 3)
        frames.append(f)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=[100, 200, 300, 400], transparency=0,
                   disposal=2)
    return path


def _tiff_pages(path):
    pages = [Image.new("RGB", (120, 90), c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))]
    pages[0].save(path, save_all=True, append_images=pages[1:], compression="tiff_lzw")
    return path


def _palette_png(path, fmt="PNG"):
    im = Image.new("P", (40, 40), 0)
    im.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
    ImageDraw.Draw(im).rectangle((10, 10, 30, 30), fill=1)
    im.save(path, fmt, transparency=0)
    return path


def _gif_tables(path):
    """(transparent index, colour table size) of each frame, read from the file itself."""
    data = path.read_bytes()
    table = 2 << (data[10] & 7) if data[10] & 0x80 else 0
    pos, tidx, out = 13 + 3 * table, None, []
    while data[pos] != 0x3B:
        if data[pos] == 0x21:
            if data[pos + 1] == 0xF9 and data[pos + 3] & 1:
                tidx = data[pos + 6]
            pos += 2
        else:
            local = 2 << (data[pos + 9] & 7) if data[pos + 9] & 0x80 else 0
            out.append((tidx, local or table))
            pos, tidx = pos + 11 + 3 * local, None
        while data[pos]:
            pos += data[pos] + 1
        pos += 1
    return out


def test_heic_outputs_drop_location(tmp_path):
    images.ensure_plugins()
    src = tmp_path / "p.heic"
    _photo(src, xmp=XMP, quality=80)
    out = _run(images.strip_metadata, src).outputs[0]
    with Image.open(out) as im:
        assert not im.getexif() and not im.info.get("xmp")
    out = _run(images.strip_metadata, src, {"only_gps": True}).outputs[0]
    with Image.open(out) as im:
        assert im.getexif().get(0x013B) == "Alice" and not _gps(out) and not im.info.get("xmp")
    jpg = _photo(tmp_path / "p.jpg", xmp=XMP)
    settings().set("keep_metadata", False)
    out = _run(images.convert, jpg, "heic").outputs[0]
    with Image.open(out) as im:
        assert not im.getexif() and not im.info.get("xmp")
    (tmp_path / "c.heic").write_bytes(images.compress_bytes(src, {"quality": 60, "strip_metadata": True})[0])
    with Image.open(tmp_path / "c.heic") as im:
        assert not im.getexif() and not im.info.get("xmp")


def test_jpeg_metadata_tools(tmp_path):
    src = _photo(tmp_path / "o6.jpg", orientation=6, xmp=XMP, quality=95)
    upright = _displayed(src)
    assert upright == (100, 200)
    fields = {"copyright": "© 2026 Jérôme", "artist": "Jérôme Müller", "description": "Été à Paris"}
    out = _run(images.write_metadata, src, fields).outputs[0]
    assert b"Exif\x00\x00Exif" not in out.read_bytes()
    assert _displayed(out) == upright
    rows = {k: v for _s, k, v in images.read_metadata(out)}
    assert (rows["Copyright"], rows["Artist"], rows["ImageDescription"]) == tuple(fields.values())
    assert rows["DateTimeOriginal"] == "2024:01:02 03:04:05"

    out = _run(images.strip_metadata, src, {"only_gps": True}).outputs[0]
    data = out.read_bytes()
    assert b"Exif\x00\x00Exif" not in data and b"GPSL" not in data and b'xmp:Rating="4"' in data
    assert not _gps(out) and _displayed(out) == upright

    out = _run(images.strip_metadata, src).outputs[0]
    with Image.open(out) as im:
        assert dict(im.getexif()) == {0x0112: 6} and "xmp" not in im.info
    assert _displayed(out) == upright


@pytest.mark.parametrize("ext", ["png", "webp"])
def test_lossless_strip_keeps_orientation(tmp_path, ext):
    src = _photo(tmp_path / f"o6.{ext}", orientation=6)
    out = _run(images.strip_metadata, src).outputs[0]
    with Image.open(out) as im:
        assert dict(im.getexif()) == {0x0112: 6}
    assert _displayed(out) == (100, 200)


def test_tiff_from_camera_photo(tmp_path):
    src = _photo(tmp_path / "p.jpg")
    out = _run(images.convert, src, "tiff").outputs[0]
    with Image.open(out) as im:
        assert im.size == (200, 100) and im.getexif().get(0x013B) == "Alice"


def test_tiff_ignores_layout_tags_in_exif(tmp_path):
    exif = Image.Exif()
    # An Android portrait photo: its size before rotation, and stale layout tags from an editor.
    exif.update({0x0100: 200, 0x0101: 100, 0x0112: 6, 0x0106: 6, 0x0115: 3, 0x011C: 2, 0x013B: "Alice"})
    for mode, colour in (("RGB", (200, 30, 30)), ("L", (90, 90, 90))):
        src = tmp_path / f"{mode}.jpg"
        Image.new("RGB", (200, 100), colour).convert(mode).save(src, exif=exif.tobytes(), quality=95)
        with Image.open(_run(images.convert, src, "tiff").outputs[0]) as im:
            im.load()
            assert (im.size, im.mode, im.getexif().get(0x013B)) == ((100, 200), mode, "Alice")
            assert max(abs(a - b) for a, b in zip(im.convert("RGB").getpixel((5, 5)), colour)) < 8


def test_pdf_jpeg_without_metadata(tmp_path):
    import pymupdf

    src = _photo(tmp_path / "p.jpg", xmp=XMP)
    settings().set("keep_metadata", False)
    out = _run(images.convert, src, "pdf").outputs[0]
    doc = pymupdf.open(str(out))
    data = doc.extract_image(doc[0].get_images()[0][0])["image"]
    doc.close()
    assert data[:2] == b"\xff\xd8" and b"Exif" not in data and b"GPS" not in data


def test_multipage_tiff_to_pdf_and_docx(tmp_path):
    import docx
    import pymupdf

    src = _tiff_pages(tmp_path / "m.tiff")
    doc = pymupdf.open(str(_run(images.convert, src, "pdf").outputs[0]))
    assert doc.page_count == 3
    doc.close()
    assert len(docx.Document(str(_run(images.convert, src, "docx").outputs[0])).inline_shapes) == 3


def test_tools_keep_every_frame(qapp, tmp_path):
    gif = _anim_gif(tmp_path / "a.gif")
    tiff = _tiff_pages(tmp_path / "m.tiff")
    for fn, params in [(images.crop, {"x": 0, "y": 0, "w": 0.5, "h": 1}), (images.rotate, {"rotate": 90}),
                       (images.resize, {"mode": "percent", "percent": 50}),
                       (images.edit, {"filter": "vivid"}), (images.annotate, {"shapes": []}),
                       (images.write_metadata, {"artist": "Bob"}), (images.strip_metadata, {})]:
        out = _run(fn, gif, params).outputs[0]
        frames, loop = _frames(out)
        assert [d for d, _px in frames] == [100, 200, 300, 400] and loop is None
        assert frames[0][1][3] == 0  # still transparent
        with Image.open(_run(fn, tiff, params).outputs[0]) as im:
            assert im.n_frames == 3
    data, ext = images.compress_bytes(gif, {"quality": 40})
    (tmp_path / "c.gif").write_bytes(data)
    assert ext == "gif" and len(_frames(tmp_path / "c.gif")[0]) == 4
    data, ext = images.compress_bytes(gif, {"quality": 75, "format": "webp"})
    (tmp_path / "c.webp").write_bytes(data)
    assert ext == "webp" and len(_frames(tmp_path / "c.webp")[0]) == 4


def test_gif_compress_keeps_transparency(tmp_path):
    src = _palette_png(tmp_path / "t.gif", "GIF")
    data, ext = images.compress_bytes(src, {"quality": 50})
    (tmp_path / "c.gif").write_bytes(data)
    with Image.open(tmp_path / "c.gif") as im:
        assert im.convert("RGBA").getpixel((0, 0))[3] == 0


def test_gif_transparent_index_inside_colour_table(tmp_path):
    gif = _anim_gif(tmp_path / "a.gif")
    outs = [_run(images.strip_metadata, gif).outputs[0]]
    outs.append(_run(images.convert, _run(images.convert, gif, "webp").outputs[0], "gif").outputs[0])
    logo = Image.new("P", (600, 600), 0)  # from 512x512 on, Pillow no longer trims the palette itself
    logo.putpalette([255, 0, 0, 0, 120, 255, 255, 200, 0] + [0] * 759)
    ImageDraw.Draw(logo).ellipse((100, 100, 500, 500), fill=1)
    logo.save(tmp_path / "logo.gif", transparency=0)
    outs.append(tmp_path / "c.gif")
    outs[-1].write_bytes(images.compress_bytes(tmp_path / "logo.gif", {"quality": 60})[0])
    for out in outs:
        tables = _gif_tables(out)
        assert any(t is not None for t, _n in tables)
        assert all(t is None or t < n for t, n in tables), out.name


def test_truncated_animation_keeps_readable_frames(tmp_path):
    src = tmp_path / "t.gif"
    src.write_bytes(_anim_gif(tmp_path / "a.gif").read_bytes()[:-10])  # the last frame is cut short
    for fn, params in [(images.crop, {"x": 0, "y": 0, "w": 0.5, "h": 1}), (images.edit, {"filter": "vivid"}),
                       (images.strip_metadata, {})]:
        assert [d for d, _px in _frames(_run(fn, src, params).outputs[0])[0]] == [100, 200, 300]
    assert len(_frames(_run(images.convert, src, "webp").outputs[0])[0]) == 3
    (tmp_path / "c.gif").write_bytes(images.compress_bytes(src, {"quality": 60})[0])
    assert len(_frames(tmp_path / "c.gif")[0]) == 3


def test_tools_hold_few_frames(tmp_path, monkeypatch):
    import weakref

    src = tmp_path / "long.gif"
    # Clearly different frames: a lossy WebP encoder merges near-identical consecutive ones.
    frames = [Image.new("RGB", (64, 48), (i * 53 % 256, i * 101 % 256, i * 197 % 256)) for i in range(30)]
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50, loop=0)
    live, peak = [0], [0]  # decoded frames still alive (Pillow images cannot go in a WeakSet)
    iter_frames = images.iter_frames

    def gone():
        live[0] -= 1

    def counting(*args, **kwargs):
        for im in iter_frames(*args, **kwargs):
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            weakref.finalize(im, gone)
            yield im

    monkeypatch.setattr(images, "iter_frames", counting)
    for fn, params in [(images.crop, {"x": 0, "y": 0, "w": 0.5, "h": 1}), (images.edit, {"filter": "vivid"}),
                       (images.strip_metadata, {})]:
        peak[0] = 0
        assert len(_frames(_run(fn, src, params).outputs[0])[0]) == 30 and peak[0] <= 3
    for params in ({"quality": 60}, {"quality": 60, "format": "webp"}, {"quality": 60, "format": "webp", "max_side": 32}):
        peak[0] = 0
        (tmp_path / "c").write_bytes(images.compress_bytes(src, params)[0])
        # Pillow's WebP writer takes a list: resized frames are all held, at their smaller size.
        assert len(_frames(tmp_path / "c")[0]) == 30 and (peak[0] <= 3 or "max_side" in params)


def test_out_of_memory_is_not_a_truncated_file(tmp_path, monkeypatch):
    from PIL import GifImagePlugin

    seek = GifImagePlugin.GifImageFile.seek

    def failing_seek(self, frame):
        if frame == 2:
            raise MemoryError
        seek(self, frame)

    gif = _anim_gif(tmp_path / "a.gif")
    monkeypatch.setattr(GifImagePlugin.GifImageFile, "seek", failing_seek)
    with pytest.raises(MemoryError):
        _run(images.crop, gif, {"x": 0, "y": 0, "w": 0.5, "h": 1})


def test_animation_convert_streams_frames(tmp_path, monkeypatch):
    def load_frames(*_args):
        raise AssertionError("every frame held in memory")

    gif = _anim_gif(tmp_path / "a.gif")
    monkeypatch.setattr(images, "load_frames", load_frames)
    webp = _run(images.convert, gif, "webp").outputs[0]
    out = _run(images.convert, webp, "gif").outputs[0]
    for path in (webp, out):
        frames, _loop = _frames(path)
        assert [d for d, _px in frames] == [100, 200, 300, 400] and all(px[3] == 0 for _d, px in frames)


def test_compress_tiff_pages_to_webp(tmp_path):
    src = tmp_path / "scan.tiff"
    pages = [Image.new("RGB", (240, 340), (250, 250, 250)), Image.new("RGB", (120, 200), (200, 200, 250))]
    pages[0].save(src, save_all=True, append_images=pages[1:], compression="tiff_lzw")
    params = {"quality": 75, "format": "webp"}
    data, ext = images.compress_bytes(src, params)
    (tmp_path / "c.webp").write_bytes(data)
    with Image.open(tmp_path / "c.webp") as im:
        assert ext == "webp" and not getattr(im, "is_animated", False) and im.size == (240, 340)
    assert images.estimate_size(src, params) == len(data)


def test_estimate_size_of_long_animation(tmp_path):
    src = tmp_path / "long.gif"
    frames = []
    for i in range(30):
        frame = Image.new("RGB", (160, 120), (20, 40, 60))
        ImageDraw.Draw(frame).ellipse((i * 4, 30, i * 4 + 40, 70), fill=(255, 150 + i * 3, 0))
        frames.append(frame)
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50, loop=0)
    for params in ({"quality": 75}, {"quality": 75, "format": "webp"}):
        real = len(images.compress_bytes(src, params)[0])
        assert 0.8 < images.estimate_size(src, params) / real < 1.25
    (tmp_path / "s.gif").write_bytes(images.compress_bytes(src, {"quality": 75}, max_frames=8)[0])
    assert len(_frames(tmp_path / "s.gif")[0]) == 8


def test_animated_webp_timing_loop_and_alpha(tmp_path):
    out = _run(images.convert, _anim_gif(tmp_path / "a.gif"), "webp").outputs[0]
    frames, loop = _frames(out)
    assert [d for d, _px in frames] == [100, 200, 300, 400]
    assert loop == 1  # the GIF has no loop count: it plays once
    assert all(px[3] == 0 for _d, px in frames)
    out = _run(images.convert, out, "gif").outputs[0]
    assert _frames(out)[1] == 1


@pytest.mark.parametrize("fmt", ["PNG", "GIF"])
def test_palette_transparency_kept(tmp_path, fmt):
    src = _palette_png(tmp_path / f"t.{fmt.lower()}", fmt)
    for out in (_run(images.edit, src, {"filter": "vivid"}).outputs[0], _run(images.convert, src, "tiff").outputs[0]):
        with Image.open(out) as im:
            assert im.convert("RGBA").getpixel((0, 0))[3] == 0


def test_16bit_and_float_images(qapp, tmp_path):
    import numpy as np

    from rayonite import render

    gray16 = tmp_path / "g16.png"
    Image.fromarray(np.tile(np.linspace(0, 65535, 256), (16, 1)).astype(np.uint16)).save(gray16)
    assert 120 < render.pil_to_qimage(images.load(gray16)).pixelColor(128, 8).red() < 136
    with Image.open(_run(images.annotate, gray16, {"shapes": [], "redact": True}).outputs[0]) as im:
        assert 120 < im.convert("L").getpixel((128, 8)) < 136
    for top in (1.0, 1.05, 4.0):  # normalised, normalised with overshoot, HDR
        flt = tmp_path / f"f{top}.tif"
        Image.fromarray(np.tile(np.linspace(0, top, 64, dtype=np.float32), (8, 1))).save(flt)
        with Image.open(_run(images.convert, flt, "png").outputs[0]) as im:
            assert im.convert("L").getextrema() == (0, 255)


def test_utf8_text_survives_tiff_and_conversion(tmp_path):
    fields = {"copyright": "© 2026 Jérôme", "artist": "Jérôme Müller", "description": "Été à Paris"}
    tif, jpg = tmp_path / "s.tiff", tmp_path / "s.jpg"
    for path in (tif, jpg):
        Image.new("RGB", (40, 30), (10, 200, 30)).save(path)
    edited = _run(images.write_metadata, jpg, fields).outputs[0]
    outs = [_run(images.write_metadata, tif, fields).outputs[0], _run(images.strip_metadata, edited, {"only_gps": True}).outputs[0]]
    outs += [_run(images.convert, edited, target).outputs[0] for target in ("tiff", "png", "webp")]
    for out in outs:
        rows = {k: v for _s, k, v in images.read_metadata(out)}
        assert (rows["Copyright"], rows["Artist"], rows["ImageDescription"]) == tuple(fields.values()), out.name


def test_annotate_marks_only_the_first_tiff_page(qapp, tmp_path):
    src = _tiff_pages(tmp_path / "m.tiff")
    shape = {"type": "rect", "rect": [0.1, 0.1, 0.4, 0.2], "color": "#ffffff", "width": 6, "fill": True}
    box = {"type": "redact", "rect": [0.1, 0.1, 0.4, 0.2], "color": "#000000", "width": 6}
    for params in ({"shapes": [shape]}, {"shapes": [box], "redact": True}):
        result = _run(images.annotate, src, params)
        with Image.open(result.outputs[0]) as im:
            pixels = [frame.convert("RGB").getpixel((30, 15)) for frame in ImageSequence.Iterator(im)]
        assert pixels[0] != (255, 0, 0) and pixels[1:] == [(0, 255, 0), (0, 0, 255)]
    assert result.message  # the redaction says that the other pages are unchanged


def test_cmyk_profile_not_kept_on_rgb(tmp_path):
    from PIL import ImageCms

    icc = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    icc[16:20] = b"CMYK"
    src = tmp_path / "c.jpg"
    Image.new("CMYK", (30, 20), (0, 255, 255, 0)).save(src, icc_profile=bytes(icc))
    for target in ("png", "webp", "heic"):
        with Image.open(_run(images.convert, src, target).outputs[0]) as im:
            assert im.mode in ("RGB", "RGBA") and not im.info.get("icc_profile")
    with Image.open(_run(images.convert, src, "tiff").outputs[0]) as im:
        assert im.mode == "CMYK" and im.info["icc_profile"][16:20] == b"CMYK"


def test_tiny_icon(tmp_path):
    src = tmp_path / "tiny.png"
    Image.new("RGBA", (10, 10), (0, 128, 255, 255)).save(src)
    with Image.open(_run(images.convert, src, "ico").outputs[0]) as im:
        assert im.size == (10, 10)


def test_background_image_orientation(qapp, tmp_path):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter

    from rayonite import render

    path = str(_photo(tmp_path / "o6.jpg", orientation=6))
    canvas = QImage(100, 200, QImage.Format.Format_ARGB32)
    painter = QPainter(canvas)
    cache: dict = {}
    render.paint_background(painter, QRectF(0, 0, 100, 200), {"type": "image", "path": path}, cache)
    painter.end()
    assert cache[path].size().toTuple() == (100, 200)


def test_sharpness_matches_preview_at_full_size():
    import numpy as np

    big = Image.new("RGB", (2000, 1500), (200, 180, 160))
    draw = ImageDraw.Draw(big)
    for x in range(0, 2000, 80):
        draw.rectangle((x, 0, x + 30, 1500), fill=(30, 60, 90))
    small = big.resize((1000, 750), Image.Resampling.LANCZOS)
    base = np.asarray(small, dtype=np.float32)
    for s in (-1.0, 1.0):
        preview = np.abs(np.asarray(images.adjust(small, {"sharpness": s}), dtype=np.float32) - base).mean()
        full = images.adjust(big, {"sharpness": s}).resize((1000, 750), Image.Resampling.LANCZOS)
        export = np.abs(np.asarray(full, dtype=np.float32) - base).mean()
        assert 0.7 < export / preview < 1.4


def test_large_image_opens(tmp_path):
    src = tmp_path / "pano.png"
    Image.new("L", (1, 1)).save(src)
    data = bytearray(src.read_bytes())
    ihdr = struct.pack(">II", 20000, 10000) + data[24:29]  # a 200 MP header, beyond Pillow's default limit
    data[16:33] = ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    src.write_bytes(bytes(data))
    images.ensure_plugins()
    with Image.open(src) as im:
        assert im.size == (20000, 10000)
