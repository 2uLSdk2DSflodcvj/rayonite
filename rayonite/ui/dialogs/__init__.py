"""Tool dialogs, created on demand by name (see Operation.dialog)."""

from __future__ import annotations

from pathlib import Path


def _crop():
    from rayonite.ui.dialogs.crop import CropDialog
    return CropDialog


def _background():
    from rayonite.ui.dialogs.background import BackgroundDialog
    return BackgroundDialog


def _compress():
    from rayonite.ui.dialogs.compress import CompressDialog
    return CompressDialog


def _edit():
    from rayonite.ui.dialogs.edit import EditDialog
    return EditDialog


def _annotate():
    from rayonite.ui.dialogs.annotate import AnnotateDialog
    return AnnotateDialog


def _redact():
    from rayonite.ui.dialogs.annotate import RedactDialog
    return RedactDialog


def _metadata():
    from rayonite.ui.dialogs.metadata import MetadataDialog
    return MetadataDialog


def _organize():
    from rayonite.ui.dialogs.organize import OrganizeDialog
    return OrganizeDialog


def _pdf_redact():
    from rayonite.ui.dialogs.pdf_redact import PdfRedactDialog
    return PdfRedactDialog


def _cutter():
    from rayonite.ui.dialogs.cutter import CutterDialog
    return CutterDialog


def _simple(name: str):
    def factory():
        from rayonite.ui.dialogs import simple
        return getattr(simple, name)
    return factory


FACTORIES = {
    "crop": _crop,
    "background": _background,
    "compress": _compress,
    "edit": _edit,
    "annotate": _annotate,
    "redact": _redact,
    "metadata": _metadata,
    "organize": _organize,
    "pdf_redact": _pdf_redact,
    "cutter": _cutter,
    "resize": _simple("ResizeDialog"),
    "rotate": _simple("RotateDialog"),
    "speed": _simple("SpeedDialog"),
    "split": _simple("SplitDialog"),
    "protect": _simple("ProtectDialog"),
    "unlock": _simple("UnlockDialog"),
    "frame": _simple("FrameDialog"),
    "merge_order": _simple("MergeOrderDialog"),
}


def create(name: str, controller, op, files: list[Path]):
    return FACTORIES[name]()(controller, op, files)
