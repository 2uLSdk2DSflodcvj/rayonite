"""Desktop integration: start at login, 'Open with' / context menus, launcher entries."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from rayonite import filetypes
from rayonite.engine.base import system_env
from rayonite.i18n import _
from rayonite.platform import IS_LINUX, IS_WINDOWS

APP_KEY = "Rayonite"


def launch_command() -> list[str]:
    """How to start this very installation of Rayonite."""
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return [appimage]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    python = sys.executable
    if IS_WINDOWS:
        pythonw = Path(python).with_name("pythonw.exe")
        if pythonw.exists():
            python = str(pythonw)
    return [python, "-m", "rayonite"]


def _quoted(cmd: list[str]) -> str:
    if IS_WINDOWS:
        return subprocess.list2cmdline(cmd)
    return " ".join(shlex.quote(c) for c in cmd)


def _desktop_exec(cmd: list[str]) -> str:
    """Exec= value per the Desktop Entry spec: each argument double-quoted, then key-file escaped, % doubled."""
    if "%" in cmd[0]:  # GLib looks the program up before turning %% back into %
        cmd = ["sh", "-c", 'exec "$0" "$@"', *cmd]
    quoted = ('"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"' for arg in cmd)
    return " ".join(q.replace("\\", "\\\\").replace("%", "%%") for q in quoted)


def _icon_path() -> str:
    from rayonite.ui.theme import ASSETS

    for candidate in (ASSETS / "rayonite.ico", ASSETS / "rayonite.png"):
        if candidate.exists():
            return str(candidate)
    return ""


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SHELL_KEYS = [r"Software\Classes\*\shell\Rayonite", r"Software\Classes\Directory\shell\Rayonite"]


def _win_set_autostart(enabled: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, _quoted(launch_command() + ["--background"]))
        else:
            try:
                winreg.DeleteValue(key, APP_KEY)
            except FileNotFoundError:
                pass


def _win_autostart_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_KEY)
            return True
    except OSError:
        return False


def _win_install_menu() -> None:
    import winreg

    cmd = launch_command()
    exe = cmd[0]
    for path in SHELL_KEYS:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _("Open with Rayonite"))
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, _icon_path() or exe)
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + r"\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _quoted(cmd) + ' "%1"')
    # "Send to" passes every selected file in one go.
    sendto = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo" / "Rayonite.lnk"
    def ps(value) -> str:  # PowerShell single-quoted literal
        return "'" + str(value).replace("'", "''") + "'"

    target, args = cmd[0], subprocess.list2cmdline(cmd[1:])
    script = (f"$s=(New-Object -COM WScript.Shell).CreateShortcut({ps(sendto)});$s.TargetPath={ps(target)};"
              f"$s.Arguments={ps(args)};$s.IconLocation={ps(_icon_path() or target)};$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=30)


def _win_remove_menu() -> None:
    import winreg

    for path in SHELL_KEYS:
        for sub in (path + r"\command", path):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass
    sendto = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo" / "Rayonite.lnk"
    sendto.unlink(missing_ok=True)


def _win_menu_installed() -> bool:
    import winreg

    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, SHELL_KEYS[0]).Close()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Linux
# ---------------------------------------------------------------------------

def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default)


def _mime_types() -> list[str]:
    import mimetypes

    mimetypes.init()
    types = {"inode/directory"}
    for exts in filetypes._EXTENSIONS.values():
        for ext in exts:
            mt = mimetypes.types_map.get("." + ext)
            if mt:
                types.add(mt)
    types.update({"image/heic", "image/heif", "image/avif", "image/webp", "video/x-matroska", "audio/flac",
                  "audio/x-flac", "audio/ogg", "audio/opus", "application/epub+zip", "text/markdown",
                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                  "application/vnd.oasis.opendocument.text", "application/x-7z-compressed", "application/vnd.rar",
                  "application/x-subrip", "text/vtt"})
    return sorted(types)


def _desktop_entry(extra_args: str = "%F", autostart: bool = False) -> str:
    cmd = _desktop_exec(launch_command())
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=Rayonite",
        "GenericName=" + _("File converter"),
        "Comment=" + _("Convert and edit files by dragging them onto a wheel"),
        f"Exec={cmd} {extra_args}".strip(),
        "Icon=rayonite",
        "Terminal=false",
        "Categories=Utility;Graphics;AudioVideo;Office;",
        "StartupNotify=false",
        "StartupWMClass=rayonite",
    ]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
    else:
        lines.append("MimeType=" + ";".join(_mime_types()) + ";")
        lines.append("Keywords=convert;converter;compress;crop;cut;trim;pdf;video;image;")
    return "\n".join(lines) + "\n"


def _linux_install_icon() -> None:
    from rayonite.ui import appicon

    for size in (64, 128, 256):
        folder = _xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor" / f"{size}x{size}" / "apps"
        folder.mkdir(parents=True, exist_ok=True)
        appicon.render(size).save(str(folder / "rayonite.png"))


def _linux_menu_paths() -> dict[str, Path]:
    data = _xdg("XDG_DATA_HOME", ".local/share")
    return {
        "desktop": data / "applications" / "rayonite.desktop",
        "nautilus": data / "nautilus" / "scripts" / "Rayonite",
        "nemo": data / "nemo" / "actions" / "rayonite.nemo_action",
        "caja": Path.home() / ".config" / "caja" / "scripts" / "Rayonite",
        "dolphin6": data / "kio" / "servicemenus" / "rayonite.desktop",
        "dolphin5": data / "kservices5" / "ServiceMenus" / "rayonite.desktop",
    }


def _linux_install_menu() -> None:
    _linux_install_icon()
    paths = _linux_menu_paths()
    cmd, exec_cmd = _quoted(launch_command()), _desktop_exec(launch_command())
    paths["desktop"].parent.mkdir(parents=True, exist_ok=True)
    paths["desktop"].write_text(_desktop_entry(), encoding="utf-8")
    script = f"#!/bin/sh\n# Rayonite: open the selected files in the wheel\nexec {cmd} \"$@\"\n"
    for key in ("nautilus", "caja"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
        paths[key].write_text(script, encoding="utf-8")
        paths[key].chmod(0o755)
    paths["nemo"].parent.mkdir(parents=True, exist_ok=True)
    paths["nemo"].write_text(
        "[Nemo Action]\nName=Rayonite\nComment=" + _("Open with Rayonite") + f"\nExec={exec_cmd} %F\n"
        "Icon-Name=rayonite\nSelection=notnone\nExtensions=any;\n", encoding="utf-8")
    service = ("[Desktop Entry]\nType=Service\nMimeType=all/allfiles;inode/directory;\nActions=rayonite;\n"
               "X-KDE-ServiceTypes=KonqPopupMenu/Plugin\nX-KDE-Priority=TopLevel\n\n"
               "[Desktop Action rayonite]\nName=" + _("Open with Rayonite") + f"\nIcon=rayonite\nExec={exec_cmd} %F\n")
    for key in ("dolphin6", "dolphin5"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
        paths[key].write_text(service, encoding="utf-8")
        paths[key].chmod(0o755)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(paths["desktop"].parent)], capture_output=True,
                       env=system_env())


def _linux_remove_menu() -> None:
    for path in _linux_menu_paths().values():
        path.unlink(missing_ok=True)


def _linux_autostart_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "autostart" / "rayonite.desktop"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def set_autostart(enabled: bool) -> None:
    if IS_WINDOWS:
        _win_set_autostart(enabled)
    elif IS_LINUX:
        path = _linux_autostart_path()
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_desktop_entry("--background", autostart=True), encoding="utf-8")
        else:
            path.unlink(missing_ok=True)


def autostart_enabled() -> bool:
    if IS_WINDOWS:
        return _win_autostart_enabled()
    if IS_LINUX:
        return _linux_autostart_path().exists()
    return False


def install_menu() -> None:
    if IS_WINDOWS:
        _win_install_menu()
    elif IS_LINUX:
        _linux_install_menu()


def remove_menu() -> None:
    if IS_WINDOWS:
        _win_remove_menu()
    elif IS_LINUX:
        _linux_remove_menu()


def menu_installed() -> bool:
    if IS_WINDOWS:
        return _win_menu_installed()
    if IS_LINUX:
        return _linux_menu_paths()["desktop"].exists()
    return False


def tool_status() -> list[tuple[str, str | None, str]]:
    """(name, path or None, purpose) for helper programs."""
    from rayonite.engine import archives, ffmpeg, images, office

    return [
        ("FFmpeg", ffmpeg.find_tool("ffmpeg"), _("audio & video")),
        ("LibreOffice", office.soffice_exe(), _("best-quality office documents (DOCX/ODT/PPTX → PDF)")),
        ("7-Zip", archives.seven_zip(), _("7Z and RAR archives")),
        ("Tesseract", images.tesseract_exe(), _("text recognition (image → TXT)")),
    ]
