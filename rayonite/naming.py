"""Output file naming: 'Photo.jpg' -> 'Photo.png', 'Photo Cropped.jpg', 'Photo 2.png'..."""

from __future__ import annotations

import os
from pathlib import Path

from rayonite import filetypes
from rayonite.config import settings


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    ext = filetypes.extension(path)
    suffix = f".{ext}" if ext else ""
    base = filetypes.stem(path)
    i = 2
    while True:
        candidate = path.with_name(f"{base} {i}{suffix}")
        if not candidate.exists():
            return candidate
        i += 1


def _writable(folder: Path) -> bool:
    return folder.is_dir() and os.access(folder, os.W_OK)


def fallback_folder() -> Path:
    for candidate in (Path.home() / "Downloads", Path.home() / "Desktop", Path.home()):
        if _writable(candidate):
            return candidate
    return Path.cwd()


def output_folder(src: Path) -> Path:
    s = settings()
    if s.get("output_mode") == "folder" and s.get("output_folder"):
        folder = Path(s.get("output_folder")).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            folder = src.parent
        if _writable(folder):
            return folder
    parent = src.parent
    return parent if _writable(parent) else fallback_folder()


def output_path(src: Path, ext: str, suffix: str = "", folder: Path | None = None) -> Path:
    """Path for a file derived from `src`. `ext` may start with a dot or not."""
    ext = ext.lstrip(".")
    base = filetypes.stem(src)
    name = f"{base} {suffix}" if suffix else base
    target_dir = folder or output_folder(src)
    return unique_path(target_dir / (f"{name}.{ext}" if ext else name))


def output_dir(src: Path, label: str) -> Path:
    """A fresh folder next to `src` for multi-file outputs: 'Report (JPG)'."""
    base = filetypes.stem(src)
    folder = unique_path(output_folder(src) / f"{base} ({label})")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def safe_filename(name: str, default: str = "file") -> str:
    bad = '<>:"/\\|?*\0'
    cleaned = "".join("_" if c in bad or ord(c) < 32 else c for c in name).strip(" .")
    return cleaned or default
