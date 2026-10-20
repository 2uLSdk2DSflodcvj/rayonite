"""View, edit and remove metadata (EXIF/GPS, audio/video tags, PDF info)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QLineEdit, QScrollArea, QWidget

from rayonite import filetypes
from rayonite.engine import av, images, pdf, registry
from rayonite.engine.base import EngineError
from rayonite.i18n import _
from rayonite.ui.dialogs.base import ToolDialog
from rayonite.ui.widgets import Button, Panel, label

FIELDS = {
    filetypes.IMAGE: [("description", "ImageDescription", "Description"), ("artist", "Artist", "Author"),
                      ("copyright", "Copyright", "Copyright")],
    filetypes.AUDIO: [("title", "title", "Title"), ("artist", "artist", "Artist"), ("album", "album", "Album"),
                      ("date", "date", "Year"), ("genre", "genre", "Genre"), ("comment", "comment", "Comment")],
    filetypes.VIDEO: [("title", "title", "Title"), ("artist", "artist", "Artist"), ("date", "date", "Year"),
                      ("comment", "comment", "Comment")],
    filetypes.PDF: [("title", "title", "Title"), ("author", "author", "Author"), ("subject", "subject", "Subject"),
                    ("keywords", "keywords", "Keywords")],
}


class MetadataDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Metadata"), 620, 700)
        self.cat = filetypes.category(files[0])
        reader = {filetypes.IMAGE: images.read_metadata, filetypes.PDF: pdf.read_metadata}.get(self.cat,
                                                                                               av.read_metadata)
        try:
            self.rows = reader(files[0])
        except EngineError as exc:
            self.rows = [(_("Error"), "", str(exc))]
        self.has_gps = any(section == "GPS" for section, _k, _v in self.rows)
        self.body_layout.addWidget(label(files[0].name, 12.5, 600, dim=True))

        panel = Panel(padding=16)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        r = 0
        last_section = None
        for section, key, value in self.rows:
            if section != last_section:
                head = label(section.upper(), 11, 750)
                head.setContentsMargins(0, 8 if r else 0, 0, 2)
                grid.addWidget(head, r, 0, 1, 2)
                r += 1
                last_section = section
            k = label(key, 12, 500, dim=True)
            k.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setStyleSheet("font-size: 12.5px;")
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1)
            r += 1
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(r, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(grid_host)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        panel.layout_.addWidget(scroll)
        self.body_layout.addWidget(panel, 1)

        current = {key: value for _s, key, value in self.rows}
        self.inputs: dict[str, QLineEdit] = {}
        fields = FIELDS.get(self.cat, [])
        if fields:
            form = QWidget()
            fgrid = QGridLayout(form)
            fgrid.setContentsMargins(0, 4, 0, 0)
            fgrid.setHorizontalSpacing(12)
            fgrid.setVerticalSpacing(8)
            for i, (field, source_key, name) in enumerate(fields):
                edit = QLineEdit(current.get(source_key, ""))
                edit.setPlaceholderText(_(name))
                self.inputs[field] = edit
                fgrid.addWidget(label(_(name), 12.5, 550), i // 2, (i % 2) * 2)
                fgrid.addWidget(edit, i // 2, (i % 2) * 2 + 1)
            self.original = {f: e.text() for f, e in self.inputs.items()}
            self.body_layout.addWidget(label(_("Edit"), 13, 650))
            self.body_layout.addWidget(form)
        left = []
        remove = Button(_("Remove all"), "secondary", "trash")
        remove.clicked.connect(self._remove_all)
        left.append(remove)
        if self.has_gps:
            gps = Button(_("Remove location"), "secondary", "eye_off")
            gps.clicked.connect(self._remove_gps)
            left.append(gps)
        self.primary = Button(_("Save changes"), "primary")
        self.primary.clicked.connect(self._save)
        self.primary.setVisible(bool(fields))
        self.set_footer(left, [self.primary])

    def _submit(self, key: str, verb: str, done: str, run) -> None:
        if self._closing:
            return
        op = registry.custom_op(key, _("Metadata"), verb, done, run)
        if self.controller is not None:
            self.controller.jobs.submit(op, self.files, {})
        self.close_animated()

    def _remove_all(self) -> None:
        fn = {filetypes.IMAGE: images.strip_metadata, filetypes.PDF: pdf.strip_metadata}.get(self.cat,
                                                                                            av.strip_metadata)
        self._submit("strip", _("Removing metadata"), _("Metadata removed"),
                     lambda ctx, files, params: fn(ctx, files[0], {}))

    def _remove_gps(self) -> None:
        self._submit("strip_gps", _("Removing location"), _("Location removed"),
                     lambda ctx, files, params: images.strip_metadata(ctx, files[0], {"only_gps": True}))

    def _save(self) -> None:
        changed = {f: e.text() for f, e in self.inputs.items() if e.text() != self.original.get(f, "")}
        if not changed:
            self.close_animated()
            return
        fn = {filetypes.IMAGE: images.write_metadata, filetypes.PDF: pdf.write_metadata}.get(self.cat, av.write_tags)
        self._submit("write", _("Saving metadata"), _("Metadata saved"),
                     lambda ctx, files, params: fn(ctx, files[0], changed))

    def params(self) -> dict | None:
        return None
