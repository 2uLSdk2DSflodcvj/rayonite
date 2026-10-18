"""Which operations the wheel offers for a given set of files.

Three wheels exist: Convert (formats), Tools (editing) and Actions (file
actions). Each entry is an `Operation`; the UI decides how to present it and
the job runner executes `run` on a worker thread.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from rayonite import filetypes as ft
from rayonite.engine.base import Context, EngineError, Result, as_result
from rayonite.i18n import _

CONVERT, TOOLS, ACTIONS = "convert", "tools", "actions"
MODES = (CONVERT, TOOLS, ACTIONS)


@dataclass(frozen=True)
class Operation:
    id: str
    kind: str
    label: str
    icon: str = ""
    verb: str = ""
    done: str = ""
    run: Callable[[Context, list[Path], dict], Result] | None = field(default=None, compare=False)
    dialog: str | None = None
    instant: bool = False
    per_file: bool = True
    single: bool = False
    hint: str = ""


# ---------------------------------------------------------------------------
# Convert
# ---------------------------------------------------------------------------

def _targets(path: Path) -> list[str]:
    from rayonite.engine import archives, av, data, documents, images, pdf, sheets, slides, subtitles

    cat = ft.category(path)
    try:
        if cat == ft.IMAGE:
            return images.targets_for(path)
        if cat in (ft.VIDEO, ft.AUDIO):
            return av.targets_for(path)
        if cat == ft.PDF:
            return list(pdf.TARGETS)
        if cat == ft.DOCUMENT:
            return documents.targets_for(path)
        if cat == ft.SLIDES:
            return slides.targets_for(path)
        if cat == ft.SHEET:
            return sheets.targets_for(path)
        if cat == ft.SUBTITLE:
            return subtitles.targets_for(path)
        if cat == ft.ARCHIVE:
            return archives.targets_for(path)
        if cat == ft.DATA:
            return data.targets_for(path)
    except Exception:
        return []
    return []


def convert_one(ctx: Context, src: Path, target: str) -> Result:
    from rayonite.engine import archives, av, data, documents, images, pdf, sheets, slides, subtitles

    cat = ft.category(src)
    module = {
        ft.IMAGE: images, ft.VIDEO: av, ft.AUDIO: av, ft.PDF: pdf, ft.DOCUMENT: documents, ft.SLIDES: slides,
        ft.SHEET: sheets, ft.SUBTITLE: subtitles, ft.ARCHIVE: archives, ft.DATA: data,
    }.get(cat)
    if module is None:
        raise EngineError(_("This file type cannot be converted."))
    return as_result(module.convert(ctx, src, target))


def format_label(target: str) -> str:
    return target.upper()


def convert_ops(files: list[Path]) -> list[Operation]:
    files = [f for f in files if f.is_file()]
    if not files:
        return []
    common: list[str] | None = None
    for path in files[:50]:
        targets = _targets(path)
        if common is None:
            common = targets
        else:
            common = [t for t in common if t in targets]
    ops = []
    for target in common or []:
        label = format_label(target)
        ops.append(Operation(
            id=f"convert:{target}", kind=CONVERT, label=label,
            verb=_("Converting to {fmt}").format(fmt=label), done=_("Converted to {fmt}").format(fmt=label),
            run=lambda ctx, fs, params, t=target: convert_one(ctx, fs[0], t),
        ))
    return ops


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _op(id: str, label: str, icon: str, verb: str, done: str, run=None, *, dialog=None, per_file=True,
        single=False, hint="") -> Operation:
    return Operation(id=f"tool:{id}", kind=TOOLS, label=label, icon=icon, verb=verb, done=done, run=run,
                     dialog=dialog, per_file=per_file, single=single, hint=hint)


def _single(fn):
    return lambda ctx, files, params: as_result(fn(ctx, files[0], params))


def _image_tools(n: int) -> list[Operation]:
    from rayonite.engine import images, pdf

    ops = [
        _op("compress", _("Compress"), "compress", _("Compressing"), _("Compressed"), _single(images.compress),
            dialog="compress"),
        _op("metadata", _("Metadata"), "tag", _("Saving metadata"), _("Metadata saved"), None, dialog="metadata",
            single=True),
        _op("edit", _("Edit"), "sliders", _("Applying edits"), _("Edited"), _single(images.edit), dialog="edit",
            single=True),
        _op("annotate", _("Annotate"), "pen", _("Saving annotations"), _("Annotated"), _single(images.annotate),
            dialog="annotate", single=True),
        _op("add_bg", _("Add BG"), "image", _("Adding background"), _("Background added"),
            _single(images.add_background), dialog="background", single=True),
        _op("crop", _("Crop"), "crop", _("Cropping"), _("Cropped"), _single(images.crop), dialog="crop"),
        _op("redact", _("Redact"), "eye_off", _("Redacting"), _("Redacted"), _single(images.annotate),
            dialog="redact", single=True),
        _op("resize", _("Resize"), "resize", _("Resizing"), _("Resized"), _single(images.resize), dialog="resize"),
        _op("rotate", _("Rotate"), "rotate", _("Rotating"), _("Rotated"), _single(images.rotate), dialog="rotate"),
        _op("scan", _("Scan QR"), "qr", _("Scanning"), _("Scanned"),
            lambda ctx, files, params: images.scan_codes(ctx, files[0]), single=True),
    ]
    if n > 1:
        ops.insert(0, _op("combine_pdf", _("Combine PDF"), "merge", _("Combining into PDF"), _("PDF created"),
                          lambda ctx, files, params: pdf.merge(ctx, files, params), per_file=False))
        ops.insert(1, _op("animate", _("Animate"), "film", _("Creating GIF"), _("GIF created"),
                          lambda ctx, files, params: images.animate(ctx, files, params), per_file=False))
    return ops


def _video_tools(n: int) -> list[Operation]:
    from rayonite.engine import av

    ops = [
        _op("cut", _("Cut"), "scissors", _("Cutting"), _("Exported"), _single(av.cut), dialog="cutter", single=True),
        _op("compress", _("Compress"), "compress", _("Compressing"), _("Compressed"), _single(av.compress),
            dialog="compress"),
        _op("crop", _("Crop"), "crop", _("Cropping"), _("Cropped"), _single(av.crop), dialog="crop"),
        _op("speed", _("Speed"), "gauge", _("Changing speed"), _("Speed changed"), _single(av.speed),
            dialog="speed"),
        _op("mute", _("Mute"), "mute", _("Removing audio"), _("Audio removed"), _single(av.mute)),
        _op("resize", _("Resize"), "resize", _("Resizing"), _("Resized"), _single(av.resize), dialog="resize"),
        _op("rotate", _("Rotate"), "rotate", _("Rotating"), _("Rotated"), _single(av.rotate), dialog="rotate"),
        _op("frame", _("Frame"), "camera", _("Saving frame"), _("Frame saved"), _single(av.frame), dialog="frame",
            single=True),
        _op("normalize", _("Normalize"), "wave", _("Normalizing audio"), _("Audio normalized"),
            _single(av.normalize)),
        _op("metadata", _("Metadata"), "tag", _("Saving metadata"), _("Metadata saved"), None, dialog="metadata",
            single=True),
    ]
    if n > 1:
        ops.insert(0, _op("merge", _("Merge"), "merge", _("Merging"), _("Merged"),
                          lambda ctx, files, params: av.merge(ctx, files, params), per_file=False))
    return ops


def _audio_tools(n: int) -> list[Operation]:
    from rayonite.engine import av

    ops = [
        _op("cut", _("Cut"), "scissors", _("Cutting"), _("Exported"), _single(av.cut), dialog="cutter", single=True),
        _op("compress", _("Compress"), "compress", _("Compressing"), _("Compressed"), _single(av.compress),
            dialog="compress"),
        _op("normalize", _("Normalize"), "wave", _("Normalizing"), _("Normalized"), _single(av.normalize)),
        _op("speed", _("Speed"), "gauge", _("Changing speed"), _("Speed changed"), _single(av.speed),
            dialog="speed"),
        _op("metadata", _("Metadata"), "tag", _("Saving metadata"), _("Metadata saved"), None, dialog="metadata",
            single=True),
    ]
    if n > 1:
        ops.insert(0, _op("merge", _("Merge"), "merge", _("Merging"), _("Merged"),
                          lambda ctx, files, params: av.merge(ctx, files, params), per_file=False))
    return ops


def _pdf_tools(files: list[Path]) -> list[Operation]:
    from rayonite.engine import pdf

    n = len(files)
    locked = n == 1 and pdf.is_encrypted(files[0])
    ops = [
        _op("compress", _("Compress"), "compress", _("Compressing"), _("Compressed"), _single(pdf.compress),
            dialog="compress"),
        _op("split", _("Split"), "split", _("Splitting"), _("Pages split"), _single(pdf.split), dialog="split",
            single=True),
        _op("organize", _("Organize"), "pages", _("Saving pages"), _("Pages saved"), _single(pdf.organize),
            dialog="organize", single=True),
        _op("rotate", _("Rotate"), "rotate", _("Rotating"), _("Rotated"), _single(pdf.rotate), dialog="rotate"),
        _op("redact", _("Redact"), "eye_off", _("Redacting"), _("Redacted"), _single(pdf.redact),
            dialog="pdf_redact", single=True),
        _op("metadata", _("Metadata"), "tag", _("Saving metadata"), _("Metadata saved"), None, dialog="metadata",
            single=True),
        _op("protect", _("Protect"), "lock", _("Encrypting"), _("Protected"), _single(pdf.protect),
            dialog="protect", single=True),
    ]
    if locked:
        ops = [_op("unlock", _("Unlock"), "unlock", _("Unlocking"), _("Unlocked"), _single(pdf.unlock),
                   dialog="unlock", single=True)]
    if n > 1:
        ops.insert(0, _op("merge", _("Merge"), "merge", _("Merging"), _("Merged"),
                          lambda ctx, files, params: pdf.merge(ctx, files, params), per_file=False,
                          dialog="merge_order"))
    return ops


def _document_tools() -> list[Operation]:
    from rayonite.engine import documents

    return [_op("count", _("Word count"), "hash", _("Counting words"), _("Counted"),
                _single(documents.word_count))]


def _archive_tools() -> list[Operation]:
    from rayonite.engine import archives

    return [_op("extract", _("Extract"), "unbox", _("Extracting"), _("Extracted"), _single(archives.extract))]


def tool_ops(files: list[Path]) -> list[Operation]:
    if not files:
        return []
    cats = {ft.category(f) for f in files}
    n = len(files)
    if len(cats) == 1:
        cat = cats.pop()
        if cat == ft.IMAGE:
            ops = _image_tools(n)
        elif cat == ft.VIDEO:
            ops = _video_tools(n)
        elif cat == ft.AUDIO:
            ops = _audio_tools(n)
        elif cat == ft.PDF:
            ops = _pdf_tools(files)
        elif cat == ft.DOCUMENT:
            ops = _document_tools()
        elif cat == ft.ARCHIVE:
            ops = _archive_tools()
        else:
            ops = []
    elif cats <= {ft.IMAGE, ft.PDF}:
        from rayonite.engine import pdf

        ops = [_op("merge", _("Merge PDF"), "merge", _("Merging"), _("Merged"),
                   lambda ctx, fs, params: pdf.merge(ctx, fs, params), per_file=False)]
    else:
        ops = []
    if n > 1:
        ops = [op for op in ops if not op.single]
    return ops


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def action_ops(files: list[Path]) -> list[Operation]:
    from rayonite.engine import actions, archives

    def act(id, label, icon, verb="", done="", run=None, *, instant=False, per_file=True):
        return Operation(id=f"action:{id}", kind=ACTIONS, label=label, icon=icon, verb=verb, done=done, run=run,
                         instant=instant, per_file=per_file)

    return [
        act("float", _("Float"), "float", instant=True),
        act("copy", _("Copy"), "copy", instant=True),
        act("copy_path", _("Copy Path"), "link", instant=True),
        act("move", _("Move"), "move", _("Moving"), _("Moved"), instant=True),
        act("terminal", _("Terminal"), "terminal", instant=True),
        act("reveal", _("Reveal"), "folder", instant=True),
        act("zip", _("Zip"), "archive", _("Compressing to ZIP"), _("ZIP created"),
            lambda ctx, fs, params: archives.zip_files(ctx, fs, params), per_file=False),
        act("duplicate", _("Duplicate"), "duplicate", _("Duplicating"), _("Duplicated"),
            lambda ctx, fs, params: actions.duplicate(ctx, fs[0], params)),
        act("checksum", _("Checksum"), "hash", _("Computing SHA-256"), _("Checksum copied"),
            lambda ctx, fs, params: actions.checksum(ctx, fs, params), per_file=False),
        act("copy_to", _("Copy To"), "copy_to", _("Copying"), _("Copied"), instant=True),
    ]


def ops_for(mode: str, files: list[Path]) -> list[Operation]:
    if mode == CONVERT:
        return convert_ops(files)
    if mode == TOOLS:
        return tool_ops(files)
    return action_ops(files)


def default_mode(files: list[Path]) -> str:
    return CONVERT if convert_ops(files) else ACTIONS


def run_operation(ctx: Context, op: Operation, files: list[Path], params: dict) -> Result:
    """Execute an operation on the worker thread, file by file when needed."""
    if op.run is None:
        raise EngineError(_("This operation cannot run in the background."))
    if not op.per_file or len(files) == 1:
        return as_result(op.run(ctx, files, params))
    result = Result()
    errors = []
    for i, path in enumerate(files):
        ctx.check()
        ctx.segment(i, len(files))
        try:
            result.extend(as_result(op.run(ctx, [path], params)))
        except EngineError as exc:
            errors.append(f"{path.name}: {exc}")
    if errors and not result.outputs:
        raise EngineError("\n".join(errors[:5]))
    if errors:
        result.message = (_("{n} files failed.").format(n=len(errors)) + "\n" + "\n".join(errors[:3]))
    return result


def custom_op(id: str, label: str, verb: str, done: str, run, *, per_file: bool = True) -> Operation:
    """An operation built on the fly by a dialog (e.g. 'remove location data')."""
    return Operation(id=f"custom:{id}", kind=TOOLS, label=label, verb=verb, done=done, run=run, per_file=per_file)
