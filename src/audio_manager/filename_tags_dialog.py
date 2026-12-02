import sqlite3
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.filename_tags import (
    DEFAULT_PROTECTED_TERMS,
    FilenameTagApplyResult,
    FilenameTagPreview,
    apply_filename_tag_previews,
    preview_filename_tags,
)
from audio_manager.interaction_preferences import ask_question, show_success_dialog
from audio_manager.models import AudioTrack
from audio_manager.table_styles import (
    apply_audio_table_style,
    audio_extension_text_color,
)


class FilenameTagsWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        catalog: Catalog,
        previews: list[FilenameTagPreview],
    ) -> None:
        super().__init__()
        self.catalog = catalog
        self.previews = previews

    def run(self) -> None:
        try:
            self.completed.emit(apply_filename_tag_previews(self.catalog, self.previews))
        except sqlite3.Error as exc:
            self.failed.emit(str(exc))


class FilenameTagsDialog(QDialog):
    HEADERS = (
        "Status",
        "Filename",
        "Artist",
        "Title",
        "Album",
        "Year",
        "Genre",
        "Track",
        "Notes",
    )
    TAG_COLUMNS = {
        2: "artist",
        3: "title",
        4: "album",
        5: "year",
        6: "genre",
        7: "track_number",
    }

    def __init__(
        self,
        catalog: Catalog,
        tracks: list[AudioTrack],
        parent: QWidget | None = None,
        prepare_paths: Callable[[list[str]], dict[str, str] | None] | None = None,
        protected_terms: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.tracks = tracks
        self.prepare_paths = prepare_paths
        self.protected_terms = tuple(
            DEFAULT_PROTECTED_TERMS if protected_terms is None else protected_terms
        )
        self.previews: list[FilenameTagPreview] = []
        self.worker: FilenameTagsWorker | None = None
        self._worker_result: FilenameTagApplyResult | None = None
        self.settings = QSettings()
        self.setWindowTitle("Fill Tags from Filenames")
        self.resize(1120, 640)

        self.pattern_input = QLineEdit(
            str(
                self.settings.value(
                    "filenameTags/pattern",
                    "<artist> - <title> (<year>)",
                    str,
                )
            )
        )
        self.pattern_input.setPlaceholderText("<artist> - <title> (<year>)")
        self.pattern_input.setToolTip(
            "Pattern for a filename without its extension. Placeholders: <artist>, "
            "<title>, <album>, <year>/<tahun>, <genre>, <track>, <void>."
        )
        self.apply_button = QPushButton("Apply Tags")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._confirm_and_apply)

        pattern_row = QHBoxLayout()
        pattern_row.addWidget(self.pattern_input)

        self.info_label = QLabel(
            f"{len(tracks):,} track(s) will be checked. Fields not included in the "
            "pattern will keep their current tags."
        )
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        apply_audio_table_style(self.table)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 110)
        self.table.setColumnWidth(1, 260)
        self.table.setColumnWidth(2, 130)
        self.table.setColumnWidth(3, 180)
        self.table.verticalHeader().setVisible(False)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Filename pattern (without extension)"))
        layout.addLayout(pattern_row)
        layout.addWidget(QLabel(
            "Example: <artist> - <title> (<year>) matches "
            "The Beatles - Let It Be (1970).mp3; <track>. <title> matches "
            "041. purnama indah.mp3; <void> - <title> ignores the first part."
        ))
        self.placeholder_buttons: dict[str, QToolButton] = {}
        placeholder_row = QHBoxLayout()
        placeholder_row.setContentsMargins(0, 0, 0, 0)
        placeholder_row.setSpacing(4)
        placeholder_row.addWidget(QLabel("Insert placeholder:"))
        for token in ("track", "title", "artist", "album", "year", "genre", "void"):
            placeholder = f"<{token}>"
            button = QToolButton()
            button.setText(placeholder)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setToolTip(f"Insert {placeholder} at the cursor")
            button.setAccessibleName(f"Insert {token} placeholder")
            button.clicked.connect(partial(self._insert_placeholder, placeholder))
            self.placeholder_buttons[token] = button
            placeholder_row.addWidget(button)
        placeholder_row.addStretch(1)
        layout.addLayout(placeholder_row)
        self.placeholder_legend = QLabel(
            "Available placeholders: <artist> (Artist), <title> (Title), "
            "<album> (Album), <year>/<tahun> (Year), <genre> (Genre), "
            "<track> (Track Number), <void> (Ignored Part)."
        )
        self.placeholder_legend.setTextFormat(Qt.TextFormat.PlainText)
        self.placeholder_legend.setWordWrap(True)
        layout.addWidget(self.placeholder_legend)
        layout.addWidget(self.info_label)
        layout.addWidget(self.table)
        layout.addWidget(self.apply_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.pattern_input.textChanged.connect(self._build_preview)
        self._build_preview()

    def _insert_placeholder(
        self,
        placeholder: str,
        checked: bool = False,
    ) -> None:
        del checked
        self.pattern_input.insert(placeholder)

    def _clear_preview(self) -> None:
        self.previews = []
        self.table.setRowCount(0)
        self.apply_button.setEnabled(False)
        self.info_label.setText(
            "Preview cleared. Check the pattern and available placeholders."
        )

    def _build_preview(self) -> None:
        try:
            previews = preview_filename_tags(
                self.tracks,
                self.pattern_input.text(),
                self.protected_terms,
            )
        except ValueError:
            self._clear_preview()
            return

        self.previews = previews
        self.table.setRowCount(len(previews))
        matched = sum(item.matched for item in previews)
        for row, item in enumerate(previews):
            metadata = item.metadata
            values = (
                "Matched" if item.matched else "No match",
                Path(item.track.path).name,
                metadata.artist if metadata else "",
                metadata.title if metadata else "",
                metadata.album if metadata else "",
                metadata.year if metadata else "",
                metadata.genre if metadata else "",
                metadata.track_number if metadata else "",
                item.message,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                cell.setForeground(audio_extension_text_color(item.track.path))
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if item.matched and column in self.TAG_COLUMNS:
                    cell.setFlags(cell.flags() | Qt.ItemFlag.ItemIsEditable)
                    cell.setToolTip(
                        f"{value}\nDouble-click to correct before applying."
                    )
                self.table.setItem(row, column, cell)
        self.info_label.setText(
            f"Preview: {matched} matched, {len(previews) - matched} unmatched. "
            "Tags not parsed from the filename will remain unchanged. "
            "Double-click tag cells to correct values before applying."
        )
        self.apply_button.setEnabled(matched > 0)
        self.settings.setValue("filenameTags/pattern", self.pattern_input.text())

    def _confirm_and_apply(self) -> None:
        matched = sum(item.matched for item in self.previews)
        if not matched:
            return
        answer = ask_question(
            self,
            "Confirm Tag Changes",
            f"Apply the previewed tags to {matched} matching file(s)? "
            "The values shown, including corrections, will be saved.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._sync_preview_edits()
        if self.prepare_paths is not None:
            matched_previews = [
                preview
                for preview in self.previews
                if preview.matched and preview.metadata is not None
            ]
            corrected = self.prepare_paths(
                [preview.track.path for preview in matched_previews]
            )
            if corrected is None:
                return
            self.previews = [
                replace(
                    preview,
                    track=replace(
                        preview.track,
                        path=corrected.get(
                            normalize_path(preview.track.path),
                            preview.track.path,
                        ),
                    ),
                )
                if preview.matched and preview.metadata is not None
                else preview
                for preview in self.previews
            ]
            for row, preview in enumerate(self.previews):
                item = self.table.item(row, 1)
                if item is not None:
                    item.setText(Path(preview.track.path).name)

        self.apply_button.setEnabled(False)
        self.pattern_input.setEnabled(False)
        self.table.setEnabled(False)
        self.info_label.setText("Writing tags…")
        self.worker = FilenameTagsWorker(self.catalog, self.previews)
        self.worker.completed.connect(self._apply_completed)
        self.worker.failed.connect(self._apply_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _apply_completed(self, result: FilenameTagApplyResult) -> None:
        self._worker_result = result
        self.info_label.setText(
            f"Finished: {result.updated} file(s) updated, {len(result.failed)} failed."
        )
        if result.failed:
            QMessageBox.warning(
                self,
                "Tag Application Completed with Errors",
                f"Updated: {result.updated}\n\n" + "\n".join(result.failed[:10]),
            )
        else:
            show_success_dialog(
                self,
                "Tag Application Completed",
                f"Tags were updated for {result.updated} file(s).",
            )

    def _apply_failed(self, error: str) -> None:
        QMessageBox.critical(self, "Tag Application Failed", error)
        self.pattern_input.setEnabled(True)
        self.table.setEnabled(True)
        self._build_preview()

    def _sync_preview_edits(self) -> None:
        updated_previews: list[FilenameTagPreview] = []
        for row, preview in enumerate(self.previews):
            if not preview.matched or preview.metadata is None:
                updated_previews.append(preview)
                continue
            updates: dict[str, str] = {}
            for column, field in self.TAG_COLUMNS.items():
                item = self.table.item(row, column)
                if item is not None:
                    updates[field] = item.text()
            updated_previews.append(
                replace(
                    preview,
                    metadata=replace(preview.metadata, **updates),
                )
            )
        self.previews = updated_previews

    def _worker_finished(self) -> None:
        if self._worker_result is not None:
            self.accept()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.worker and self.worker.isRunning():
            event.ignore()
            return
        event.accept()
