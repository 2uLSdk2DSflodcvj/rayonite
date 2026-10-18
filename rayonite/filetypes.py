"""File categories, detected from extensions."""

from __future__ import annotations

from pathlib import Path

IMAGE = "image"
VIDEO = "video"
AUDIO = "audio"
PDF = "pdf"
DOCUMENT = "document"
SLIDES = "slides"
SHEET = "sheet"
SUBTITLE = "subtitle"
ARCHIVE = "archive"
DATA = "data"
FOLDER = "folder"
OTHER = "other"

_EXTENSIONS: dict[str, tuple[str, ...]] = {
    IMAGE: ("jpg", "jpeg", "jfif", "png", "webp", "heic", "heif", "avif", "tif", "tiff",
            "bmp", "gif", "ico", "svg", "svgz", "tga", "ppm", "pgm", "pbm", "jp2", "psd", "dds"),
    VIDEO: ("mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpg", "mpeg", "3gp",
            "ts", "mts", "m2ts", "ogv", "vob", "asf", "f4v"),
    AUDIO: ("mp3", "m4a", "aac", "wav", "flac", "ogg", "oga", "opus", "aif", "aiff", "wma",
            "alac", "amr", "ac3", "mka", "caf", "m4b"),
    PDF: ("pdf",),
    DOCUMENT: ("docx", "doc", "odt", "rtf", "txt", "text", "md", "markdown", "html", "htm",
               "xhtml", "epub", "pages", "docm", "dotx"),
    SLIDES: ("pptx", "ppt", "odp", "key", "pps", "ppsx"),
    SHEET: ("xlsx", "xlsm", "xls", "ods", "csv", "tsv", "numbers"),
    SUBTITLE: ("srt", "vtt", "ass", "ssa", "sub"),
    ARCHIVE: ("zip", "tar", "gz", "tgz", "bz2", "tbz2", "xz", "txz", "7z", "rar", "zst"),
    DATA: ("json", "yaml", "yml", "toml", "xml"),
}

_BY_EXT = {ext: cat for cat, exts in _EXTENSIONS.items() for ext in exts}

COMPOUND_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")


def extension(path: Path) -> str:
    """Lower-case extension without dot. Handles .tar.gz-like suffixes."""
    name = path.name.lower()
    for compound in COMPOUND_SUFFIXES:
        if name.endswith(compound):
            return compound[1:]
    return path.suffix.lower().lstrip(".")


def stem(path: Path) -> str:
    name = path.name
    lower = name.lower()
    for compound in COMPOUND_SUFFIXES:
        if lower.endswith(compound):
            return name[: -len(compound)]
    return path.stem if path.suffix else name


def category(path: Path) -> str:
    if path.is_dir():
        return FOLDER
    ext = extension(path)
    if ext.startswith("tar."):
        return ARCHIVE
    return _BY_EXT.get(ext, OTHER)


def normalized_format(path: Path) -> str:
    """Canonical format name used to hide 'convert to itself' options."""
    ext = extension(path)
    aliases = {
        "jpeg": "jpg", "jfif": "jpg", "tif": "tiff", "heif": "heic", "htm": "html",
        "xhtml": "html", "markdown": "md", "text": "txt", "yml": "yaml", "aif": "aiff",
        "oga": "ogg", "tgz": "tar.gz", "m4v": "mp4", "svgz": "svg", "mpeg": "mpg",
    }
    return aliases.get(ext, ext)


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1000 or unit == "TB":
            if unit == "B":
                return f"{int(num)} {unit}"
            return f"{num:.1f} {unit}" if num < 100 else f"{num:.0f} {unit}"
        num /= 1000.0
    return f"{num:.1f} TB"


def total_size(paths: list[Path]) -> int:
    total = 0
    for p in paths:
        try:
            if p.is_dir():
                for child in p.rglob("*"):
                    if child.is_file():
                        total += child.stat().st_size
            else:
                total += p.stat().st_size
        except OSError:
            pass
    return total
