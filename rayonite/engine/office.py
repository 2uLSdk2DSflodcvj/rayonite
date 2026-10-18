"""Optional LibreOffice bridge for high-fidelity office conversions."""

from __future__ import annotations

import shutil
import sys
import threading
from functools import lru_cache
from pathlib import Path

from rayonite.config import config_dir, settings
from rayonite.engine.base import Context, EngineError, last_lines, run_process
from rayonite.i18n import _

_lock = threading.Lock()


@lru_cache(maxsize=None)
def soffice_exe() -> str | None:
    custom = settings().get("soffice_path")
    if custom and Path(custom).is_file():
        return custom
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    if sys.platform == "win32":
        for base in (Path("C:/Program Files/LibreOffice"), Path("C:/Program Files (x86)/LibreOffice")):
            candidate = base / "program" / "soffice.exe"
            if candidate.is_file():
                return str(candidate)
    else:
        for candidate in (Path("/opt/libreoffice/program/soffice"), Path("/usr/lib/libreoffice/program/soffice"),
                          Path("/snap/bin/libreoffice")):
            if candidate.is_file():
                return str(candidate)
    return None


def available() -> bool:
    return soffice_exe() is not None


def convert(ctx: Context, src: Path, fmt: str, filter_spec: str | None = None) -> Path:
    """Convert with LibreOffice into a temp folder and return the produced file."""
    exe = soffice_exe()
    if not exe:
        raise EngineError(_("This conversion needs LibreOffice to be installed."))
    outdir = ctx.temp_dir()
    profile = config_dir() / "libreoffice-profile"
    target = f"{fmt}:{filter_spec}" if filter_spec else fmt
    cmd = [exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nolockcheck",
           "--nodefault", "--nofirststartwizard", "--convert-to", target, "--outdir", str(outdir), str(src)]
    ctx.progress(0.1)
    with _lock:  # one LibreOffice process per profile at a time
        proc = run_process(ctx, cmd, timeout=600)
    produced = [p for p in outdir.iterdir() if p.is_file()]
    if proc.returncode != 0 or not produced:
        detail = last_lines(proc.stderr) or last_lines(proc.stdout)
        raise EngineError(_("LibreOffice could not convert this file.") + (f"\n{detail}" if detail else ""))
    ctx.progress(0.9)
    return produced[0]
