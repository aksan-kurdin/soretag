import sqlite3
import subprocess
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.interaction_preferences import ask_warning, show_success_dialog
from audio_manager.duplicate_finder import (
    DuplicateMatch,
    DuplicateScanResult,
    scan_duplicate_matches,
)
from audio_manager.models import AudioTrack
from audio_manager.mp3_cutter_dialog import MP3CutterDialog
from audio_manager.table_styles import apply_audio_table_style


class DuplicateScanWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, catalog: Catalog, tracks: list[AudioTrack]) -> None:
        super().__init__()
        self.catalog = catalog
        self.tracks = tracks

    def run(self) -> None:
        try:
            result = scan_duplicate_matches(
                self.catalog,
                self.tracks,
                self.progress.emit,
            )
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.failed.emit(str(exc))
        else:
            self.completed.emit(result)


class DuplicateFinderDialog(QDialog):
    sourceWillBeModified = Signal(str)
    sourceDeleted = Signal(str)
    trackChanged = Signal(str)

    def __init__(self, catalog: Catalog, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self._tracks_by_path: dict[str, AudioTrack] = {}
        self._matches: list[DuplicateMatch] = []
        self._scan_worker: DuplicateScanWorker | None = None
        self._rescan_after_cutter = False
        self.setWindowTitle("Find Duplicate Files")
        self.resize(1120, 620)

        self.status_label = QLabel("Preparing duplicate scan…")
        self.status_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.rescan_button = QPushButton("Scan Again")
        self.rescan_button.clicked.connect(self._start_scan)

        self.match_list = QListWidget()
        self.match_list.currentRowChanged.connect(self._show_match)
        match_panel = QVBoxLayout()
        match_panel.addWidget(QLabel("Candidate file pairs"))
        match_panel.addWidget(self.match_list, 1)
        match_widget = QWidget()
        match_widget.setLayout(match_panel)

        self.reason_label = QLabel("Select a pair to inspect it.")
        self.reason_label.setWordWrap(True)
        self.files_table = QTableWidget(0, 5)
        self.files_table.setHorizontalHeaderLabels(
            ("File", "Format", "Size", "Artist", "Title")
        )
        self.files_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.files_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.files_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.horizontalHeader().setStretchLastSection(True)
        self.files_table.setColumnWidth(0, 270)
        self.files_table.setColumnWidth(1, 70)
        self.files_table.setColumnWidth(2, 95)
        self.files_table.setColumnWidth(3, 160)
        apply_audio_table_style(self.files_table)
        self.files_table.itemSelectionChanged.connect(self._update_actions)

        details_panel = QVBoxLayout()
        details_panel.addWidget(self.reason_label)
        details_panel.addWidget(self.files_table, 1)
        details_widget = QWidget()
        details_widget.setLayout(details_panel)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(match_widget)
        splitter.addWidget(details_widget)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

        self.open_location_button = QPushButton("Open Location")
        self.open_location_button.clicked.connect(self._open_location)
        self.keep_both_button = QPushButton("Keep Both")
        self.keep_both_button.clicked.connect(self._keep_both)
        self.delete_button = QPushButton("Delete Selected…")
        self.delete_button.clicked.connect(self._delete_selected)
        self.compare_button = QPushButton("Compare in MP3 Cutter")
        self.compare_button.clicked.connect(self._compare_in_cutter)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)

        actions = QHBoxLayout()
        actions.addWidget(self.rescan_button)
        actions.addStretch(1)
        actions.addWidget(self.open_location_button)
        actions.addWidget(self.keep_both_button)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.compare_button)
        actions.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(splitter, 1)
        layout.addLayout(actions)
        self._update_actions()
        self._start_scan()

    def _start_scan(self) -> None:
        if self._scan_worker is not None:
            return
        try:
            tracks = self.catalog.list_tracks()
        except sqlite3.Error as exc:
            QMessageBox.critical(self, "Could Not Scan Duplicates", str(exc))
            return
        self._tracks_by_path = {
            normalize_path(track.path): track for track in tracks
        }
        self._matches = []
        self._populate_matches()
        self.progress_bar.setRange(0, max(1, len(tracks)))
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Checking {len(tracks):,} cataloged file(s)…")
        self._scan_worker = DuplicateScanWorker(self.catalog, tracks)
        self._scan_worker.completed.connect(self._scan_completed)
        self._scan_worker.failed.connect(self._scan_failed)
        self._scan_worker.progress.connect(self._scan_progress)
        self._scan_worker.finished.connect(self._scan_finished)
        self._update_actions()
        self._scan_worker.start()

    def _scan_progress(self, current: int, total: int) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(current)
        self.status_label.setText(
            f"Checking file hashes: {current:,} of {total:,}"
        )

    def _scan_completed(self, result: DuplicateScanResult) -> None:
        self._matches = list(result.matches)
        self._populate_matches()
        self.progress_bar.setValue(self.progress_bar.maximum())
        self.status_label.setText(
            f"Found {len(self._matches):,} duplicate pair(s)."
            if self._matches
            else "No duplicate pairs found."
        )
        if result.errors:
            details = "\n".join(result.errors[:10])
            if len(result.errors) > 10:
                details += f"\n…and {len(result.errors) - 10} more."
            QMessageBox.warning(
                self,
                "Some Files Could Not Be Checked",
                details,
            )

    def _scan_failed(self, error: str) -> None:
        self._matches = []
        self._populate_matches()
        self.status_label.setText("Duplicate scan failed.")
        QMessageBox.critical(self, "Duplicate Scan Failed", error)

    def _scan_finished(self) -> None:
        self._scan_worker = None
        self.rescan_button.setEnabled(True)
        self._update_actions()

    def _populate_matches(self) -> None:
        self.match_list.blockSignals(True)
        self.match_list.clear()
        for index, match in enumerate(self._matches):
            item = QListWidgetItem(
                f"{match.category}: {Path(match.path_a).name} ↔ "
                f"{Path(match.path_b).name}"
            )
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setToolTip(match.reason)
            self.match_list.addItem(item)
        self.match_list.blockSignals(False)
        if self._matches:
            self.match_list.setCurrentRow(0)
        else:
            self._show_match(-1)

    def _show_match(self, row: int) -> None:
        if row < 0 or row >= len(self._matches):
            self.files_table.setRowCount(0)
            self.reason_label.setText("Select a pair to inspect it.")
            self._update_actions()
            return
        match = self._matches[row]
        self.reason_label.setText(match.reason)
        self.files_table.setRowCount(2)
        for file_row, path in enumerate((match.path_a, match.path_b)):
            track = self._tracks_by_path.get(normalize_path(path))
            values = (
                Path(path).name,
                Path(path).suffix.lower().removeprefix(".").upper(),
                _format_file_size(track.file_size if track else 0),
                track.metadata.artist if track else "",
                track.metadata.title if track else "",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(path)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, path)
                self.files_table.setItem(file_row, column, item)
        self.files_table.clearSelection()
        selection_model = self.files_table.selectionModel()
        for row_index in range(2):
            selection_model.select(
                self.files_table.model().index(row_index, 0),
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        self._update_actions()

    def _selected_paths(self) -> list[str]:
        paths: list[str] = []
        for index in sorted(
            self.files_table.selectionModel().selectedRows(),
            key=lambda item: item.row(),
        ):
            item = self.files_table.item(index.row(), 0)
            if item is not None:
                path = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(path, str):
                    paths.append(path)
        return paths

    def _current_match(self) -> DuplicateMatch | None:
        row = self.match_list.currentRow()
        return self._matches[row] if 0 <= row < len(self._matches) else None

    def _update_actions(self) -> None:
        busy = self._scan_worker is not None
        selected_paths = self._selected_paths()
        match = self._current_match()
        self.rescan_button.setEnabled(not busy)
        self.open_location_button.setEnabled(not busy and len(selected_paths) == 1)
        self.keep_both_button.setEnabled(not busy and match is not None)
        self.delete_button.setEnabled(not busy and len(selected_paths) == 1)
        self.compare_button.setEnabled(
            not busy
            and match is not None
            and Path(match.path_a).suffix.lower() == ".mp3"
            and Path(match.path_b).suffix.lower() == ".mp3"
        )

    def _open_location(self) -> None:
        paths = self._selected_paths()
        if len(paths) != 1:
            return
        try:
            subprocess.Popen(["explorer.exe", f"/select,{paths[0]}"])
        except OSError as exc:
            QMessageBox.warning(self, "Could Not Open Location", str(exc))

    def _keep_both(self) -> None:
        match = self._current_match()
        if match is None:
            return
        try:
            self.catalog.ignore_duplicate_pair(
                match.path_a,
                match.signature_a,
                match.path_b,
                match.signature_b,
            )
        except sqlite3.Error as exc:
            QMessageBox.critical(self, "Could Not Save Decision", str(exc))
            return
        self._matches.remove(match)
        self.status_label.setText(
            "This pair will be kept and won't be shown again unless its content changes."
        )
        show_success_dialog(
            self,
            "Duplicate Pair Kept",
            "This pair will remain in the catalog and won't be shown again unless "
            "either file's content changes.",
        )
        self._populate_matches()

    def _delete_selected(self) -> None:
        paths = self._selected_paths()
        if len(paths) != 1:
            return
        path = paths[0]
        answer = ask_warning(
            self,
            "Delete Duplicate File?",
            f"Permanently delete this file and remove it from the catalog?\n\n"
            f"{path}\n\nThis action cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.sourceWillBeModified.emit(path)
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            QMessageBox.critical(self, "Could Not Delete File", str(exc))
            return

        catalog_updated = True
        try:
            removed = self.catalog.remove_track(path)
        except sqlite3.Error as exc:
            catalog_updated = False
            QMessageBox.warning(
                self,
                "File Deleted; Catalog Update Failed",
                f"The file was deleted, but the catalog could not be updated:\n{exc}",
            )
        else:
            if not removed:
                catalog_updated = False
                QMessageBox.warning(
                    self,
                    "File Deleted; Catalog Entry Not Found",
                    "The file was deleted, but no matching catalog entry was found.",
                )
        self.sourceDeleted.emit(path)
        self._tracks_by_path.pop(normalize_path(path), None)
        self._matches = [
            match
            for match in self._matches
            if normalize_path(path) not in {
                normalize_path(match.path_a),
                normalize_path(match.path_b),
            }
        ]
        self._populate_matches()
        if catalog_updated:
            show_success_dialog(
                self,
                "Duplicate File Deleted",
                f"Deleted the duplicate file:\n{path}",
            )

    def _compare_in_cutter(self) -> None:
        match = self._current_match()
        if match is None or not self.compare_button.isEnabled():
            return
        dialog = MP3CutterDialog(
            self.catalog,
            [match.path_a, match.path_b],
            self,
        )
        dialog.sourceWillBeModified.connect(self.sourceWillBeModified.emit)
        dialog.sourceDeleted.connect(self._cutter_file_deleted)
        dialog.trackChanged.connect(self._cutter_track_changed)
        dialog.exec()
        if self._rescan_after_cutter:
            self._rescan_after_cutter = False
            self._start_scan()

    def _cutter_file_deleted(self, path: str) -> None:
        self.sourceDeleted.emit(path)
        self._rescan_after_cutter = True

    def _cutter_track_changed(self, path: str) -> None:
        self.trackChanged.emit(path)
        self._rescan_after_cutter = True

    def reject(self) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self.status_label.setText("Wait for the duplicate scan to finish before closing.")
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self.status_label.setText("Wait for the duplicate scan to finish before closing.")
            event.ignore()
            return
        event.accept()


def _format_file_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"
