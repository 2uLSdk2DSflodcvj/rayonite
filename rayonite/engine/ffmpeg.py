"""Locating and driving ffmpeg / ffprobe."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from rayonite.config import settings
from rayonite.engine.base import NO_WINDOW, Context, EngineError, last_lines, system_env
from rayonite.i18n import _

EXE = ".exe" if sys.platform == "win32" else ""


def bundle_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        dirs += [exe_dir / "ffmpeg" / "bin", exe_dir, exe_dir / "bin"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs += [Path(meipass) / "ffmpeg" / "bin", Path(meipass), Path(meipass) / "bin"]
    root = Path(__file__).resolve().parents[2]
    dirs += [root / "packaging" / "ffmpeg" / "bin", root / "bin"]
    return dirs


def tool_env() -> dict:
    """Environment for ffmpeg: a bundled shared build (…/ffmpeg/bin) finds its libraries in …/ffmpeg/lib."""
    exe = find_tool("ffmpeg")
    lib = None
    if exe:
        parent = Path(exe).parent
        if parent.name == "bin" and parent.parent.name == "ffmpeg":
            lib = parent.parent / "lib"
    return system_env(lib)


@lru_cache(maxsize=None)
def find_tool(name: str) -> str | None:
    if name == "ffprobe" and os.environ.get("RAYONITE_NO_FFPROBE"):
        return None  # exercise the `ffmpeg -i` parser (packaged builds ship ffmpeg only)
    custom = settings().get("ffmpeg_path")
    if name == "ffmpeg" and custom and Path(custom).is_file():
        return custom
    if name == "ffprobe" and custom:
        sibling = Path(custom).with_name("ffprobe" + EXE)
        if sibling.is_file():
            return str(sibling)
    for folder in bundle_dirs():
        candidate = folder / (name + EXE)
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None
    return None


def ffmpeg_exe() -> str:
    exe = find_tool("ffmpeg")
    if not exe:
        raise EngineError(_("FFmpeg was not found. Install it or set its path in Settings."))
    return exe


@lru_cache(maxsize=None)
def encoders() -> frozenset[str]:
    try:
        out = subprocess.run([ffmpeg_exe(), "-hide_banner", "-encoders"], capture_output=True, env=tool_env(),
                             text=True, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, timeout=20).stdout
    except Exception:
        return frozenset()
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            names.add(parts[1])
    return frozenset(names)


def has_encoder(name: str) -> bool:
    enc = encoders()
    return not enc or name in enc  # unknown list: optimistic


@dataclass
class MediaInfo:
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    vcodec: str = ""
    acodec: str = ""
    audio_streams: int = 0
    video_streams: int = 0
    sample_rate: int = 0
    channels: int = 0
    bit_rate: int = 0
    rotation: int = 0
    pix_fmt: str = ""
    sample_fmt: str = ""
    tags: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    @property
    def has_video(self) -> bool:
        return self.video_streams > 0

    @property
    def has_audio(self) -> bool:
        return self.audio_streams > 0


def _parse_rate(value: str) -> float:
    try:
        if "/" in value:
            num, den = value.split("/")
            return float(num) / float(den) if float(den) else 0.0
        return float(value)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe(path: Path) -> MediaInfo:
    info = None
    ffprobe = find_tool("ffprobe")
    if ffprobe:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                capture_output=True, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, timeout=60,
                env=tool_env(),
            )
            if out.returncode == 0:
                info = _from_ffprobe(json.loads(out.stdout.decode("utf-8", "replace")))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if info is None:
        info = _probe_with_ffmpeg(path)
    if info.duration <= 0 and (info.has_video or info.has_audio):
        # Live recordings (browser MediaRecorder WebM, piped muxes) carry no duration: read the file through.
        info.duration = measure_duration(path)
    return info


_TIME_RE = re.compile(r"time=\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def measure_duration(path: Path) -> float:
    """Duration found by remuxing every packet to nowhere (no decoding, so it is quick)."""
    try:
        out = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v?",
                              "-map", "0:a?", "-c", "copy", "-f", "null", "-"],
                             capture_output=True, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                             timeout=300, env=tool_env())
    except (OSError, subprocess.TimeoutExpired, EngineError):
        return 0.0
    times = _TIME_RE.findall(out.stderr.decode("utf-8", "replace"))
    if not times:
        return 0.0
    h, m, s = times[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


def _from_ffprobe(data: dict) -> MediaInfo:
    info = MediaInfo(raw=data)
    fmt = data.get("format", {})
    info.duration = float(fmt.get("duration") or 0)
    info.bit_rate = int(fmt.get("bit_rate") or 0)
    info.tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        disposition = stream.get("disposition") or {}
        if kind == "video" and not disposition.get("attached_pic"):
            info.video_streams += 1
            if info.video_streams == 1:
                info.vcodec = stream.get("codec_name", "")
                info.width = int(stream.get("width") or 0)
                info.height = int(stream.get("height") or 0)
                info.pix_fmt = stream.get("pix_fmt", "")
                info.fps = _parse_rate(stream.get("avg_frame_rate") or "") or _parse_rate(stream.get("r_frame_rate") or "")
                rotation = 0
                for side in stream.get("side_data_list") or []:
                    if "rotation" in side:
                        rotation = int(float(side["rotation"]))
                if not rotation and (stream.get("tags") or {}).get("rotate"):
                    rotation = -int(float(stream["tags"]["rotate"]))
                info.rotation = rotation % 360
                if info.rotation in (90, 270):
                    info.width, info.height = info.height, info.width
                if not info.duration:
                    info.duration = float(stream.get("duration") or 0)
        elif kind == "audio":
            info.audio_streams += 1
            if info.audio_streams == 1:
                info.acodec = stream.get("codec_name", "")
                info.sample_rate = int(stream.get("sample_rate") or 0)
                info.channels = int(stream.get("channels") or 0)
                info.sample_fmt = stream.get("sample_fmt", "")
                if not info.duration:
                    info.duration = float(stream.get("duration") or 0)
    return info


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_BITRATE_RE = re.compile(r"bitrate:\s*(\d+)\s*kb/s")
_SIZE_RE = re.compile(r"^(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?) fps")
_HZ_RE = re.compile(r"(\d+) Hz")


def _split_top(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, current = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


_LAYOUT_CHANNELS = {"mono": 1, "stereo": 2, "2.1": 3, "3.0": 3, "3.0(back)": 3, "quad": 4, "quad(side)": 4,
                    "4.0": 4, "4.1": 5, "5.0": 5, "5.0(side)": 5, "5.1": 6, "5.1(side)": 6, "6.0": 6,
                    "6.0(front)": 6, "hexagonal": 6, "6.1": 7, "6.1(back)": 7, "6.1(front)": 7, "7.0": 7,
                    "7.0(front)": 7, "7.1": 8, "7.1(wide)": 8, "7.1(wide-side)": 8, "octagonal": 8}


def _channel_count(field: str) -> int:
    """'2 channels', 'stereo', '5.1(side)'… as printed by `ffmpeg -i` → number of channels."""
    m = re.match(r"(\d+) channels", field)
    if m:
        return int(m.group(1))
    layout = field.split()[0] if field else ""
    return _LAYOUT_CHANNELS.get(layout, _LAYOUT_CHANNELS.get(layout.split("(")[0], 0))


def _probe_with_ffmpeg(path: Path) -> MediaInfo:
    try:
        out = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True,
                             creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, timeout=60, env=tool_env())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EngineError(str(exc))
    text = out.stderr.decode("utf-8", "replace")
    info = MediaInfo()
    m = _DURATION_RE.search(text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = _BITRATE_RE.search(text)
    if m:
        info.bit_rate = int(m.group(1)) * 1000
    in_metadata = False
    for line in text.splitlines():
        stripped = line.strip()
        if "Video:" in line and "Stream #" in line:
            in_metadata = False
            if "attached pic" in line:
                continue
            info.video_streams += 1
            if info.video_streams == 1:
                parts = _split_top(line.split("Video:", 1)[1])
                if parts:
                    info.vcodec = parts[0].split()[0]
                if len(parts) > 1:
                    info.pix_fmt = parts[1].split("(")[0].strip()
                for part in parts[1:]:
                    sm = _SIZE_RE.match(part)
                    if sm:
                        info.width, info.height = int(sm.group(1)), int(sm.group(2))
                        break
                fm = _FPS_RE.search(line)
                if fm:
                    info.fps = float(fm.group(1))
        elif "Audio:" in line and "Stream #" in line:
            in_metadata = False
            info.audio_streams += 1
            if info.audio_streams == 1:
                parts = _split_top(line.split("Audio:", 1)[1])
                if parts:
                    info.acodec = parts[0].split()[0]
                hz = _HZ_RE.search(line)
                if hz:
                    info.sample_rate = int(hz.group(1))
                info.channels = _channel_count(parts[2] if len(parts) > 2 else "")
                if len(parts) > 3:
                    info.sample_fmt = parts[3].split()[0]
        elif "displaymatrix: rotation of" in line:
            try:
                info.rotation = int(round(float(line.rsplit("of", 1)[1].split()[0]))) % 360
                if info.rotation in (90, 270) and info.video_streams == 1:
                    info.width, info.height = info.height, info.width
            except (ValueError, IndexError):
                pass
        elif stripped.startswith("Metadata:") and line.startswith("  Metadata"):
            in_metadata = True
        elif in_metadata and ":" in stripped and line.startswith("    ") and not line.startswith("      "):
            key, _sep, value = stripped.partition(":")
            info.tags.setdefault(key.strip().lower(), value.strip())
        elif not line.startswith("    "):
            in_metadata = False
    if not info.video_streams and not info.audio_streams:
        raise EngineError(_("This file does not contain audio or video."))
    return info


def run(ctx: Context | None, args: list[str], duration: float = 0.0, *,
        progress_from: float = 0.0, progress_to: float = 1.0) -> None:
    """Run ffmpeg with progress reporting through the context."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
           "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=tool_env())
    if ctx:
        ctx.attach(proc)
    err_chunks: list[bytes] = []

    def drain() -> None:
        assert proc.stderr is not None
        for chunk in iter(lambda: proc.stderr.read(4096), b""):
            err_chunks.append(chunk)
            if len(err_chunks) > 200:
                del err_chunks[:100]

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    span = progress_to - progress_from
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("ascii", "ignore").strip()
            if ctx and duration > 0 and (line.startswith("out_time_us=") or line.startswith("out_time_ms=")):
                try:
                    seconds = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                ctx.progress(progress_from + span * min(0.999, seconds / duration))
        proc.wait()
        reader.join(timeout=2)
    finally:
        if ctx:
            ctx.detach(proc)
    if ctx:
        ctx.check()
    if proc.returncode != 0:
        detail = last_lines(b"".join(err_chunks)) or f"exit code {proc.returncode}"
        raise EngineError(_("FFmpeg failed:") + "\n" + detail)
    if ctx:
        ctx.progress(progress_to)


def capture(args: list[str], timeout: float = 120) -> bytes:
    """Run ffmpeg and return stdout bytes (for frames, waveforms...)."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", *args]
    out = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW,
                         stdin=subprocess.DEVNULL, timeout=timeout, env=tool_env())
    if out.returncode != 0 and not out.stdout:
        raise EngineError(last_lines(out.stderr) or "ffmpeg error")
    return out.stdout


def format_time(seconds: float, precise: bool = False) -> str:
    seconds = max(0.0, seconds)
    if precise:
        # Round once, to hundredths, so 59.996 s reads 1:00.00 rather than 0:60.00.
        cs = int(round(seconds * 100))
        h, rem = divmod(cs, 360000)
        m, rem = divmod(rem, 6000)
        sec = f"{rem / 100:05.2f}"
    else:
        h, rem = divmod(int(seconds), 3600)
        m, s = divmod(rem, 60)
        sec = f"{s:02d}"
    return f"{h}:{m:02d}:{sec}" if h else f"{m}:{sec}"
