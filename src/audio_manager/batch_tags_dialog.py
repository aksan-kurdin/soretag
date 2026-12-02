import sqlite3
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QThread,
    Signal,
)
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from audio_manager.batch_tags import (
    BatchTagPlanItem,
    BatchTagResult,
    apply_batch_tag_plan,
    build_batch_tag_plan,
)
from audio_manager.catalog import Catalog
from audio_manager.interaction_preferences import ask_question, show_success_dialog
from audio_manager.models import AudioTrack
from audio_manager.rating_ui import format_rating, populate_rating_combo
from audio_manager.table_styles import (
    apply_audio_table_style,
    audio_extension_text_color,
)


class BatchTrackModel(QAbstractTableModel):
    HEADERS = ("Title", "Artist", "Album", "Location")

    def __init__(self) -> None:
        super().__init__()
        self.tracks: list[AudioTrack] = []

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),
    ) -> int:
        return 0 if parent.isValid() else len(self.tracks)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),
    ) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self.tracks):
            return None
        track = self.tracks[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return track.path
        if role == Qt.ItemDataRole.ForegroundRole:
            return audio_extension_text_color(track.path)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        values = (
            track.metadata.title or Path(track.path).stem,
            track.metadata.artist,
            track.metadata.album,
            track.path,
        )
        return values[index.column()]

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def set_tracks(self, tracks: list[AudioTrack]) -> None:
        self.beginResetModel()
        self.tracks = tracks
        self.endResetModel()


class BatchTagWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, catalog: Catalog, plan: list[BatchTagPlanItem]) -> None:
        super().__init__()
        self.catalog = catalog
        self.plan = plan

    def run(self) -> None:
        try:
            self.completed.emit(apply_batch_tag_plan(self.catalog, self.plan))
        except sqlite3.Error as exc:
            self.failed.emit(str(exc))


class BatchTagsDialog(QDialog):
    def __init__(
        self,
        catalog: Catalog,
        tracks: list[AudioTrack],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.all_tracks = tracks
        self.model = BatchTrackModel()
        self.plan: list[BatchTagPlanItem] = []
        self.worker: BatchTagWorker | None = None
        self._worker_result: BatchTagResult | None = None
        self.setWindowTitle("Batch Tag Editor")
        self.resize(1240, 780)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter by title, artist, album, or path…")
        self.search_input.textChanged.connect(self._filter_tracks)

        self.track_table = QTableView()
        self.track_table.setModel(self.model)
        self.track_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.track_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        apply_audio_table_style(self.track_table)
        self.track_table.verticalHeader().setVisible(False)
        self.track_table.horizontalHeader().setStretchLastSection(True)
        self.track_table.setColumnWidth(0, 180)
        self.track_table.setColumnWidth(1, 150)
        self.track_table.setColumnWidth(2, 150)

        self.select_all_button = QPushButton("Select All Results")
        self.select_all_button.clicked.connect(self.track_table.selectAll)
        self.clear_selection_button = QPushButton("Clear Selection")
        self.clear_selection_button.clicked.connect(self.track_table.clearSelection)
        selection_buttons = QHBoxLayout()
        selection_buttons.addWidget(self.select_all_button)
        selection_buttons.addWidget(self.clear_selection_button)
        selection_buttons.addStretch(1)

        self.field_widgets: dict[str, tuple[QCheckBox, QLineEdit | QTextEdit]] = {}
        self._field_labels: dict[str, str] = {}
        self.title_input = self._add_field("title", "Title", QLineEdit())
        self.artist_input = self._add_field("artist", "Artist", QLineEdit())
        self.album_input = self._add_field("album", "Album", QLineEdit())
        self.year_input = self._add_field("year", "Year", QLineEdit())
        self.genre_input = self._add_field("genre", "Genre", QLineEdit())
        self.track_input = self._add_field("track_number", "Track Number", QLineEdit())
        self.lyrics_input = QTextEdit()
        self.lyrics_input.setMinimumHeight(100)
        self.lyrics_checkbox = QCheckBox("Edit Lyrics")
        self._add_field("lyrics", "Lyrics", self.lyrics_input, self.lyrics_checkbox)

        self.rating_checkbox = QCheckBox("Edit Rating")
        self.rating_input = QComboBox()
        populate_rating_combo(self.rating_input)

        self.preview_button = QPushButton("Preview Changes")
        self.preview_button.clicked.connect(self._build_preview)
        self.apply_button = QPushButton("Apply to Files")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._confirm_and_apply)

        editor = QWidget()
        form = QFormLayout(editor)
        for field in ("title", "artist", "album", "year", "genre", "track_number", "lyrics"):
            checkbox, widget = self.field_widgets[field]
            row = QHBoxLayout()
            row.addWidget(checkbox)
            row.addWidget(widget)
            form.addRow(self._field_labels[field], row)
        rating_row = QHBoxLayout()
        rating_row.addWidget(self.rating_checkbox)
        rating_row.addWidget(self.rating_input)
        form.addRow("Rating", rating_row)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(self.search_input)
        left_layout.addLayout(selection_buttons)
        left_layout.addWidget(self.track_table)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(editor)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.info_label = QLabel(
            "Select tracks, then check only the fields you want to change. "
            "Unchecked fields will remain unchanged."
        )
        self.preview_table = QTableWidget(0, 2)
        self.preview_table.setHorizontalHeaderLabels(("File", "Changes"))
        self.preview_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        apply_audio_table_style(self.preview_table)
        self.preview_table.horizontalHeader().setStretchLastSection(True)
        self.preview_table.setColumnWidth(0, 360)
        self.preview_table.verticalHeader().setVisible(False)

        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.preview_button)
        actions.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.addWidget(splitter)
        layout.addWidget(self.info_label)
        layout.addWidget(self.preview_table)
        layout.addLayout(actions)

        self.model.set_tracks(tracks)
        self.track_table.selectionModel().selectionChanged.connect(self._invalidate_plan)
        for checkbox, widget in self.field_widgets.values():
            checkbox.toggled.connect(widget.setEnabled)
            checkbox.toggled.connect(self._invalidate_plan)
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._invalidate_plan)
            else:
                widget.textChanged.connect(self._invalidate_plan)
        self.rating_checkbox.toggled.connect(self.rating_input.setEnabled)
        self.rating_checkbox.toggled.connect(self._invalidate_plan)
        self.rating_input.currentIndexChanged.connect(self._invalidate_plan)

    def _add_field(
        self,
        name: str,
        label: str,
        widget: QLineEdit | QTextEdit,
        checkbox: QCheckBox | None = None,
    ) -> QWidget:
        field_checkbox = checkbox or QCheckBox(f"Change {label.lower()}")
        widget.setEnabled(False)
        self.field_widgets[name] = (field_checkbox, widget)
        self._field_labels[name] = label
        return widget

    def _filter_tracks(self, query: str) -> None:
        needle = query.casefold().strip()
        filtered = [
            track
            for track in self.all_tracks
            if not needle
            or needle in (
                f"{track.metadata.title} {track.metadata.artist} "
                f"{track.metadata.album} {track.path}"
            ).casefold()
        ]
        self.model.set_tracks(filtered)
        self._invalidate_plan()

    def _selected_tracks(self) -> list[AudioTrack]:
        rows = sorted({index.row() for index in self.track_table.selectionModel().selectedRows()})
        return [self.model.tracks[row] for row in rows]

    def _collect_changes(self) -> tuple[dict[str, str], int | None]:
        fields: dict[str, str] = {}
        for name, (checkbox, widget) in self.field_widgets.items():
            if not checkbox.isChecked():
                continue
            if isinstance(widget, QLineEdit):
                fields[name] = widget.text().strip()
            elif isinstance(widget, QTextEdit):
                fields[name] = widget.toPlainText().strip()
        rating = int(self.rating_input.currentData()) if self.rating_checkbox.isChecked() else None
        return fields, rating

    def _invalidate_plan(self, *_: object) -> None:
        self.plan = []
        self.preview_table.setRowCount(0)
        self.apply_button.setEnabled(False)

    def _build_preview(self) -> None:
        selected = self._selected_tracks()
        if not selected:
            QMessageBox.information(
                self,
                "No Tracks Selected",
                "Select at least one track.",
            )
            return
        fields, rating = self._collect_changes()
        try:
            self.plan = build_batch_tag_plan(selected, fields, rating)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Changes", str(exc))
            return

        self.preview_table.setRowCount(len(self.plan))
        updates: list[str] = []
        for name, value in fields.items():
            label = self._field_labels[name]
            display = value if value else "[clear tag value]"
            updates.append(f"{label}: {display}")
        if rating is not None:
            updates.append("Rating: " + (format_rating(rating) or "No rating"))
        for row, item in enumerate(self.plan):
            for column, value in enumerate((Path(item.path).name, " | ".join(updates))):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                cell.setForeground(audio_extension_text_color(item.path))
                self.preview_table.setItem(row, column, cell)
        self.info_label.setText(
            f"Preview: {len(self.plan)} track(s); "
            f"{len(fields) + (rating is not None)} change type(s) per track. "
            "Checked fields with empty values will be cleared."
        )
        self.apply_button.setEnabled(bool(self.plan))

    def _confirm_and_apply(self) -> None:
        if not self.plan:
            return
        clears_existing_values = any(
            not value
            for item in self.plan
            for value in item.fields.values()
        ) or any(item.rating == 0 for item in self.plan)
        answer = ask_question(
            self,
            "Confirm Batch Tag Changes",
            f"Apply the previewed changes to {len(self.plan)} file(s)? "
            "Checked tags with empty values will be removed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=clears_existing_values,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._set_controls_enabled(False)
        self.info_label.setText("Writing tag changes…")
        self.worker = BatchTagWorker(self.catalog, self.plan)
        self.worker.completed.connect(self._apply_completed)
        self.worker.failed.connect(self._apply_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _apply_completed(self, result: BatchTagResult) -> None:
        self._worker_result = result
        if result.failed:
            QMessageBox.warning(
                self,
                "Batch Tag Edit Completed with Errors",
                f"Updated: {result.updated}\nFailed: {len(result.failed)}\n\n"
                + "\n".join(result.failed[:10]),
            )
        else:
            show_success_dialog(
                self,
                "Batch Tag Edit Completed",
                f"Successfully updated {result.updated} file(s).",
            )

    def _apply_failed(self, error: str) -> None:
        QMessageBox.critical(self, "Batch Tag Edit Failed", error)
        self._set_controls_enabled(True)
        self._invalidate_plan()

    def _set_controls_enabled(self, enabled: bool) -> None:
        for widget in (
            self.search_input,
            self.track_table,
            self.select_all_button,
            self.clear_selection_button,
            self.preview_button,
            self.apply_button,
            self.rating_checkbox,
        ):
            widget.setEnabled(enabled)
        self.rating_input.setEnabled(enabled and self.rating_checkbox.isChecked())
        for checkbox, widget in self.field_widgets.values():
            checkbox.setEnabled(enabled)
            widget.setEnabled(enabled and checkbox.isChecked())

    def _worker_finished(self) -> None:
        if self._worker_result is not None:
            self.accept()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.worker and self.worker.isRunning():
            event.ignore()
            return
        event.accept()
