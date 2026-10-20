"""Subtitles: SRT, VTT, ASS/SSA -> SRT, VTT, TXT."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from rayonite import filetypes
from rayonite.engine.base import Context, EngineError, Result
from rayonite.engine.documents import read_text_file
from rayonite.i18n import _

TARGETS = ["srt", "vtt", "txt"]


@dataclass
class Cue:
    start: float
    end: float
    text: str


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    if own == "sub":  # MicroDVD, SubViewer or VobSub: parse() only reads "-->" timings
        return []
    return [t for t in TARGETS if t != own]


_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})")


def _parse_time(value: str) -> float:
    m = _TIME.search(value)
    if not m:
        raise ValueError(value)
    h = int(m.group(1) or 0)
    return h * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4).ljust(3, "0")) / 1000


def parse(src: Path) -> list[Cue]:
    text = read_text_file(src).replace("\r\n", "\n").replace("\r", "\n")
    ext = filetypes.normalized_format(src)
    cues = _parse_ass(text) if ext in ("ass", "ssa") else _parse_timed(text)
    if not cues:
        raise EngineError(_("No subtitles found in this file."))
    return cues


def _parse_timed(text: str) -> list[Cue]:
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = [l for l in block.strip("\n").split("\n")]
        for i, line in enumerate(lines):
            if "-->" in line:
                left, right = line.split("-->", 1)
                try:
                    start, end = _parse_time(left), _parse_time(right)
                except ValueError:
                    break
                body = "\n".join(lines[i + 1:]).strip()
                if body:
                    cues.append(Cue(start, end, body))
                break
    return cues


def _parse_ass(text: str) -> list[Cue]:
    cues = []
    fields: list[str] = []
    section = ""
    for line in text.split("\n"):
        if line.strip().startswith("["):
            section = line.strip().lower()
        elif section not in ("", "[events]"):  # [V4+ Styles] has its own Format line
            continue
        elif line.startswith("Format:"):
            fields = [f.strip().lower() for f in line[7:].split(",")]
        elif line.startswith("Dialogue:") and fields:
            parts = line[9:].split(",", len(fields) - 1)
            data = dict(zip(fields, parts))
            body = re.sub(r"\{[^}]*\}", "", data.get("text", "")).replace("\\N", "\n").replace("\\n", "\n")
            try:
                cues.append(Cue(_parse_ass_time(data["start"]), _parse_ass_time(data["end"]), body.strip()))
            except (KeyError, ValueError):
                continue
    return cues


def _parse_ass_time(value: str) -> float:
    h, m, s = value.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _fmt(t: float, sep: str) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


def write(cues: list[Cue], target: str) -> str:
    if target == "srt":
        return "\n".join(f"{i}\n{_fmt(c.start, ',')} --> {_fmt(c.end, ',')}\n{c.text}\n"
                         for i, c in enumerate(cues, 1))
    if target == "vtt":
        return "WEBVTT\n\n" + "\n".join(f"{_fmt(c.start, '.')} --> {_fmt(c.end, '.')}\n{c.text}\n" for c in cues)
    if target == "txt":
        return "\n".join(_strip_tags(c.text).replace("\n", " ") for c in cues) + "\n"
    raise EngineError(_("Unsupported conversion."))


def convert(ctx: Context, src: Path, target: str) -> Result:
    cues = parse(src)
    out = ctx.out(src, target)
    out.write_text(write(cues, target.lower()), encoding="utf-8")
    return Result([out])
