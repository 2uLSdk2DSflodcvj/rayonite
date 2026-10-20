"""Presentations: PPTX/PPT/ODP to PDF, images, text."""

from __future__ import annotations

import shutil
from pathlib import Path

from rayonite import filetypes
from rayonite.engine import office
from rayonite.engine.base import Context, EngineError, Result
from rayonite.i18n import _


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    targets = []
    if office.available():
        targets += ["pdf", "jpg", "png"]
        targets += [t for t in ("pptx", "odp") if t != own]
    if own in ("pptx", "ppsx") or office.available():
        targets += ["txt", "md"]
    return targets


def extract_outline(ctx: Context, src: Path) -> list[tuple[str, list[str], str]]:
    """[(title, bullet lines, notes)] for each slide."""
    from pptx import Presentation

    own = filetypes.normalized_format(src)
    if own not in ("pptx", "ppsx"):
        src = office.convert(ctx, src, "pptx")
    prs = Presentation(str(src))
    slides = []
    for slide in prs.slides:
        title = ""
        lines: list[str] = []
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            title = slide.shapes.title.text_frame.text.strip()
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in para.runs).strip()
                    if text:
                        lines.append(("  " * para.level) + text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        notes = ""
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        slides.append((title, lines, notes))
    return slides


def convert(ctx: Context, src: Path, target: str) -> Result:
    target = target.lower()
    if target in ("txt", "md"):
        slides = extract_outline(ctx, src)
        out = ctx.out(src, target)
        parts = []
        for i, (title, lines, notes) in enumerate(slides, 1):
            heading = title or f"{_('Slide')} {i}"
            if target == "md":
                block = [f"## {heading}", ""] + [
                    "  " * ((len(line) - len(line.lstrip())) // 2) + f"- {line.strip()}" for line in lines]
                if notes:
                    block += ["", "> " + notes.replace("\n", "\n> ")]
            else:
                block = [heading.upper(), ""] + [f"• {line.strip()}" for line in lines]
                if notes:
                    block += ["", notes]
            parts.append("\n".join(block))
        out.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        return Result([out])
    if not office.available():
        raise EngineError(_("This conversion needs LibreOffice to be installed."))
    if target in ("pdf", "pptx", "odp"):
        produced = office.convert(ctx, src, target)
        out = ctx.out(src, target)
        out.write_bytes(produced.read_bytes())
        return Result([out])
    if target in ("jpg", "png"):
        from rayonite.engine import pdf

        produced = office.convert(ctx, src, "pdf")
        named = produced.with_name(src.stem + ".pdf")
        if produced != named:
            produced.rename(named)
        res = pdf.to_images(ctx, named, target, dpi=200)
        # Outputs were created next to the temp PDF (unless an output folder is set): move them next to the source.
        final: list[Path] = []
        for item in res.outputs:
            if item.parent != named.parent:
                final.append(item)
            elif item.is_dir():
                dest = ctx.out_dir(src, target.upper())
                for child in sorted(item.iterdir()):
                    shutil.move(str(child), str(dest / child.name))  # the temp dir may be on another drive
                final.append(dest)
            else:
                dest = ctx.out(src, target)
                dest.write_bytes(item.read_bytes())
                final.append(dest)
        return Result(final)
    raise EngineError(_("Unsupported conversion."))
