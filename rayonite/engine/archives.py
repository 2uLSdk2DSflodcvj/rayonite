"""Archives: extract, re-pack, and zip arbitrary files/folders."""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

from rayonite import filetypes
from rayonite.engine.base import Context, EngineError, Result, last_lines, run_process
from rayonite.i18n import _

TARGETS = ["zip", "tar.gz", "tar", "tar.xz"]
WRITE_MODES = {"tar": "w", "tar.gz": "w:gz", "tar.xz": "w:xz", "tar.bz2": "w:bz2"}


def seven_zip() -> str | None:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (Path("C:/Program Files/7-Zip/7z.exe"), Path("C:/Program Files (x86)/7-Zip/7z.exe")):
        if candidate.is_file():
            return str(candidate)
    return None


def external_extractor() -> list[str] | None:
    exe = seven_zip()
    if exe:
        return [exe, "x", "-y"]
    for name in ("unrar", "bsdtar"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    targets = [t for t in TARGETS if t != own]
    if own in ("rar", "7z") and not external_extractor():
        return []
    return targets


def _is_within(base: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(base.resolve())
        return True
    except (ValueError, RuntimeError):  # RuntimeError: a symlink loop, before Python 3.13
        return False


def _tar_tool() -> list[str] | None:
    for name in ("bsdtar", "tar"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def extract_to(ctx: Context, src: Path, dest: Path) -> None:
    ext = filetypes.extension(src)
    dest.mkdir(parents=True, exist_ok=True)
    # Tar first: a plain tar ending with a .docx or .zip member also passes is_zipfile(). A tar extension
    # also counts (.tar.zst, which tarfile cannot sniff), unless the file is really a misnamed ZIP.
    tar_ext = ext.startswith("tar") or ext in ("tgz", "tbz2", "txz")
    is_tar = ext != "zip" and (_is_tar(src) or (tar_ext and not zipfile.is_zipfile(src)))
    if not is_tar and (ext == "zip" or zipfile.is_zipfile(src)):
        with zipfile.ZipFile(src) as zf:
            members = zf.infolist()
            for i, info in enumerate(members):
                ctx.check()
                if i % 20 == 0:
                    ctx.progress(i / max(1, len(members)))
                name = info.filename
                try:
                    if not info.flag_bits & 0x800:
                        name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
                target = dest / name
                if not _is_within(dest, target):
                    continue
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, target.open("wb") as sink:
                    shutil.copyfileobj(source, sink)
        return
    if is_tar:
        try:
            tf = tarfile.open(src)
        except (tarfile.ReadError, tarfile.CompressionError):
            tf = None  # e.g. .tar.zst, which tarfile reads only from Python 3.14: try an external tool
        if tf is not None:
            with tf:
                try:
                    tf.extractall(dest, filter="data")
                except TypeError:  # Python without extraction filters
                    safe = [m for m in tf.getmembers()
                            if _is_within(dest, dest / m.name) and not m.issym() and not m.islnk()]
                    tf.extractall(dest, members=safe)
            return
    single = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}
    if ext in single:
        target = dest / filetypes.stem(src)
        with single[ext](src, "rb") as source, target.open("wb") as sink:
            shutil.copyfileobj(source, sink)
        return
    # 7-Zip would only strip the compression layer of a tar and leave the .tar behind.
    tool = (_tar_tool() if is_tar else None) or external_extractor()
    if not tool:
        raise EngineError(_("Extracting this archive needs 7-Zip (or unrar) to be installed."))
    name = Path(tool[0]).name.lower()
    if name.startswith("7z"):
        cmd = [*tool, f"-o{dest}", str(src)]
    elif name.startswith("unrar"):
        cmd = [*tool, "x", "-o+", str(src), str(dest) + os.sep]
    else:
        cmd = [*tool, "-xf", str(src), "-C", str(dest)]
    proc = run_process(ctx, cmd)
    if proc.returncode != 0:
        raise EngineError(_("Could not extract the archive.") + "\n" + last_lines(proc.stderr or proc.stdout))
    # As tarfile's "data" filter does: no link may lead out of the folder (pack() would copy its target).
    for path in [p for p in dest.rglob("*") if p.is_symlink() and not _is_within(dest, p)]:
        path.unlink()


def _is_tar(path: Path) -> bool:
    try:
        return tarfile.is_tarfile(path)
    except OSError:
        return False


def extract(ctx: Context, src: Path, params: dict | None = None) -> Result:
    from rayonite.naming import output_folder, unique_path

    dest = ctx.claim(unique_path(output_folder(src) / filetypes.stem(src)))
    extract_to(ctx, src, dest)
    # Unwrap a single top-level folder ("Archive/Archive/...").
    children = list(dest.iterdir())
    if len(children) == 1 and children[0].is_dir() and children[0].name == dest.name:
        inner = children[0]
        tmp = dest.with_name(dest.name + ".rayonite-tmp")
        inner.rename(tmp)
        dest.rmdir()
        tmp.rename(dest)
    return Result([dest])


def pack(ctx: Context, sources: list[Path], out: Path, fmt: str) -> Path:
    files: list[tuple[Path, str]] = []
    for src in sources:
        if src.is_dir():
            for path in sorted(src.rglob("*")):
                files.append((path, str(Path(src.name) / path.relative_to(src))))
        else:
            files.append((src, src.name))
    total = max(1, len(files))
    if fmt == "zip":
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for i, (path, arc) in enumerate(files):
                ctx.check()
                ctx.progress(i / total)
                zf.write(path, arc.replace(os.sep, "/"))
        return out
    mode = WRITE_MODES.get(fmt)
    if not mode:
        raise EngineError(_("Unsupported archive format."))
    with tarfile.open(out, mode) as tf:
        for i, (path, arc) in enumerate(files):
            ctx.check()
            ctx.progress(i / total)
            tf.add(path, arc, recursive=False)
    return out


def convert(ctx: Context, src: Path, target: str) -> Result:
    tmp = ctx.temp_dir() / "content"
    extract_to(ctx, src, tmp)
    ctx.progress(0.5)
    out = ctx.out(src, target)
    items = sorted(tmp.iterdir())
    pack(ctx, items, out, target)
    return Result([out])


def zip_files(ctx: Context, files: list[Path], params: dict | None = None) -> Result:
    fmt = (params or {}).get("format", "zip")
    ext = fmt
    if len(files) == 1:
        out = ctx.out(files[0], ext)
    else:
        from rayonite.naming import output_folder, unique_path

        out = ctx.claim(unique_path(output_folder(files[0]) / f"{_('Archive')}.{ext}"))
    pack(ctx, files, out, fmt)
    return Result([out])
