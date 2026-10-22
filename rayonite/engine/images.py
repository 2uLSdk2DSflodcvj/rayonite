"""Image conversion and image tools (Pillow + pillow-heif, SVG through Qt)."""

from __future__ import annotations

import io
import itertools
import re
import shutil
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from rayonite import filetypes
from rayonite.config import settings
from rayonite.engine.base import Context, EngineError, Result, run_process
from rayonite.i18n import _

TARGETS = ["jpg", "png", "webp", "heic", "avif", "pdf", "tiff", "bmp", "gif", "ico", "docx"]
ANIMATED_TARGETS = {"gif", "webp"}
VIDEO_TARGETS_FOR_GIF = ["mp4", "webm"]
ESTIMATE_FRAMES = 8

_plugins_ready = False


def ensure_plugins() -> None:
    global _plugins_ready
    if _plugins_ready:
        return
    from PIL import Image

    # Large panoramas and scans are normal here; still refuse anything over a gigapixel.
    Image.MAX_IMAGE_PIXELS = 500_000_000
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:
        pass
    _plugins_ready = True


def tesseract_exe() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
                      Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe")):
        if candidate.is_file():
            return str(candidate)
    return None


# ---------------------------------------------------------------------------
# Loading / saving
# ---------------------------------------------------------------------------

def load(path: Path, *, first_frame: bool = True):
    """Open an image with orientation applied. SVG is rasterised through Qt."""
    from PIL import Image, ImageOps

    ensure_plugins()
    ext = filetypes.extension(path)
    if ext in ("svg", "svgz"):
        return load_svg(path)
    try:
        im = Image.open(path)
    except Exception as exc:
        raise EngineError(_("Could not open this image.") + f"\n{exc}")
    if first_frame and getattr(im, "n_frames", 1) > 1:
        im.seek(0)
    if getattr(im, "n_frames", 1) == 1 or first_frame:
        try:
            im = ImageOps.exif_transpose(im)
        except Exception:
            im.load()
    return im


def load_svg(path: Path, min_side: int | None = None):
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        raise EngineError(_("This SVG file could not be read."))
    size = renderer.defaultSize()
    w, h = max(1, size.width() or 512), max(1, size.height() or 512)
    min_side = min_side or int(settings().get("svg_min_size") or 1024)
    scale = max(1.0, min_side / max(w, h))
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter)
    painter.end()
    buf = bytes(image.constBits())
    return Image.frombuffer("RGBA", (width, height), buf, "raw", "RGBA", image.bytesPerLine(), 1).copy()


def has_alpha(im) -> bool:
    if im.mode in ("RGBA", "LA", "PA", "RGBa"):
        return im.getchannel("A").getextrema()[0] < 255
    return im.mode == "P" and "transparency" in im.info


def flatten(im, background=(255, 255, 255)):
    from PIL import Image

    im = _to_8bit(im)
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        base = Image.new("RGB", rgba.size, background)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    if im.mode not in ("RGB", "L", "CMYK"):
        return im.convert("RGB")
    return im


def _to_8bit(im):
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        return im.point(lambda v: v * (1 / 256)).convert("L")
    if im.mode == "F":
        lo, hi = im.getextrema()
        if 0 <= lo and hi <= 1.5:
            # Normalised data; convert() clips the overshoot left by resampling or sharpening.
            im = im.point(lambda v: v * 255)
        elif (lo < 0 or hi < 16 or hi > 255) and hi > lo:
            # HDR or measurements: stretch to the full range. Only 0..255 data is taken as is.
            scale = 255 / (hi - lo)
            im = im.point(lambda v: v * scale - lo * scale)
        return im.convert("L")
    return im


def _rgb_or_rgba(im):
    im = _to_8bit(im)
    if im.mode == "CMYK":
        return im.convert("RGB")
    if has_alpha(im) or im.mode in ("RGBA", "LA", "PA"):
        return im.convert("RGBA")
    if im.mode != "RGB":
        return im.convert("RGB")
    return im


def metadata_kwargs(im, keep: bool | None = None) -> dict:
    keep = settings().get("keep_metadata") if keep is None else keep
    kwargs = {}
    icc = im.info.get("icc_profile")
    if icc:
        kwargs["icc_profile"] = icc
    if keep:
        try:
            exif = im.getexif()
            if exif:
                exif.pop(0x0112, None)  # orientation already applied
                kwargs["exif"] = _keep_text(exif).tobytes()
        except Exception:
            pass
    return kwargs


def _keep_text(exif):
    """Pillow reads EXIF text as Latin-1 and writes it back as ASCII: restore the stored bytes (often UTF-8)."""
    for tag, value in list(exif.items()):
        if isinstance(value, str) and not value.isascii():
            exif[tag] = value.encode("latin-1", "replace")
    return exif


def _fit_profile(meta: dict, out) -> dict:
    """Drop an ICC profile whose colour space no longer matches the pixels (a CMYK profile on RGB output)."""
    icc = meta.get("icc_profile")
    space = b"CMYK" if out.mode == "CMYK" else b"GRAY" if out.mode in ("1", "L", "LA", "I;16", "I;16B") else b"RGB "
    if icc and icc[16:20] != space:
        return {**meta, "icc_profile": None}  # not left out: most writers fall back to im.info
    return meta


def _tiff_ready(im):
    out = _to_8bit(im)
    # TIFF palettes cannot carry transparency.
    if out.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "CMYK") or (out.mode == "P" and has_alpha(out)):
        out = out.convert("RGBA" if has_alpha(out) else "RGB")
    return out


# TIFF tags that describe how the pixels are stored (size, samples, strips, tiles, YCbCr, ICC profile).
_TIFF_LAYOUT_TAGS = (*range(0x00FE, 0x0104), *range(0x0106, 0x010B), 0x0111, *range(0x0115, 0x011A), 0x011C,
                     *range(0x0120, 0x0126), 0x012D, 0x013D, *range(0x0140, 0x0146), 0x014A,
                     *range(0x014C, 0x014F), 0x0150, *range(0x0152, 0x0157), 0x015B, *range(0x0200, 0x0215),
                     0x8773)


def _tiff_meta(meta: dict, out) -> dict:
    meta = _fit_profile(meta, out)
    if "exif" in meta:
        from PIL import Image

        # libtiff cannot write the Exif/GPS/Interop sub-IFDs and fails the whole save on them. Pillow lets
        # layout tags override its own, and phone photos carry their size before rotation.
        exif = Image.Exif()
        exif.load(meta["exif"])
        for tag in (0x8769, 0x8825, 0xA005, *_TIFF_LAYOUT_TAGS):
            exif.pop(tag, None)
        meta = {**meta, "exif": _keep_text(exif)}  # not bytes, which Pillow would decode again
    return meta


def _gif_palette(im, colors: int = 256):
    """Quantize for GIF; transparent pixels get a palette entry of their own, after the colours."""
    from PIL import Image

    im = _to_8bit(im)
    if not has_alpha(im):
        pal = im.convert("RGB").quantize(colors=colors, method=Image.Quantize.MEDIANCUT,
                                         dither=Image.Dither.FLOYDSTEINBERG)
        pal.info = {}
        return pal
    rgba = im.convert("RGBA")
    pal = rgba.convert("RGB").quantize(colors=colors - 1, method=Image.Quantize.MEDIANCUT,
                                       dither=Image.Dither.FLOYDSTEINBERG)
    # The palette holds only the colours found, and the transparent index must lie inside the colour table.
    entries = pal.getpalette()
    index = len(entries) // 3
    pal.putpalette(entries + [0, 0, 0])
    pal.paste(index, mask=rgba.getchannel("A").point(lambda a: 255 if a < 128 else 0))
    pal.info = {"transparency": index}
    return pal


def save(im, path: Path, fmt: str, *, quality: int | None = None, keep_metadata: bool | None = None,
         extra: dict | None = None) -> None:
    from PIL import Image

    ensure_plugins()
    s = settings()
    fmt = fmt.lower().lstrip(".")
    meta = metadata_kwargs(im, keep_metadata)
    extra = extra or {}
    if fmt in ("jpg", "jpeg", "jfif"):
        q = quality or int(s.get("jpg_quality"))
        out = flatten(im)
        out.save(path, "JPEG", quality=q, optimize=True, progressive=True,
                 subsampling=0 if q >= 90 else 2, **_fit_profile(meta, out), **extra)
    elif fmt == "png":
        out = _to_8bit(im) if im.mode not in ("I;16", "I;16B") else im
        if out.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16", "I;16B"):
            out = _rgb_or_rgba(out)
        out.save(path, "PNG", compress_level=6, **_fit_profile(meta, out), **extra)
    elif fmt == "webp":
        q = quality or int(s.get("webp_quality"))
        out = _rgb_or_rgba(im)
        out.save(path, "WEBP", quality=q, method=4, **_fit_profile(meta, out), **extra)
    elif fmt in ("heic", "heif"):
        q = quality or int(s.get("heic_quality"))
        out = _rgb_or_rgba(im)
        # pillow_heif falls back to the EXIF/XMP in im.info unless they are given explicitly.
        out.save(path, "HEIF", quality=q, exif=meta.get("exif"), xmp=None, metadata=[],
                 icc_profile=_fit_profile(meta, out).get("icc_profile"), **extra)
    elif fmt == "avif":
        q = quality or int(s.get("avif_quality"))
        out = _rgb_or_rgba(im)
        out.save(path, "AVIF", quality=q, **_fit_profile(meta, out), **extra)
    elif fmt in ("tif", "tiff"):
        out = _tiff_ready(im)
        out.save(path, "TIFF", compression="tiff_lzw", **_tiff_meta(meta, out), **extra)
    elif fmt == "bmp":
        flatten(im).convert("RGB").save(path, "BMP")
    elif fmt == "gif":
        _gif_palette(im).save(path, "GIF", optimize=True)
    elif fmt == "ico":
        rgba = _rgb_or_rgba(im).convert("RGBA")
        side = max(rgba.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(rgba, ((side - rgba.width) // 2, (side - rgba.height) // 2))
        sizes = [(n, n) for n in (16, 24, 32, 48, 64, 128, 256) if n <= side] or [(side, side)]
        if side > 256:
            square = square.resize((256, 256), Image.Resampling.LANCZOS)
        square.save(path, "ICO", sizes=sizes)
    else:
        raise EngineError(_("Unsupported image format: {fmt}").format(fmt=fmt.upper()))


def encode(im, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    save(im, buf, fmt, **kwargs)  # type: ignore[arg-type]
    return buf.getvalue()


@dataclass
class Frames:
    """The frames of an animation or the pages of a TIFF; a single image when `path` is None.

    Only the first frame is held: the others are read from `path` again, one at a time, when saved, as a
    long screen recording does not fit in memory."""

    first: object
    path: Path | None = None
    limit: int | None = None
    loop: int | None = None
    steps: list = field(default_factory=list)

    def map(self, fn) -> Frames:
        return Frames(fn(self.first), self.path, self.limit, self.loop, [*self.steps, fn])

    def __iter__(self):
        """Yield each frame, with its duration."""
        if self.path is None:
            yield self.first, int(self.first.info.get("duration") or 100)
            return
        for index, im in enumerate(itertools.islice(iter_frames(self.path), self.limit)):
            duration = int(im.info.get("duration") or 100)
            if index == 0:
                im = self.first
            else:
                for fn in self.steps:
                    im = fn(im)
            yield im, duration


def iter_frames(path: Path, *, animations: bool = True):
    """Yield each page of a multi-page TIFF, and each frame of an animation, with orientation applied."""
    from PIL import Image, ImageOps

    ensure_plugins()
    exts = ("gif", "webp", "png", "apng", "tif", "tiff") if animations else ("tif", "tiff")
    im = None
    if filetypes.extension(path) in exts:
        try:
            im = Image.open(path)
        except Exception:
            im = None
    if im is None or getattr(im, "n_frames", 1) < 2:
        if im is not None:
            im.close()
        yield load(path)
        return
    with im:
        for index in range(im.n_frames):
            try:
                im.seek(index)
                try:
                    frame = ImageOps.exif_transpose(im)
                except Exception:
                    frame = im.copy()
            except MemoryError:
                raise
            except Exception as exc:
                if index == 0:
                    raise EngineError(_("Could not open this image.") + f"\n{exc}")
                return  # a truncated file (a partial download): keep the frames read so far
            yield frame


def load_frames(path: Path, limit: int | None = None) -> Frames:
    frames = iter_frames(path)
    first = next(frames)
    more = limit != 1 and next(frames, None) is not None
    frames.close()
    return Frames(first, path if more else None, limit, first.info.get("loop"))


def _drain(items: list):
    """Yield the items after the first, letting go of each one: the GIF writer keeps its own copy."""
    for index in range(1, len(items)):
        item, items[index] = items[index], None
        yield item


def _write(path, data: bytes) -> None:
    if hasattr(path, "write"):
        path.write(data)
    else:
        Path(path).write_bytes(data)


def save_frames(frames: Frames, path: Path, fmt: str, *, quality: int | None = None,
                keep_metadata: bool | None = None, colors: int = 256) -> None:
    """Save every frame as an animated GIF/WebP/PNG or a multi-page TIFF; other formats get the first one."""
    fmt = fmt.lower().lstrip(".")
    first = frames.first
    if frames.path is None or fmt not in ("gif", "webp", "png", "tif", "tiff"):
        if fmt == "gif":
            _gif_palette(first, colors).save(path, "GIF", optimize=True)
        else:
            save(first, path, fmt, quality=quality, keep_metadata=keep_metadata)
        return
    meta = metadata_kwargs(first, keep_metadata)
    loop = frames.loop
    # Each frame is held only in its output form, as the writers need them all.
    if fmt in ("tif", "tiff"):
        pages = [_tiff_ready(im) for im, _duration in frames]
        pages[0].save(path, "TIFF", save_all=True, append_images=pages[1:], compression="tiff_lzw",
                      **_tiff_meta(meta, pages[0]))
        return
    out, durations = [], []
    for im, duration in frames:
        out.append(_gif_palette(im, colors) if fmt == "gif" else _rgb_or_rgba(im))
        durations.append(duration)
    if fmt == "gif":
        alpha = any("transparency" in p.info for p in out)
        out[0].save(path, "GIF", save_all=True, append_images=_drain(out), duration=durations,
                    disposal=2 if alpha else 1, optimize=False, **({} if loop is None else {"loop": loop}))
        return
    alpha = any(has_alpha(im) for im in out)
    if any(im.mode == "RGBA" for im in out):
        for index, im in enumerate(out):
            if im.mode != "RGBA":
                out[index] = im.convert("RGBA")
    if fmt == "png":
        # A GIF without a loop count plays once. The writer reads the frames twice: no generator here.
        out[0].save(path, "PNG", save_all=True, append_images=out[1:], duration=durations,
                     loop=1 if loop is None else loop, **_fit_profile(meta, out[0]))
        return
    _save_webp_animation(out[0], out[1:], path, durations, loop, alpha, meta, quality)


def _save_webp_animation(first, rest: list, path: Path, durations: list[int], loop: int | None, alpha: bool,
                         meta: dict, quality: int | None = None) -> None:
    """Pillow encodes every frame of `first` (an open animation or a single frame), then those of `rest`."""
    meta = _fit_profile(meta, first)
    if meta.get("exif", b"").startswith(b"Exif\x00\x00"):
        meta = {**meta, "exif": meta["exif"][6:]}
    q = quality or int(settings().get("webp_quality"))
    buf = io.BytesIO()
    # A GIF without a loop count plays once.
    first.save(buf, "WEBP", save_all=True, append_images=rest, quality=q, method=4, background=(0, 0, 0, 0),
               duration=durations, loop=1 if loop is None else loop, **meta)
    data = bytearray(buf.getvalue())
    if alpha and data[12:16] == b"VP8X":
        # libwebp leaves the alpha flag unset when every changed area is opaque, and readers then
        # paint the transparent canvas black.
        data[20] |= 0x10
    _write(path, bytes(data))


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

def is_animated(path: Path) -> bool:
    if filetypes.extension(path) not in ("gif", "webp", "png", "apng"):
        return False
    try:
        from PIL import Image

        with Image.open(path) as im:
            return getattr(im, "n_frames", 1) > 1
    except Exception:
        return False


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    targets = [t for t in TARGETS if t != own]
    if tesseract_exe():
        targets.append("txt")
    if own in ("gif", "webp") and is_animated(path):
        targets = ["mp4", "webm"] + targets
    return targets


def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    if target in ("mp4", "webm"):
        from rayonite.engine import av

        return av.animated_image_to_video(ctx, src, target)
    if target == "pdf":
        return Result([images_to_pdf(ctx, [src], ctx.out(src, "pdf"))])
    if target == "docx":
        return Result([images_to_docx(ctx, [src], ctx.out(src, "docx"))])
    if target == "txt":
        return ocr(ctx, src)
    ctx.progress(0.1)
    out = ctx.out(src, target)
    if target in ANIMATED_TARGETS and is_animated(src):
        try:
            _convert_animation(src, out, target)
        except OSError:
            # A truncated file (a partial download): convert the frames that can be read.
            save_frames(load_frames(src), out, target)
        return Result([out])
    im = load(src)
    ctx.check()
    ctx.progress(0.4)
    save(im, out, target)
    return Result([out])


def _convert_animation(src: Path, out: Path, target: str, *, quality: int | None = None,
                       keep_metadata: bool | None = None) -> None:
    """Convert an animation one frame at a time: a long screen recording does not fit in memory."""
    from PIL import Image, ImageSequence

    ensure_plugins()
    with Image.open(src) as im:
        loop = im.info.get("loop")
        durations, alpha = [], False
        for frame in ImageSequence.Iterator(im):
            frame.load()
            durations.append(int(frame.info.get("duration") or 100))
            alpha = alpha or has_alpha(_rgb_or_rgba(frame))
        im.seek(0)
        if target == "webp":
            _save_webp_animation(im, [], out, durations, loop, alpha, metadata_kwargs(im, keep_metadata), quality)
            return
        pal = (_gif_palette(frame) for frame in ImageSequence.Iterator(im))
        next(pal).save(out, "GIF", save_all=True, append_images=pal, duration=durations,
                       disposal=2 if alpha else 1, optimize=False, **({} if loop is None else {"loop": loop}))


def images_to_pdf(ctx: Context, sources: list[Path], out: Path) -> Path:
    import fitz

    doc = fitz.open()
    for i, src in enumerate(sources):
        ctx.check()
        ctx.progress(i / max(1, len(sources)))
        jpeg = filetypes.extension(src) in ("jpg", "jpeg") and not _needs_rotation(src)
        for im in iter_frames(src, animations=False):
            ctx.check()
            dpi = im.info.get("dpi", (0, 0))[0] or 150
            dpi = max(72, min(600, float(dpi)))
            width_pt = im.width * 72 / dpi
            height_pt = im.height * 72 / dpi
            page = doc.new_page(width=width_pt, height=height_pt)
            data = None
            if jpeg and im.mode in ("RGB", "L"):
                data = src.read_bytes()
                if not settings().get("keep_metadata"):
                    try:
                        data = jpeg_strip(data)
                    except EngineError:
                        data = None
            if data is None:
                fmt = "png" if has_alpha(im) or im.mode in ("P", "1", "LA") else "jpg"
                data = encode(im, fmt, quality=95, keep_metadata=False)
            page.insert_image(page.rect, stream=data)
    doc.save(str(out), garbage=3, deflate=True)
    doc.close()
    return out


def _needs_rotation(path: Path) -> bool:
    ensure_plugins()
    try:
        from PIL import Image

        with Image.open(path) as im:
            return im.getexif().get(0x0112, 1) not in (1, None)
    except Exception:
        return False


def images_to_docx(ctx: Context, sources: list[Path], out: Path) -> Path:
    from docx import Document
    from docx.shared import Emu

    doc = Document()
    section = doc.sections[0]
    usable = section.page_width - section.left_margin - section.right_margin
    tmp = ctx.temp_dir()
    for i, src in enumerate(sources):
        for j, im in enumerate(iter_frames(src, animations=False)):
            ctx.check()
            path = tmp / f"img{i}-{j}.png"
            save(flatten(im) if not has_alpha(im) else im, path, "png", keep_metadata=False)
            width = min(usable, Emu(int(im.width / 96 * 914400)))
            doc.add_picture(str(path), width=width)
    doc.save(str(out))
    return out


def ocr(ctx: Context, src: Path) -> Result:
    exe = tesseract_exe()
    if not exe:
        raise EngineError(_("Text recognition needs Tesseract OCR to be installed."))
    tmp = ctx.temp_dir() / "ocr.png"
    save(load(src), tmp, "png", keep_metadata=False)
    ctx.progress(0.3)
    proc = run_process(ctx, [exe, str(tmp), "stdout"])
    if proc.returncode != 0:
        raise EngineError(proc.stderr.decode("utf-8", "replace")[-400:])
    text = proc.stdout.decode("utf-8", "replace")
    out = ctx.out(src, "txt")
    out.write_text(text, encoding="utf-8")
    return Result([out])


def animate(ctx: Context, sources: list[Path], params: dict) -> Result:
    from PIL import Image

    delay = int(params.get("delay_ms", 500))
    frames = []
    size = None
    for i, src in enumerate(sorted(sources, key=lambda p: _natural_key(p.name))):
        ctx.check()
        ctx.progress(i / len(sources) * 0.8)
        im = _rgb_or_rgba(load(src)).convert("RGBA")
        if size is None:
            scale = min(1.0, 960 / max(im.size))
            size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
        canvas = Image.new("RGBA", size, (255, 255, 255, 255))
        im.thumbnail(size, Image.Resampling.LANCZOS)
        canvas.paste(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2), im)
        frames.append(canvas.convert("RGB"))
    out = ctx.out(sources[0], "gif", _("Animated"))
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=delay, loop=0, optimize=True)
    return Result([out])


def _natural_key(name: str):
    import re

    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _same_format_target(src: Path) -> str:
    fmt = filetypes.normalized_format(src)
    if fmt in ("jpg", "png", "webp", "heic", "avif", "tiff", "gif", "bmp"):
        return fmt
    return "png"


def compress_bytes(src: Path, params: dict, *, max_frames: int | None = None) -> tuple[bytes, str]:
    """Compress in memory; `max_frames` keeps only the first frames of an animation (see estimate_size)."""
    from PIL import Image, features

    quality = int(params.get("quality", 75))
    max_side = params.get("max_side") or 0
    fmt = params.get("format", "keep")
    strip = params.get("strip_metadata", True)
    own = _same_format_target(src)
    target = own if fmt == "keep" else fmt
    keep = not strip
    colors = 256 if quality >= 70 else 128 if quality >= 45 else 64
    if target == "webp" and not max_side and max_frames is None and is_animated(src) and not _needs_rotation(src):
        # The WebP writer holds every frame it is given: let it read them from the file instead.
        buf = io.BytesIO()
        try:
            _convert_animation(src, buf, target, quality=quality, keep_metadata=keep)
            return buf.getvalue(), target
        except OSError:
            pass  # a truncated file (a partial download): below, with the frames that can be read
    # As in convert(): only an animation becomes an animated GIF/WebP, never the pages of a TIFF.
    if target == own or (target in ANIMATED_TARGETS and is_animated(src)):
        frames = load_frames(src, max_frames)
    else:
        frames = Frames(load(src))
    if max_side:
        def shrink(im):
            if max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            return im

        frames = frames.map(shrink)
    if frames.path is not None:
        buf = io.BytesIO()
        save_frames(frames, buf, target, quality=quality, keep_metadata=keep, colors=colors)
        return buf.getvalue(), target
    im = frames.first
    if target in ("bmp", "tiff"):
        target = "png"
    if target == "png":
        if quality >= 95:
            buf = io.BytesIO()
            out = _rgb_or_rgba(im) if im.mode not in ("P", "L", "1", "LA") else im
            kwargs = metadata_kwargs(out, keep)
            out.save(buf, "PNG", optimize=True, **kwargs)
            return buf.getvalue(), "png"
        rgba = _rgb_or_rgba(im)
        method = Image.Quantize.LIBIMAGEQUANT if features.check_feature("libimagequant") else Image.Quantize.FASTOCTREE
        quantized = rgba.quantize(colors=colors, method=method, dither=Image.Dither.FLOYDSTEINBERG)
        buf = io.BytesIO()
        quantized.save(buf, "PNG", optimize=True)
        return buf.getvalue(), "png"
    if target == "gif":
        buf = io.BytesIO()
        save_frames(frames, buf, "gif", colors=colors)
        return buf.getvalue(), "gif"
    return encode(im, target, quality=quality, keep_metadata=keep), target


def estimate_size(src: Path, params: dict) -> int:
    """The size compress_bytes() would give, quickly: a long animation is measured on its first frames."""
    from PIL import Image

    ensure_plugins()
    try:
        with Image.open(src) as im:
            total = getattr(im, "n_frames", 1)
    except Exception:
        total = 1
    if total <= ESTIMATE_FRAMES:
        return len(compress_bytes(src, params)[0])
    # The first frame is stored whole and the others mostly as changes: extrapolate the changes only.
    first = len(compress_bytes(src, params, max_frames=1)[0])
    sample = len(compress_bytes(src, params, max_frames=ESTIMATE_FRAMES)[0])
    return first + (sample - first) * (total - 1) // (ESTIMATE_FRAMES - 1)


def compress(ctx: Context, src: Path, params: dict) -> Result:
    ctx.progress(0.2)
    data, ext = compress_bytes(src, params)
    ctx.check()
    before = src.stat().st_size
    if len(data) >= before and ext == _same_format_target(src):
        return Result(message=_("{name} is already well optimized.").format(name=src.name))
    out = ctx.out(src, ext, _("Compressed"))
    out.write_bytes(data)
    saved = 1 - len(data) / before if before else 0
    msg = f"{filetypes.human_size(before)} → {filetypes.human_size(len(data))} (−{saved:.0%})"
    return Result([out], message=msg)


def _save_like_source(frames: Frames, src: Path, out_suffix: str, ctx: Context, *, keep_metadata=None) -> Path:
    fmt = _same_format_target(src)
    out = ctx.out(src, fmt, out_suffix)
    quality = 95 if fmt in ("jpg", "webp", "heic", "avif") else None
    save_frames(frames, out, fmt, quality=quality, keep_metadata=keep_metadata)
    return out


def crop(ctx: Context, src: Path, params: dict) -> Result:
    from PIL import Image

    x, y, w, h = (float(params[k]) for k in ("x", "y", "w", "h"))
    out_w, out_h = params.get("out_w"), params.get("out_h")

    def cut(im):
        box = (round(x * im.width), round(y * im.height), round((x + w) * im.width), round((y + h) * im.height))
        box = (max(0, box[0]), max(0, box[1]), min(im.width, box[2]), min(im.height, box[3]))
        if box[2] - box[0] < 1 or box[3] - box[1] < 1:
            raise EngineError(_("The crop area is empty."))
        out_im = im.crop(box)
        if out_w and out_h and (int(out_w), int(out_h)) != out_im.size:
            out_im = out_im.resize((int(out_w), int(out_h)), Image.Resampling.LANCZOS)
        return out_im

    frames = load_frames(src).map(cut)
    ctx.progress(0.6)
    return Result([_save_like_source(frames, src, _("Cropped"), ctx)])


def resize(ctx: Context, src: Path, params: dict) -> Result:
    from PIL import Image

    frames = load_frames(src).map(
        lambda im: im.resize(resize_dimensions(im.width, im.height, params), Image.Resampling.LANCZOS))
    ctx.progress(0.6)
    return Result([_save_like_source(frames, src, _("Resized"), ctx)])


def resize_dimensions(w: int, h: int, params: dict) -> tuple[int, int]:
    mode = params.get("mode", "percent")
    if mode == "percent":
        factor = float(params.get("percent", 50)) / 100
        return max(1, round(w * factor)), max(1, round(h * factor))
    if mode == "long_side":
        side = int(params.get("size", 1920))
        factor = side / max(w, h)
        return max(1, round(w * factor)), max(1, round(h * factor))
    tw, th = int(params.get("width") or 0), int(params.get("height") or 0)
    if params.get("keep_aspect", True):
        if tw and not th:
            th = round(h * tw / w)
        elif th and not tw:
            tw = round(w * th / h)
        elif tw and th:
            factor = min(tw / w, th / h)
            fw, fh = round(w * factor), round(h * factor)
            # A box already filled in from this ratio (and rounded) must not lose a pixel on the typed side.
            if abs(fw - tw) > 1 or abs(fh - th) > 1:
                tw, th = fw, fh
    return max(1, tw or w), max(1, th or h)


def rotate(ctx: Context, src: Path, params: dict) -> Result:
    frames = load_frames(src).map(lambda im: transform(im, params))
    ctx.progress(0.6)
    return Result([_save_like_source(frames, src, _("Rotated"), ctx)])


def transform(im, params: dict):
    from PIL import Image

    angle = int(params.get("rotate", 0)) % 360
    if angle == 90:
        im = im.transpose(Image.Transpose.ROTATE_270)
    elif angle == 180:
        im = im.transpose(Image.Transpose.ROTATE_180)
    elif angle == 270:
        im = im.transpose(Image.Transpose.ROTATE_90)
    if params.get("flip_h"):
        im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if params.get("flip_v"):
        im = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return im


FILTERS = {
    "none": {},
    "vivid": {"saturation": 0.35, "contrast": 0.15},
    "warm": {"warmth": 0.45, "saturation": 0.1},
    "cool": {"warmth": -0.45},
    "mono": {"saturation": -1.0, "contrast": 0.1},
    "noir": {"saturation": -1.0, "contrast": 0.45, "exposure": -0.15},
    "fade": {"fade": 0.6, "saturation": -0.2},
    "sepia": {"sepia": 1.0},
}


def adjust(im, params: dict):
    """Apply photo adjustments. Used for the live preview and the final export."""
    import numpy as np
    from PIL import Image, ImageFilter

    p = dict(FILTERS.get(params.get("filter", "none"), {}))
    for key in ("exposure", "brightness", "contrast", "saturation", "warmth", "vignette", "sharpness", "fade"):
        if key in params:
            p[key] = p.get(key, 0.0) + float(params[key])
    im = _to_8bit(im)
    if im.mode in ("P", "PA") and has_alpha(im):
        im = im.convert("RGBA")
    alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
    rgb = im.convert("RGB")
    arr = np.asarray(rgb, dtype=np.float32) / 255.0
    if p.get("exposure"):
        arr = arr * (2.0 ** float(p["exposure"]))
    if p.get("brightness"):
        b = float(p["brightness"])
        arr = arr + b * 0.25 * (1.0 - np.abs(arr - 0.5) * 0.6)
    if p.get("contrast"):
        arr = (arr - 0.5) * (1.0 + float(p["contrast"])) + 0.5
    if p.get("saturation"):
        gray = (arr @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32))[..., None]
        arr = gray + (arr - gray) * (1.0 + float(p["saturation"]))
    if p.get("warmth"):
        w = float(p["warmth"])
        arr[..., 0] *= 1 + 0.12 * w
        arr[..., 2] *= 1 - 0.12 * w
    if p.get("sepia"):
        k = float(p["sepia"])
        sepia = arr @ np.array([[0.393, 0.349, 0.272], [0.769, 0.686, 0.534], [0.189, 0.168, 0.131]], dtype=np.float32)
        arr = arr * (1 - k) + sepia * k
    if p.get("fade"):
        f = float(p["fade"]) * 0.18
        arr = arr * (1 - f) + f
    if p.get("vignette"):
        v = float(p["vignette"])
        h, w = arr.shape[:2]
        yy, xx = np.ogrid[-1:1:complex(0, h), -1:1:complex(0, w)]
        dist = np.sqrt(xx * xx + yy * yy) / np.sqrt(2)
        mask = 1.0 - v * np.clip((dist - 0.35) / 0.65, 0, 1) ** 1.6
        arr = arr * mask[..., None]
    arr = np.clip(arr, 0.0, 1.0)
    out = Image.fromarray((arr * 255 + 0.5).astype(np.uint8), "RGB")
    if p.get("sharpness"):
        s = float(p["sharpness"])
        # Radii are tuned on the 1000 px preview, so scale them up for the full-size export.
        k = max(1.0, max(out.size) / 1000)
        if s > 0:
            out = out.filter(ImageFilter.UnsharpMask(radius=2 * k, percent=int(160 * s), threshold=2))
        else:
            out = out.filter(ImageFilter.GaussianBlur(radius=-s * 3 * k))
    if alpha is not None:
        out.putalpha(alpha)
    return out


def edit(ctx: Context, src: Path, params: dict) -> Result:
    frames = load_frames(src)
    ctx.progress(0.3)

    def apply(im):
        out_im = adjust(im, params)
        if im.info.get("icc_profile"):
            out_im.info["icc_profile"] = im.info["icc_profile"]
        return out_im

    frames = frames.map(apply)
    ctx.progress(0.7)
    return Result([_save_like_source(frames, src, _("Edited"), ctx)])


def add_background(ctx: Context, src: Path, params: dict) -> Result:
    from rayonite import render

    im = load(src)
    qimg = render.pil_to_qimage(im)
    ctx.progress(0.3)
    composed = render.compose_background(qimg, params, final=True)
    ctx.progress(0.8)
    out = ctx.out(src, "png", _("With Background"))
    if not composed.save(str(out), "PNG"):
        raise EngineError(_("Could not save the image."))
    return Result([out])


def annotate(ctx: Context, src: Path, params: dict) -> Result:
    from rayonite import render

    redact = params.get("redact")
    tiff = filetypes.normalized_format(src) == "tiff"
    # Redaction keeps the first frame of an animation only: its boxes would miss content that moves.
    frames = Frames(load(src)) if redact and not tiff else load_frames(src)
    ctx.progress(0.3)

    def draw(im):
        out_im = render.qimage_to_pil(render.apply_shapes(render.pil_to_qimage(im), params.get("shapes", [])))
        if im.info.get("icc_profile") and not redact:
            out_im.info["icc_profile"] = im.info["icc_profile"]
        return out_im

    message = None
    if tiff:
        # Document pages, not an animation: the shapes belong to the first page, the one shown.
        frames.first = draw(frames.first)
        if redact and frames.path is not None:
            message = _("Only the first page was redacted; the other pages are unchanged.")
    else:
        frames = frames.map(draw)
    suffix = _("Redacted") if redact else _("Annotated")
    keep = False if redact else None
    return Result([_save_like_source(frames, src, suffix, ctx, keep_metadata=keep)], message=message)


def scan_codes(ctx: Context, src: Path) -> Result:
    try:
        import zxingcpp
    except ImportError:
        raise EngineError(_("QR code reading is not available (zxing-cpp missing)."))
    im = flatten(load(src)).convert("RGB")
    results = zxingcpp.read_barcodes(im)
    if not results:
        return Result(message=_("No QR code or barcode found."))
    texts = [r.text for r in results if r.text]
    return Result(message=_("Copied to clipboard:") + " " + texts[0][:120], copy_text="\n".join(texts))


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

EDITABLE_EXIF = {
    "description": 0x010E,
    "artist": 0x013B,
    "copyright": 0x8298,
}


def read_metadata(src: Path) -> list[tuple[str, str, str]]:
    from PIL import ExifTags, Image

    ensure_plugins()
    rows: list[tuple[str, str, str]] = []
    try:
        im = Image.open(src)
    except Exception as exc:
        raise EngineError(str(exc))
    rows.append((_("File"), _("Format"), str(im.format or filetypes.extension(src).upper())))
    rows.append((_("File"), _("Dimensions"), f"{im.width} × {im.height}"))
    rows.append((_("File"), _("Color mode"), im.mode))
    rows.append((_("File"), _("Size"), filetypes.human_size(src.stat().st_size)))
    if im.info.get("dpi"):
        rows.append((_("File"), "DPI", f"{im.info['dpi'][0]:.0f}"))
    if im.info.get("icc_profile"):
        try:
            from PIL import ImageCms

            prof = ImageCms.ImageCmsProfile(io.BytesIO(im.info["icc_profile"]))
            rows.append((_("File"), _("Color profile"), ImageCms.getProfileDescription(prof).strip()))
        except Exception:
            rows.append((_("File"), _("Color profile"), _("Embedded")))
    exif = im.getexif()
    for tag, value in exif.items():
        if tag in (0x8769, 0x8825, 0x927C):
            continue
        rows.append(("EXIF", ExifTags.TAGS.get(tag, hex(tag)), _fmt_value(value)))
    try:
        for tag, value in exif.get_ifd(0x8769).items():
            if tag == 0x927C:
                continue
            rows.append(("EXIF", ExifTags.TAGS.get(tag, hex(tag)), _fmt_value(value)))
    except Exception:
        pass
    try:
        gps = exif.get_ifd(0x8825)
        for tag, value in gps.items():
            rows.append(("GPS", ExifTags.GPSTAGS.get(tag, hex(tag)), _fmt_value(value)))
        coords = gps_coordinates(gps)
        if coords:
            rows.append(("GPS", _("Location"), f"{coords[0]:.6f}, {coords[1]:.6f}"))
    except Exception:
        pass
    for key, value in im.info.items():
        if key in ("icc_profile", "exif", "dpi", "transparency", "duration", "loop", "background",
                   "jfif", "jfif_version", "jfif_unit", "jfif_density", "progressive", "progression",
                   "adobe", "adobe_transform", "gamma", "photoshop", "aspect"):
            continue
        if key == "xmp":
            rows.append(("XMP", _("XMP data"), f"{len(value)} bytes"))
            continue
        if isinstance(value, (str, int, float)):
            rows.append((_("Other"), str(key), _fmt_value(value)))
    return rows


def gps_coordinates(gps: dict) -> tuple[float, float] | None:
    try:
        def conv(values, ref):
            d, m, s = (float(v) for v in values)
            val = d + m / 60 + s / 3600
            return -val if ref in ("S", "W") else val

        return conv(gps[2], gps[1]), conv(gps[4], gps[3])
    except Exception:
        return None


def _fmt_value(value) -> str:
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8").strip("\x00 ")
            if text.isprintable():
                return text[:200]
        except UnicodeDecodeError:
            pass
        return f"<{len(value)} bytes>"
    if isinstance(value, tuple):
        return ", ".join(_fmt_value(v) for v in value)[:200]
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, str):
        # Pillow decodes EXIF text as Latin-1, but editors (Rayonite included) write UTF-8.
        try:
            value = value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
    try:
        f = float(value)
        if f != int(f):
            return f"{f:g}"
    except (TypeError, ValueError):
        pass
    return str(value)[:200]


def _file_exif(src: Path):
    """The EXIF as stored in the file, Orientation included."""
    from PIL import Image

    ensure_plugins()
    try:
        with Image.open(src) as im:
            return im.getexif()
    except Exception as exc:
        raise EngineError(_("Could not open this image.") + f"\n{exc}")


def _orientation_exif(src: Path) -> bytes | None:
    """An EXIF block holding only the source Orientation, when it is not the default one."""
    from PIL import Image

    try:
        orientation = _file_exif(src).get(0x0112)
    except EngineError:
        return None
    if orientation in (None, 1):
        return None
    exif = Image.Exif()
    exif[0x0112] = orientation
    return exif.tobytes()


def strip_metadata(ctx: Context, src: Path, params: dict | None = None) -> Result:
    params = params or {}
    only_gps = params.get("only_gps", False)
    ext = filetypes.normalized_format(src)
    data = src.read_bytes()
    suffix = _("No Location") if only_gps else _("Clean")
    if ext == "jpg" and only_gps:
        exif = _file_exif(src)
        exif.pop(0x8825, None)
        out = ctx.out(src, "jpg", suffix)
        out.write_bytes(jpeg_replace_exif(_jpeg_xmp_without_gps(data), _keep_text(exif).tobytes()))
        return Result([out], message=_("Location data removed."))
    new = None
    if not only_gps and ext in ("jpg", "png", "webp"):
        # Keep the Orientation tag, or phone photos come out sideways.
        orientation = _orientation_exif(src)
        if ext == "jpg":
            new = jpeg_strip(data)
            if orientation:
                new = jpeg_replace_exif(new, orientation)
        elif ext == "png":
            new = png_strip(data, orientation)
        else:
            new = webp_strip(data, orientation)
    if new is not None:
        out = ctx.out(src, filetypes.extension(src), suffix)
        out.write_bytes(new)
        return Result([out], message=_("Metadata removed."))
    frames = load_frames(src)
    fmt = _same_format_target(src)
    out = ctx.out(src, fmt, suffix)
    if only_gps:
        frames.first.getexif().pop(0x8825, None)
        save_frames(frames, out, fmt, quality=95, keep_metadata=True)
        return Result([out], message=_("Location data removed."))
    save_frames(frames, out, fmt, quality=95, keep_metadata=False)
    return Result([out], message=_("Metadata removed."))


def write_metadata(ctx: Context, src: Path, fields: dict) -> Result:
    jpeg = filetypes.normalized_format(src) == "jpg"
    frames = None if jpeg else load_frames(src)
    exif = _file_exif(src) if jpeg else frames.first.getexif()
    for key, tag in EDITABLE_EXIF.items():
        if key in fields:
            value = (fields[key] or "").strip()
            if value:
                # As str, Pillow writes ASCII and turns accented letters or '©' into '?'.
                exif[tag] = value.encode("utf-8")
            else:
                exif.pop(tag, None)
    if jpeg:
        out = ctx.out(src, "jpg", _("Edited"))
        out.write_bytes(jpeg_replace_exif(src.read_bytes(), _keep_text(exif).tobytes()))
        return Result([out])
    fmt = _same_format_target(src)
    out = ctx.out(src, fmt, _("Edited"))
    save_frames(frames, out, fmt, quality=95, keep_metadata=True)
    return Result([out])


def _iter_jpeg(data: bytes):
    """Yield (marker, segment_bytes) for each marker segment until SOS, then ('scan', rest)."""
    if data[:2] != b"\xff\xd8":
        raise EngineError(_("This is not a valid JPEG file."))
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            raise EngineError(_("This is not a valid JPEG file."))
        while i + 1 < n and data[i + 1] == 0xFF:
            i += 1
        marker = data[i + 1]
        if marker == 0xD9:
            yield marker, data[i:i + 2]
            return
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            yield marker, data[i:i + 2]
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        segment = data[i:i + 2 + length]
        if marker == 0xDA:
            # Entropy-coded data follows: find the next real marker.
            j = i + 2 + length
            while j < n - 1:
                if data[j] == 0xFF and data[j + 1] not in (0x00,) and not (0xD0 <= data[j + 1] <= 0xD7) and data[j + 1] != 0xFF:
                    break
                j += 1
            yield marker, data[i:j]
            i = j
            continue
        yield marker, segment
        i += 2 + length


def _keep_jpeg_segment(marker: int, segment: bytes) -> bool:
    payload = segment[4:]
    if marker == 0xE0 or marker == 0xEE:  # JFIF / Adobe
        return True
    if marker == 0xE2:
        return payload.startswith(b"ICC_PROFILE\x00")
    if 0xE1 <= marker <= 0xEF or marker == 0xFE:
        return False
    return True


def jpeg_strip(data: bytes) -> bytes:
    out = bytearray(b"\xff\xd8")
    for marker, segment in _iter_jpeg(data):
        if _keep_jpeg_segment(marker, segment):
            out += segment
        if marker == 0xD9:
            break
    return bytes(out)


_XMP_APP1 = b"http://ns.adobe.com/xap/1.0/\x00"
# XMP properties named after GPS (exif:GPSLatitude, drone-dji:GpsLongitude...), as attributes or elements.
_XMP_GPS_NAME = rb"(?!xmlns:)(?=[\w.-]*:?[\w.-]*gps)[\w.-]+:[\w.-]+"
_XMP_GPS = re.compile(rb"\s" + _XMP_GPS_NAME + rb"\s*=\s*(?:\"[^\"]*\"|'[^']*')"
                      rb"|<(" + _XMP_GPS_NAME + rb")(?=[\s/>])[^>]*?(?:/>|>.*?</\1\s*>)", re.I | re.S)


def _jpeg_xmp_without_gps(data: bytes) -> bytes:
    out = bytearray(b"\xff\xd8")
    for marker, segment in _iter_jpeg(data):
        if marker == 0xE1 and segment[4:4 + len(_XMP_APP1)] == _XMP_APP1:
            xmp = _XMP_GPS.sub(b"", segment[4 + len(_XMP_APP1):])
            segment = b"\xff\xe1" + struct.pack(">H", 2 + len(_XMP_APP1) + len(xmp)) + _XMP_APP1 + xmp
        out += segment
        if marker == 0xD9:
            break
    return bytes(out)


def jpeg_replace_exif(data: bytes, exif_payload: bytes) -> bytes:
    out = bytearray(b"\xff\xd8")
    inserted = False
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    for marker, segment in _iter_jpeg(data):
        if marker == 0xE1 and segment[4:10] == b"Exif\x00\x00":
            continue
        if not inserted and marker != 0xE0:
            out += app1
            inserted = True
        out += segment
        if marker == 0xD9:
            break
    return bytes(out)


_PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP",
             b"sBIT", b"pHYs", b"acTL", b"fcTL", b"fdAT", b"bKGD"}


def png_strip(data: bytes, exif: bytes | None = None) -> bytes:
    """Drop the metadata chunks; `exif` (as Exif.tobytes() returns it) is written back as the only EXIF."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise EngineError(_("This is not a valid PNG file."))
    out = bytearray(data[:8])
    i = 8
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        ctype = data[i + 4:i + 8]
        chunk = data[i:i + 12 + length]
        if ctype in _PNG_KEEP:
            out += chunk
        if ctype == b"IHDR" and exif:
            payload = b"eXIf" + exif.removeprefix(b"Exif\x00\x00")
            out += struct.pack(">I", len(payload) - 4) + payload + struct.pack(">I", zlib.crc32(payload))
        i += 12 + length
        if ctype == b"IEND":
            break
    return bytes(out)


def webp_strip(data: bytes, exif: bytes | None = None) -> bytes:
    """Drop the metadata chunks; `exif` (as Exif.tobytes() returns it) is written back as the only EXIF."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise EngineError(_("This is not a valid WebP file."))
    chunks = bytearray()
    tail = b""
    i = 12
    while i + 8 <= len(data):
        fourcc = data[i:i + 4]
        size = struct.unpack("<I", data[i + 4:i + 8])[0]
        padded = size + (size & 1)
        chunk = bytearray(data[i:i + 8 + padded])
        if fourcc == b"VP8X" and len(chunk) > 8:
            chunk[8] &= ~(0x08 | 0x04) & 0xFF
            if exif:
                chunk[8] |= 0x08
                payload = exif.removeprefix(b"Exif\x00\x00")
                tail = b"EXIF" + struct.pack("<I", len(payload)) + payload + b"\x00" * (len(payload) & 1)
        if fourcc not in (b"EXIF", b"XMP "):
            chunks += chunk
        i += 8 + padded
    chunks += tail
    return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WEBP" + bytes(chunks)
