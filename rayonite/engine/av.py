"""Audio & video conversion and tools, powered by ffmpeg."""

from __future__ import annotations

from pathlib import Path

from rayonite import filetypes
from rayonite.config import settings
from rayonite.engine import ffmpeg
from rayonite.engine.base import Context, EngineError, Result
from rayonite.i18n import _, suffix

VIDEO_TARGETS = ["mp4", "mov", "mkv", "webm", "gif", "mp3", "m4a", "avi", "wmv", "wav", "flac"]
AUDIO_TARGETS = ["mp3", "m4a", "wav", "flac", "ogg", "opus", "aiff", "wma", "aac"]
AUDIO_FORMATS = set(AUDIO_TARGETS)

# Codecs each container can hold without re-encoding.
VIDEO_COPY = {
    "mp4": {"h264", "hevc", "av1", "mpeg4", "vp9"},
    "mov": {"h264", "hevc", "prores", "mjpeg", "mpeg4"},
    "mkv": None,  # anything
    "webm": {"vp8", "vp9", "av1"},
    "avi": {"mpeg4", "mjpeg", "msmpeg4v3"},
    "wmv": {"wmv1", "wmv2"},
}
AUDIO_COPY = {
    "mp4": {"aac", "mp3", "alac", "ac3", "eac3", "opus", "flac"},
    "mov": {"aac", "mp3", "alac", "pcm_s16le", "pcm_s16be", "pcm_s24le", "ac3"},
    "mkv": None,
    "webm": {"opus", "vorbis"},
    "avi": {"mp3", "ac3", "pcm_s16le"},
    "wmv": {"wmav1", "wmav2"},
}
AUDIO_TARGET_CODEC = {
    "mp3": "mp3", "m4a": "aac", "aac": "aac", "wav": "pcm_s16le", "flac": "flac", "ogg": "vorbis",
    "opus": "opus", "aiff": "pcm_s16be", "wma": "wmav2",
}


def _container(target: str) -> str:
    return {"m4v": "mp4"}.get(target, target)


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    cat = filetypes.category(path)
    if cat == filetypes.AUDIO:
        return [t for t in AUDIO_TARGETS if t != own]
    return [t for t in VIDEO_TARGETS if t != own]


# ---------------------------------------------------------------------------
# Encoder argument builders
# ---------------------------------------------------------------------------

def _high_resolution(info: ffmpeg.MediaInfo | None) -> bool:
    """Does the source carry more than 16 bits per sample (worth keeping in WAV/AIFF)?"""
    if info is None:
        return False
    if info.acodec.startswith(("pcm_s24", "pcm_s32", "pcm_f32", "pcm_f64")):
        return True
    return info.sample_fmt in ("s32", "s32p", "flt", "fltp", "dbl", "dblp") and info.acodec in (
        "flac", "alac", "wavpack")


def audio_args(target: str, bitrate: int | None = None, info: ffmpeg.MediaInfo | None = None) -> list[str]:
    br = int(bitrate or settings().get("audio_bitrate") or 256)
    if target == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", f"{min(br, 320)}k"]
    if target in ("m4a", "aac", "mp4", "mov", "mkv"):
        return ["-c:a", "aac", "-b:a", f"{br}k"]
    if target == "wav":
        return ["-c:a", "pcm_s24le" if _high_resolution(info) else "pcm_s16le"]
    if target == "flac":
        return ["-c:a", "flac", "-compression_level", "8"]
    if target == "ogg":
        return ["-c:a", "libvorbis", "-b:a", f"{bitrate}k"] if bitrate else ["-c:a", "libvorbis", "-q:a", "6"]
    if target in ("opus", "webm"):
        args = ["-c:a", "libopus", "-b:a", f"{min(br, 192) if target == 'opus' else 128}k", "-vbr", "on"]
        # libopus rejects surround layouts such as 5.1(side) from AC-3/DTS: downmix to stereo.
        if info is None or not 0 < info.channels <= 2:
            args += ["-ac", "2"]
        return args
    if target == "aiff":
        return ["-c:a", "pcm_s24be" if _high_resolution(info) else "pcm_s16be"]
    if target in ("wma", "wmv"):
        # WMA v2 holds at most two channels.
        return ["-c:a", "wmav2", "-b:a", f"{min(br, 192)}k", "-ac", "2"]
    if target == "avi":
        return ["-c:a", "libmp3lame", "-b:a", "192k"]
    raise EngineError(_("Unsupported audio format: {fmt}").format(fmt=target.upper()))


def video_args(target: str, *, crf: int | None = None, preset: str | None = None) -> list[str]:
    s = settings()
    crf = int(crf if crf is not None else s.get("video_crf") or 20)
    preset = preset or s.get("video_preset") or "medium"
    even = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    if target in ("mp4", "mov", "mkv", "m4v"):
        return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", *even]
    if target == "webm":
        return ["-c:v", "libvpx-vp9", "-crf", str(min(63, crf + 12)), "-b:v", "0", "-row-mt", "1",
                "-deadline", "good", "-cpu-used", "4", "-pix_fmt", "yuv420p", *even]
    if target == "avi":
        return ["-c:v", "mpeg4", "-vtag", "xvid", "-q:v", "3", *even]
    if target == "wmv":
        return ["-c:v", "wmv2", "-q:v", "3", *even]
    raise EngineError(_("Unsupported video format: {fmt}").format(fmt=target.upper()))


def _container_flags(target: str) -> list[str]:
    if target in ("mp4", "mov", "m4v", "m4a"):
        return ["-movflags", "+faststart"]
    return []


def _encoder_for_codecs(target: str) -> list[str]:
    """Video encoder args matching a container, without the scale filter."""
    args = video_args(target)
    if "-vf" in args:
        i = args.index("-vf")
        del args[i:i + 2]
    return args


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    info = ffmpeg.probe(src)
    ctx.check()
    if target in AUDIO_FORMATS:
        return Result([to_audio(ctx, src, target, info)])
    if target == "gif":
        return Result([to_gif(ctx, src, info)])
    return Result([to_video(ctx, src, target, info)])


def to_audio(ctx: Context, src: Path, target: str, info: ffmpeg.MediaInfo, out: Path | None = None) -> Path:
    if not info.has_audio:
        raise EngineError(_("This file has no audio track."))
    out = out or ctx.out(src, target)
    args = ["-i", str(src), "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "0"]
    if AUDIO_TARGET_CODEC.get(target) == info.acodec and target not in ("wav", "aiff"):
        args += ["-c:a", "copy"]
    else:
        args += audio_args(target, info=info)
    if target == "aac":
        args += ["-f", "adts"]
    if target == "m4a":
        args += ["-f", "ipod"]
    ffmpeg.run(ctx, [*args, *_container_flags(target), str(out)], info.duration)
    return out


def to_video(ctx: Context, src: Path, target: str, info: ffmpeg.MediaInfo, out: Path | None = None) -> Path:
    if not info.has_video:
        raise EngineError(_("This file has no video track."))
    out = out or ctx.out(src, target)
    container = _container(target)
    vset, aset = VIDEO_COPY.get(container), AUDIO_COPY.get(container)
    copy_v = settings().get("prefer_remux") and (vset is None or info.vcodec in vset) and info.pix_fmt in (
        "", "yuv420p", "yuvj420p", "yuv420p10le", "nv12") and info.vcodec not in ("", "gif")
    copy_a = info.has_audio and (aset is None or info.acodec in aset)
    base = ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-map_metadata", "0"]
    if copy_v:
        vargs = ["-c:v", "copy"]
        if container in ("mp4", "mov") and info.vcodec == "hevc":
            vargs += ["-tag:v", "hvc1"]
    else:
        vargs = video_args(container)
    if not info.has_audio:
        aargs: list[str] = []
    elif copy_a:
        aargs = ["-c:a", "copy"]
    else:
        aargs = audio_args(container, info=info)
    try:
        ffmpeg.run(ctx, [*base, *vargs, *aargs, *_container_flags(container), str(out)], info.duration)
    except EngineError:
        if not (copy_v or copy_a):
            raise
        ctx.check()
        # Stream copy failed (odd codec/container combination): re-encode everything.
        aargs = audio_args(container, info=info) if info.has_audio else []
        ffmpeg.run(ctx, [*base, *video_args(container), *aargs, *_container_flags(container), str(out)],
                   info.duration)
    return out


def to_gif(ctx: Context, src: Path, info: ffmpeg.MediaInfo, out: Path | None = None,
           start: float | None = None, end: float | None = None) -> Path:
    s = settings()
    fps = int(s.get("gif_fps") or 15)
    width = int(s.get("gif_width") or 640)
    out = out or ctx.out(src, "gif")
    pre: list[str] = []
    duration = info.duration
    if start is not None:
        pre += ["-ss", f"{start:.3f}"]
    if start is not None and end is not None:
        pre += ["-t", f"{end - start:.3f}"]
        duration = end - start
    graph = (f"fps={fps},scale='min({width},iw)':-1:flags=lanczos,split[a][b];"
             f"[a]palettegen=max_colors=256:stats_mode=diff[p];"
             f"[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle")
    ffmpeg.run(ctx, [*pre, "-i", str(src), "-filter_complex", graph, "-loop", "0", str(out)], duration)
    return out


def animated_image_to_video(ctx: Context, src: Path, target: str) -> Result:
    out = ctx.out(src, target)
    if filetypes.extension(src) == "webp":
        # ffmpeg cannot decode animated WebP; go through GIF first.
        from PIL import Image

        tmp = ctx.temp_dir() / "anim.gif"
        with Image.open(src) as im:
            im.save(tmp, "GIF", save_all=True, loop=0, disposal=2)
        src = tmp
    info = ffmpeg.probe(src)
    vargs = video_args(target)
    i = vargs.index("-vf")
    vargs[i + 1] = "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    ffmpeg.run(ctx, ["-i", str(src), *vargs, "-an", *_container_flags(target), str(out)], info.duration)
    return Result([out])


# ---------------------------------------------------------------------------
# Cutting (the video/audio cutter)
# ---------------------------------------------------------------------------

def normalise_segments(segments: list, duration: float) -> list[tuple[float, float]]:
    cleaned = []
    for seg in segments:
        start, end = float(seg[0]), float(seg[1])
        start = max(0.0, min(start, duration or start))
        end = max(start, min(end, duration or end))
        if end - start >= 0.04:
            cleaned.append((start, end))
    cleaned.sort()
    merged: list[tuple[float, float]] = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1] + 1e-3:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def cut(ctx: Context, src: Path, params: dict) -> Result:
    """Keep the given segments. params: segments, mode ('fast'|'precise'), merge (bool)."""
    info = ffmpeg.probe(src)
    segments = normalise_segments(params.get("segments") or [], info.duration)
    if not segments:
        raise EngineError(_("Nothing to export: every part was removed."))
    precise = params.get("mode", "precise") == "precise"
    merge = params.get("merge", True)
    ext = filetypes.extension(src)
    is_audio = not info.has_video
    if ext in ("ts", "mts", "m2ts", "vob", "flv", "mpg", "mpeg", "3gp", "asf", "f4v", "ogv") and precise:
        ext = "mp4"
    if is_audio and precise and ext not in AUDIO_FORMATS | {"mka", "m4b"}:
        # Re-encoding needs a container whose encoder we know (aif -> aiff, oga -> ogg, others -> m4a).
        ext = {"aif": "aiff", "oga": "ogg"}.get(ext, "m4a")
    total = sum(e - s for s, e in segments)
    if merge and len(segments) > 1:
        out = ctx.out(src, ext, suffix("Cut"))
        if precise:
            _cut_precise_merged(ctx, src, info, segments, out, ext, total)
        else:
            _cut_fast_merged(ctx, src, info, segments, out, ext)
        return Result([out])
    outputs = []
    for i, (start, end) in enumerate(segments):
        ctx.check()
        label = suffix("Cut") if len(segments) == 1 else _("Part {n}").format(n=i + 1)
        out = ctx.out(src, ext, label)
        lo, hi = i / len(segments), (i + 1) / len(segments)
        _cut_one(ctx, src, info, start, end, out, ext, precise, is_audio, lo, hi)
        outputs.append(out)
    return Result(outputs)


def _codec_args_for(ext: str, info: ffmpeg.MediaInfo, is_audio: bool) -> list[str]:
    if is_audio:
        target = ext if ext in AUDIO_FORMATS else "m4a"
        return audio_args(target, info=info)
    container = _container(ext) if ext in VIDEO_COPY else "mp4"
    args = _encoder_for_codecs(container)
    if info.has_audio:
        args += audio_args(container, info=info)
    return args


def _cut_one(ctx, src, info, start, end, out, ext, precise, is_audio, lo, hi, for_concat: bool = False) -> None:
    duration = end - start
    seek = ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}"]
    if not precise:
        # Pieces that will be concatenated drop cover art and data/timecode tracks, which the concat
        # demuxer cannot carry over.
        maps = ["-map", "0:V?", "-map", "0:a?", "-map", "0:s?"] if for_concat else ["-map", "0"]
        args = [*seek, *maps, "-c", "copy", "-avoid_negative_ts", "make_zero", "-map_metadata", "0"]
    elif is_audio:
        args = [*seek, "-map", "0:a:0", "-vn", "-map_metadata", "0", *_codec_args_for(ext, info, True)]
    else:
        args = [*seek, "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-map_metadata", "0",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", *_codec_args_for(ext, info, False)]
    if is_audio and ext == "m4a":
        args += ["-f", "ipod"]
    ffmpeg.run(ctx, [*args, *_container_flags(ext), str(out)], duration, progress_from=lo, progress_to=hi)


def _cut_precise_merged(ctx, src, info, segments, out, ext, total) -> None:
    is_audio = not info.has_video
    parts = []
    labels = []
    for i, (start, end) in enumerate(segments):
        if not is_audio:
            parts.append(f"[0:v:0]trim=start={start:.4f}:end={end:.4f},setpts=PTS-STARTPTS,"
                         f"scale=trunc(iw/2)*2:trunc(ih/2)*2[v{i}]")
        if info.has_audio:
            parts.append(f"[0:a:0]atrim=start={start:.4f}:end={end:.4f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append((f"[v{i}]" if not is_audio else "") + (f"[a{i}]" if info.has_audio else ""))
    v = 0 if is_audio else 1
    a = 1 if info.has_audio else 0
    outs = ("[v]" if v else "") + ("[a]" if a else "")
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(segments)}:v={v}:a={a}{outs}"
    args = ["-i", str(src), "-filter_complex", graph]
    if v:
        args += ["-map", "[v]"]
    if a:
        args += ["-map", "[a]"]
    args += ["-map_metadata", "0", *_codec_args_for(ext, info, is_audio)]
    if is_audio and ext == "m4a":
        args += ["-f", "ipod"]
    ffmpeg.run(ctx, [*args, *_container_flags(ext), str(out)], total)


def _cut_fast_merged(ctx, src, info, segments, out, ext) -> None:
    tmp = ctx.temp_dir()
    pieces = []
    for i, (start, end) in enumerate(segments):
        ctx.check()
        piece = tmp / f"part{i:03d}.{ext}"
        lo, hi = i / (len(segments) + 1), (i + 1) / (len(segments) + 1)
        _cut_one(ctx, src, info, start, end, piece, ext, False, not info.has_video, lo, hi, for_concat=True)
        pieces.append(piece)
    concat_copy(ctx, pieces, out, progress_from=len(segments) / (len(segments) + 1))


def concat_copy(ctx: Context, pieces: list[Path], out: Path, progress_from: float = 0.0) -> None:
    # The list goes in our own temp folder: never next to the user's files.
    listing = ctx.temp_dir() / "concat.txt"
    lines = []
    for piece in pieces:
        escaped = str(piece.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    listing.write_text("\n".join(lines), encoding="utf-8")
    ffmpeg.run(ctx, ["-f", "concat", "-safe", "0", "-i", str(listing),
                     "-map", "0:v?", "-map", "0:a?", "-map", "0:s?", "-c", "copy",
                     *_container_flags(filetypes.extension(out)), str(out)], 0, progress_from=progress_from)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

COMPRESS_PRESETS = {
    "high": {"crf": 23, "preset": "slow", "audio": 160},
    "balanced": {"crf": 27, "preset": "medium", "audio": 128},
    "small": {"crf": 31, "preset": "medium", "audio": 96},
}


def compress(ctx: Context, src: Path, params: dict) -> Result:
    info = ffmpeg.probe(src)
    preset = COMPRESS_PRESETS.get(params.get("preset", "balanced"), COMPRESS_PRESETS["balanced"])
    before = src.stat().st_size
    if not info.has_video:
        return _compress_audio(ctx, src, info, params, before)
    max_h = int(params.get("max_height") or 0)
    filters = []
    if max_h and info.height > max_h:
        filters.append(f"scale=-2:{max_h}")
    filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    out = ctx.out(src, "mp4", _("Compressed"))
    args = ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-map_metadata", "0",
            "-c:v", "libx264", "-preset", preset["preset"], "-crf", str(preset["crf"]), "-pix_fmt", "yuv420p",
            "-vf", ",".join(filters)]
    if params.get("remove_audio") or not info.has_audio:
        args += ["-an"]
    else:
        args += ["-c:a", "aac", "-b:a", f"{preset['audio']}k"]
    ffmpeg.run(ctx, [*args, "-movflags", "+faststart", str(out)], info.duration)
    return _size_report(src, out, before)


def _compress_audio(ctx, src, info, params, before) -> Result:
    bitrate = {"high": 192, "balanced": 128, "small": 96}.get(params.get("preset", "balanced"), 128)
    fmt = filetypes.normalized_format(src)
    if fmt not in ("mp3", "m4a", "ogg", "opus", "aac"):
        fmt = "m4a"
    out = ctx.out(src, fmt, _("Compressed"))
    args = ["-i", str(src), "-map", "0:a:0", "-vn", "-map_metadata", "0", *audio_args(fmt, bitrate, info)]
    if fmt == "m4a":
        args += ["-f", "ipod"]
    ffmpeg.run(ctx, [*args, str(out)], info.duration)
    return _size_report(src, out, before)


def _size_report(src: Path, out: Path, before: int) -> Result:
    after = out.stat().st_size
    if after >= before:
        out.unlink(missing_ok=True)
        return Result(message=_("{name} is already well optimized.").format(name=src.name))
    saved = 1 - after / before
    return Result([out], message=f"{filetypes.human_size(before)} → {filetypes.human_size(after)} (−{saved:.0%})")


def _reencode_same(ctx, src, info, out, vf: list[str] | None = None, af: list[str] | None = None,
                   duration: float | None = None, extra: list[str] | None = None) -> None:
    ext = filetypes.extension(out)
    args = ["-i", str(src), "-map_metadata", "0"]
    if info.has_video:
        args += ["-map", "0:v:0"]
    if info.has_audio:
        args += ["-map", "0:a:0"]
    args += ["-sn", "-dn"]
    if info.has_video:
        container = _container(ext) if ext in VIDEO_COPY else "mp4"
        args += _encoder_for_codecs(container)
        chain = list(vf or []) + ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
        args += ["-vf", ",".join(chain)]
        if info.has_audio:
            if af:
                args += ["-af", ",".join(af), *audio_args(container, info=info)]
            else:
                acopy = AUDIO_COPY.get(container)
                args += (["-c:a", "copy"] if acopy is None or info.acodec in acopy
                         else audio_args(container, info=info))
    else:
        target = ext if ext in AUDIO_FORMATS else "m4a"
        if af:
            args += ["-af", ",".join(af)]
        args += audio_args(target, info=info)
    ffmpeg.run(ctx, [*args, *(extra or []), *_container_flags(ext), str(out)], duration or info.duration)


def _out_ext(src: Path, info: ffmpeg.MediaInfo) -> str:
    ext = filetypes.extension(src)
    if info.has_video and ext not in VIDEO_COPY and ext != "m4v":
        return "mp4"
    if not info.has_video and ext not in AUDIO_FORMATS:
        return "m4a"
    return ext


def _copy_ext(src: Path, info: ffmpeg.MediaInfo) -> str:
    """Output extension when the video stream is copied as is (Theora, FLV1, WMV… do not fit in MP4)."""
    ext = _out_ext(src, info)
    if ext == "mp4" and info.has_video and filetypes.extension(src) not in VIDEO_COPY \
            and info.vcodec not in VIDEO_COPY["mp4"]:
        return "mkv"
    return ext


def atempo_chain(factor: float) -> list[str]:
    chain = []
    while factor > 2.0:
        chain.append("atempo=2.0")
        factor /= 2.0
    while factor < 0.5:
        chain.append("atempo=0.5")
        factor /= 0.5
    chain.append(f"atempo={factor:.4f}")
    return chain


def speed(ctx: Context, src: Path, params: dict) -> Result:
    factor = float(params.get("factor", 2.0))
    if factor <= 0:
        raise EngineError(_("Invalid speed."))
    info = ffmpeg.probe(src)
    out = ctx.out(src, _out_ext(src, info), f"{factor:g}x")
    vf = [f"setpts=PTS/{factor:.6f}"] if info.has_video else None
    if params.get("keep_pitch", True):
        af = atempo_chain(factor)
    else:
        rate = info.sample_rate or 48000
        af = [f"asetrate={int(rate * factor)}", f"aresample={rate}"]
    _reencode_same(ctx, src, info, out, vf, af if info.has_audio else None, info.duration / factor)
    return Result([out])


def mute(ctx: Context, src: Path, params: dict | None = None) -> Result:
    info = ffmpeg.probe(src)
    out = ctx.out(src, _copy_ext(src, info), _("Muted"))
    ffmpeg.run(ctx, ["-i", str(src), "-map", "0:v", "-c", "copy", "-an", "-map_metadata", "0",
                     *_container_flags(filetypes.extension(out)), str(out)], info.duration)
    return Result([out])


def resize(ctx: Context, src: Path, params: dict) -> Result:
    info = ffmpeg.probe(src)
    height = int(params.get("height") or 720)
    if params.get("percent"):
        height = max(2, int(info.height * float(params["percent"]) / 100))
    out = ctx.out(src, _out_ext(src, info), f"{height}p")
    _reencode_same(ctx, src, info, out, [f"scale=-2:{height}:flags=lanczos"])
    return Result([out])


def rotate(ctx: Context, src: Path, params: dict) -> Result:
    info = ffmpeg.probe(src)
    angle = int(params.get("rotate", 0)) % 360
    vf = {90: ["transpose=1"], 180: ["transpose=1", "transpose=1"], 270: ["transpose=2"]}.get(angle, [])
    if params.get("flip_h"):
        vf.append("hflip")
    if params.get("flip_v"):
        vf.append("vflip")
    if not vf:
        raise EngineError(_("Nothing to change."))
    out = ctx.out(src, _out_ext(src, info), _("Rotated"))
    _reencode_same(ctx, src, info, out, vf)
    return Result([out])


def crop(ctx: Context, src: Path, params: dict) -> Result:
    info = ffmpeg.probe(src)
    w = max(2, int(float(params["w"]) * info.width) // 2 * 2)
    h = max(2, int(float(params["h"]) * info.height) // 2 * 2)
    x = int(float(params["x"]) * info.width)
    y = int(float(params["y"]) * info.height)
    out = ctx.out(src, _out_ext(src, info), _("Cropped"))
    _reencode_same(ctx, src, info, out, [f"crop={w}:{h}:{x}:{y}"])
    return Result([out])


def normalize(ctx: Context, src: Path, params: dict | None = None) -> Result:
    info = ffmpeg.probe(src)
    if not info.has_audio:
        raise EngineError(_("This file has no audio track."))
    out = ctx.out(src, _copy_ext(src, info), _("Normalized"))
    ext = filetypes.extension(out)
    args = ["-i", str(src), "-map_metadata", "0"]
    if info.has_video:
        container = _container(ext) if ext in VIDEO_COPY else "mp4"
        # loudnorm resamples to 192 kHz: go back to the source rate (WMA stops at 48 kHz).
        rate = info.sample_rate or 48000
        if container == "wmv":
            rate = min(rate, 48000)
        elif container == "webm":
            rate = 48000  # Opus
        args += ["-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy"]
        args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", str(rate), *audio_args(container, info=info)]
    else:
        args += ["-map", "0:a:0", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                 "-ar", str(info.sample_rate or 48000), *audio_args(ext if ext in AUDIO_FORMATS else "m4a", info=info)]
    ffmpeg.run(ctx, [*args, *_container_flags(ext), str(out)], info.duration)
    return Result([out])


def frame(ctx: Context, src: Path, params: dict) -> Result:
    info = ffmpeg.probe(src)
    t = max(0.0, min(float(params.get("time", 0.0)), max(0.0, info.duration - 0.05)))
    label = _("Frame") + " " + ffmpeg.format_time(t).replace(":", "-")
    out = ctx.out(src, "png", label)
    ffmpeg.run(ctx, ["-ss", f"{t:.3f}", "-i", str(src), "-frames:v", "1", "-update", "1", str(out)], 0)
    return Result([out])


def strip_metadata(ctx: Context, src: Path, params: dict | None = None) -> Result:
    info = ffmpeg.probe(src)
    out = ctx.out(src, filetypes.extension(src), _("Clean"))
    ffmpeg.run(ctx, ["-i", str(src), "-map", "0", "-map_metadata", "-1", "-map_chapters", "-1", "-c", "copy",
                     "-fflags", "+bitexact", *_container_flags(filetypes.extension(out)), str(out)], info.duration)
    return Result([out], message=_("Metadata removed."))


def write_tags(ctx: Context, src: Path, fields: dict) -> Result:
    info = ffmpeg.probe(src)
    out = ctx.out(src, filetypes.extension(src), _("Edited"))
    args = ["-i", str(src), "-map", "0", "-c", "copy", "-map_metadata", "0"]
    for key, value in fields.items():
        args += ["-metadata", f"{key}={value}"]
    ffmpeg.run(ctx, [*args, *_container_flags(filetypes.extension(out)), str(out)], info.duration)
    return Result([out])


def merge(ctx: Context, files: list[Path], params: dict | None = None) -> Result:
    from rayonite.engine.images import _natural_key

    files = sorted(files, key=lambda p: _natural_key(p.name))
    infos = [ffmpeg.probe(f) for f in files]
    any_video = any(i.has_video for i in infos)
    total = sum(i.duration for i in infos)
    first = files[0]
    ext = filetypes.extension(first)
    if any_video:
        ext = ext if ext in ("mp4", "mov", "mkv", "webm") else "mp4"
    elif ext not in AUDIO_FORMATS:
        ext = "m4a"
    out = ctx.out(first, ext, _("Merged"))
    same = len({(i.vcodec, i.width, i.height, round(i.fps or 0), i.pix_fmt, i.acodec, i.sample_rate, i.channels,
                 i.sample_fmt) for i in infos}) == 1
    same_ext = len({filetypes.extension(f) for f in files}) == 1
    if same and same_ext:
        try:
            concat_copy(ctx, files, out)
            return Result([out])
        except EngineError:
            ctx.check()
    args: list[str] = []
    for f in files:
        args += ["-i", str(f)]
    filters = []
    labels = []
    if any_video:
        ref = next(i for i in infos if i.has_video)
        W, H = ref.width // 2 * 2 or 1280, ref.height // 2 * 2 or 720
        fps = ref.fps or 30
        extra_inputs = 0
        for idx, info in enumerate(infos):
            if info.has_video:
                filters.append(f"[{idx}:v:0]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                               f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},format=yuv420p[v{idx}]")
            else:
                filters.append(f"color=c=black:s={W}x{H}:r={fps:.3f}:d={info.duration:.3f},format=yuv420p[v{idx}]")
            if info.has_audio:
                filters.append(f"[{idx}:a:0]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}]")
            else:
                n = len(files) + extra_inputs
                args += ["-f", "lavfi", "-t", f"{max(0.04, info.duration):.3f}", "-i",
                         "anullsrc=r=48000:cl=stereo"]
                extra_inputs += 1
                filters.append(f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}]")
            labels.append(f"[v{idx}][a{idx}]")
        graph = ";".join(filters) + ";" + "".join(labels) + f"concat=n={len(files)}:v=1:a=1[v][a]"
        args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", *_encoder_for_codecs(_container(ext)),
                 *audio_args(_container(ext))]
    else:
        for idx in range(len(files)):
            filters.append(f"[{idx}:a:0]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}]")
            labels.append(f"[a{idx}]")
        graph = ";".join(filters) + ";" + "".join(labels) + f"concat=n={len(files)}:v=0:a=1[a]"
        args += ["-filter_complex", graph, "-map", "[a]", *audio_args(ext)]
        if ext == "m4a":
            args += ["-f", "ipod"]
    ffmpeg.run(ctx, [*args, *_container_flags(ext), str(out)], total)
    return Result([out])


def read_metadata(src: Path) -> list[tuple[str, str, str]]:
    info = ffmpeg.probe(src)
    rows = [
        (_("File"), _("Size"), filetypes.human_size(src.stat().st_size)),
        (_("File"), _("Duration"), ffmpeg.format_time(info.duration, precise=True)),
    ]
    if info.bit_rate:
        rows.append((_("File"), _("Bit rate"), f"{info.bit_rate // 1000} kb/s"))
    if info.has_video:
        rows += [
            (_("Video"), _("Codec"), info.vcodec),
            (_("Video"), _("Dimensions"), f"{info.width} × {info.height}"),
            (_("Video"), _("Frame rate"), f"{info.fps:.3g} fps"),
        ]
        if info.rotation:
            rows.append((_("Video"), _("Rotation"), f"{info.rotation}°"))
    if info.has_audio:
        rows += [
            (_("Audio"), _("Codec"), info.acodec),
            (_("Audio"), _("Sample rate"), f"{info.sample_rate} Hz"),
            (_("Audio"), _("Channels"), str(info.channels or "?")),
        ]
    for key, value in info.tags.items():
        rows.append((_("Tags"), key, str(value)[:200]))
    return rows


# ---------------------------------------------------------------------------
# Helpers for the cutter UI
# ---------------------------------------------------------------------------

def thumbnail(src: Path, t: float, height: int = 90) -> bytes:
    """A single JPEG frame at time t (for filmstrips & scrubbing)."""
    return ffmpeg.capture(["-ss", f"{max(0.0, t):.3f}", "-i", str(src), "-frames:v", "1",
                           "-vf", f"scale=-2:{height}", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-"],
                          timeout=30)


def waveform(src: Path, buckets: int = 1200) -> list[float]:
    """Peak amplitudes (0..1) for drawing a waveform."""
    import numpy as np

    raw = ffmpeg.capture(["-i", str(src), "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         timeout=600)
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if data.size == 0:
        return [0.0] * buckets
    usable = data.size // buckets * buckets
    if usable == 0:
        padded = np.zeros(buckets, dtype=np.float32)
        padded[: data.size] = np.abs(data)
        peaks = padded
    else:
        peaks = np.abs(data[:usable]).reshape(buckets, -1).max(axis=1)
    top = float(peaks.max()) or 1.0
    return [float(v) for v in np.sqrt(peaks / top)]
