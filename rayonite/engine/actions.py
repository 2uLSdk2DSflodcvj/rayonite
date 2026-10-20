"""File actions that don't transform content: reveal, terminal, duplicate, checksum..."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from rayonite import filetypes
from rayonite.engine.base import Context, EngineError, Result, system_env
from rayonite.i18n import _
from rayonite.naming import unique_path


def _spawn(cmd: list[str], cwd: str | None = None) -> bool:
    try:
        subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=sys.platform != "win32", env=system_env())
        return True
    except OSError:
        return False


def reveal(paths: list[Path]) -> None:
    """Show files selected in the system file manager."""
    if not paths:
        return
    if sys.platform == "win32":
        target = paths[0]
        subprocess.Popen(["explorer", "/select,", str(target)])
        return
    uris = [p.resolve().as_uri() for p in paths]
    try:
        out = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
             "--object-path", "/org/freedesktop/FileManager1",
             "--method", "org.freedesktop.FileManager1.ShowItems", "[" + ",".join(f"'{u}'" for u in uris) + "]", ""],
            capture_output=True, timeout=5, env=system_env())
        if out.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage

        msg = QDBusMessage.createMethodCall("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                                            "org.freedesktop.FileManager1", "ShowItems")
        msg.setArguments([uris, ""])
        reply = QDBusConnection.sessionBus().call(msg)
        if reply.type() != QDBusMessage.MessageType.ErrorMessage:
            return
    except Exception:
        pass
    folder = paths[0] if paths[0].is_dir() else paths[0].parent
    open_path(folder)


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        _spawn(["xdg-open", str(path)])


TERMINALS_LINUX = [
    ("x-terminal-emulator", []),
    ("gnome-terminal", ["--working-directory={dir}"]),
    ("kgx", ["--working-directory={dir}"]),
    ("konsole", ["--workdir", "{dir}"]),
    ("xfce4-terminal", ["--working-directory={dir}"]),
    ("mate-terminal", ["--working-directory={dir}"]),
    ("tilix", ["--working-directory={dir}"]),
    ("terminator", ["--working-directory={dir}"]),
    ("kitty", ["--directory", "{dir}"]),
    ("alacritty", ["--working-directory", "{dir}"]),
    ("wezterm", ["start", "--cwd", "{dir}"]),
    ("foot", ["--working-directory={dir}"]),
    ("xterm", []),
]


def open_terminal(path: Path) -> None:
    folder = path if path.is_dir() else path.parent
    if sys.platform == "win32":
        # The folder goes through cwd only: wt splits its arguments at ';' and PowerShell would parse quotes.
        wt = shutil.which("wt")
        if wt and _spawn([wt, "-d", "."], cwd=str(folder)):
            return
        ps = shutil.which("pwsh") or shutil.which("powershell")
        if ps:
            subprocess.Popen([ps, "-NoExit"], creationflags=subprocess.CREATE_NEW_CONSOLE, cwd=str(folder))
            return
        subprocess.Popen(["cmd", "/K"], creationflags=subprocess.CREATE_NEW_CONSOLE, cwd=str(folder))
        return
    preferred = os.environ.get("TERMINAL")
    candidates = ([(preferred, [])] if preferred else []) + TERMINALS_LINUX
    for exe, args in candidates:
        found = shutil.which(exe)
        if found and _spawn([found, *[a.format(dir=folder) for a in args]], cwd=str(folder)):
            return
    raise EngineError(_("No terminal application was found."))


def duplicate(ctx: Context, src: Path, params: dict | None = None) -> Result:
    ext = filetypes.extension(src)
    target = unique_path(src.with_name(f"{filetypes.stem(src)} {_('copy')}" + (f".{ext}" if ext else "")))
    ctx.claim(target)
    if src.is_dir():
        shutil.copytree(src, target)
    else:
        shutil.copy2(src, target)
    return Result([target])


def move_to(ctx: Context, files: list[Path], params: dict) -> Result:
    dest = Path(params["folder"])
    if not dest.is_dir():
        raise EngineError(_("The destination folder does not exist."))
    moved = []
    for i, src in enumerate(files):
        ctx.check()
        ctx.progress(i / len(files))
        target = unique_path(dest / src.name)
        shutil.move(str(src), str(target))
        moved.append(target)
    return Result(moved)


def copy_to(ctx: Context, files: list[Path], params: dict) -> Result:
    dest = Path(params["folder"])
    copied = []
    for i, src in enumerate(files):
        ctx.check()
        ctx.progress(i / len(files))
        target = ctx.claim(unique_path(dest / src.name))
        if src.is_dir():
            shutil.copytree(src, target)
        else:
            shutil.copy2(src, target)
        copied.append(target)
    return Result(copied)


def checksum(ctx: Context, files: list[Path], params: dict | None = None) -> Result:
    lines = []
    total = sum(f.stat().st_size for f in files if f.is_file()) or 1
    done = 0
    for src in files:
        if not src.is_file():
            continue
        h = hashlib.sha256()
        with src.open("rb") as fh:
            while chunk := fh.read(1 << 20):
                ctx.check()
                h.update(chunk)
                done += len(chunk)
                ctx.progress(done / total)
        lines.append(f"{h.hexdigest()}  {src.name}")
    if not lines:
        raise EngineError(_("Nothing to hash."))
    text = "\n".join(lines)
    first = lines[0].split()[0]
    return Result(message="SHA-256 " + _("copied:") + f" {first[:16]}…", copy_text=text if len(lines) > 1 else first)
