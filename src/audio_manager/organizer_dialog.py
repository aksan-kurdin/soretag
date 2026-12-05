import os
import sqlite3
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QInputDialog,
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
from audio_manager.interaction_preferences import ask_question, show_success_dialog
from audio_manager.models import AudioTrack
from audio_manager.table_styles import (
    apply_audio_table_style,
    audio_extension_text_color,
)
from audio_manager.text_case import DEFAULT_PROTECTED_TERMS
from audio_manager.organizer import (
    OrganizationItem,
    OrganizationResult,
    build_organization_plan,
    execute_organization,
)


class OrganizationWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        catalog: Catalog,
        plan: list[OrganizationItem],
        destination_root: str,
    ) -> None:
        super().__init__()
        self.catalog = catalog
        self.plan = plan
        self.destination_root = destination_root

    def run(self) -> None:
        try:
            self.completed.emit(
                execute_organization(self.catalog, self.plan, self.destination_root)
            )
        except sqlite3.Error as exc:
            self.failed.emit(str(exc))


class OrganizerDialog(QDialog):
    def __init__(
        self,
        catalog: Catalog,
        tracks: list[AudioTrack],
        library_root: str,
        parent: QWidget | None = None,
        protected_terms: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.tracks = tracks
        self.library_root = Path(library_root).expanduser().resolve()
        self.protected_terms = tuple(
            DEFAULT_PROTECTED_TERMS if protected_terms is None else protected_terms
        )
        self.plan: list[OrganizationItem] = []
        self.worker: OrganizationWorker | None = None
        self.settings = QSettings()
        self._worker_result: OrganizationResult | None = None
        self.setWindowTitle("Organize Files by Template")
        self.resize(1000, 620)

        self.library_root_input = QLineEdit(str(self.library_root))
        self.library_root_input.setReadOnly(True)
        saved_destination = str(
            self.settings.value(
                "organizer/destination",
                str(self.library_root),
                str,
            )
        )
        if (
            self._is_within_library_root(saved_destination)
            and Path(saved_destination).is_dir()
        ):
            destination = Path(saved_destination).expanduser().resolve()
        else:
            destination = self.library_root
        self.destination_input = QLineEdit(str(destination))
        self.destination_input.setReadOnly(True)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse)
        self.new_folder_button = QPushButton("New Folder…")
        self.new_folder_button.clicked.connect(self._create_destination_folder)

        self.template_input = QLineEdit(
            str(
                self.settings.value(
                    "organizer/template",
                    "<artist>\\<title>-<year>.<ext>",
                    str,
                )
            )
        )
        self.template_input.setPlaceholderText("<artist>\\<title>-<year>.<ext>")
        self.template_input.setToolTip(
            "Placeholders: <artist>, <title>, <album>, <year> (or legacy <tahun>), "
            "<genre>, <track> (or legacy <track_number>), and <ext>. "
            "Folder separator: \\"
        )
        self.organize_button = QPushButton("Move Files")
        self.organize_button.setEnabled(False)
        self.organize_button.clicked.connect(self._confirm_and_organize)

        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination_input)
        destination_row.addWidget(self.browse_button)
        destination_row.addWidget(self.new_folder_button)
        template_row = QHBoxLayout()
        template_row.addWidget(self.template_input)

        self.info_label = QLabel(
            f"{len(tracks):,} track(s) will be checked. Files are not overwritten; "
            "name conflicts receive counters such as (2), (3), and so on."
        )
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("Status", "Source", "Destination", "Notes"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        apply_audio_table_style(self.table)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 120)
        self.table.setColumnWidth(1, 300)
        self.table.setColumnWidth(2, 400)
        self.table.verticalHeader().setVisible(False)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Library Root (fixed)"))
        layout.addWidget(self.library_root_input)
        layout.addWidget(QLabel("Destination folder (inside Library Root)"))
        layout.addLayout(destination_row)
        layout.addWidget(QLabel("Template relative to the destination folder"))
        layout.addLayout(template_row)
        layout.addWidget(QLabel(
            "Example: destination folder + template "
            "<artist>\\<title>-<year>.<ext>"
        ))
        self.placeholder_buttons: dict[str, QToolButton] = {}
        placeholder_row = QHBoxLayout()
        placeholder_row.setContentsMargins(0, 0, 0, 0)
        placeholder_row.setSpacing(4)
        placeholder_row.addWidget(QLabel("Insert placeholder:"))
        for token in ("artist", "title", "album", "year", "genre", "track", "ext"):
            placeholder = f"<{token}>"
            button = QToolButton()
            button.setText(placeholder)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setToolTip(f"Insert {placeholder} at the cursor")
            button.setAccessibleName(f"Insert {token} placeholder")
            button.clicked.connect(
                partial(self._insert_placeholder, placeholder)
            )
            self.placeholder_buttons[token] = button
            placeholder_row.addWidget(button)
        placeholder_row.addStretch(1)
        layout.addLayout(placeholder_row)
        layout.addWidget(self.info_label)
        layout.addWidget(self.table)
        layout.addWidget(self.organize_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.destination_input.textChanged.connect(self._build_preview)
        self.template_input.textChanged.connect(self._build_preview)
        self._build_preview()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose Destination Folder",
            self.destination_input.text(),
        )
        if folder:
            if not self._is_within_library_root(folder):
                QMessageBox.warning(
                    self,
                    "Folder Outside Library Root",
                    "Choose a destination folder inside the fixed Library Root.",
                )
                return
            self.destination_input.setText(
                str(Path(folder).expanduser().resolve())
            )

    def _create_destination_folder(self) -> None:
        parent = Path(self.destination_input.text()).expanduser().resolve()
        if not self._is_within_library_root(parent):
            QMessageBox.warning(
                self,
                "Invalid Destination Folder",
                "The destination folder must stay inside the fixed Library Root.",
            )
            return
        name, accepted = QInputDialog.getText(
            self,
            "Create Destination Folder",
            "New folder name:",
        )
        if not accepted:
            return
        name = name.strip()
        if (
            not name
            or name in {".", ".."}
            or "/" in name
            or "\\" in name
        ):
            QMessageBox.warning(
                self,
                "Invalid Folder Name",
                "Enter a single folder name without path separators.",
            )
            return

        destination = parent / name
        if not self._is_within_library_root(destination):
            QMessageBox.warning(
                self,
                "Folder Outside Library Root",
                "The new folder must stay inside the fixed Library Root.",
            )
            return
        try:
            destination.mkdir()
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Could Not Create Folder",
                str(exc),
            )
            return
        self.destination_input.setText(str(destination.resolve()))

    def _is_within_library_root(self, path: str | Path) -> bool:
        try:
            root = str(self.library_root.resolve())
            candidate = str(Path(path).expanduser().resolve())
            common = os.path.commonpath((root, candidate))
        except (OSError, ValueError):
            return False
        return normalize_path(common) == normalize_path(root)

    def _insert_placeholder(
        self,
        placeholder: str,
        checked: bool = False,
    ) -> None:
        del checked
        self.template_input.insert(placeholder)

    def _clear_preview(self, message: str) -> None:
        self.plan = []
        self.table.setRowCount(0)
        self.organize_button.setEnabled(False)
        self.info_label.setText(f"Preview unavailable: {message}")

    def _build_preview(self) -> None:
        self.settings.setValue("organizer/template", self.template_input.text())
        root = self.destination_input.text().strip()
        if not self._is_within_library_root(root):
            self._clear_preview(
                "The destination folder must stay inside the fixed Library Root."
            )
            return
        destination = Path(root).expanduser().resolve()
        if destination.is_dir():
            self.settings.setValue("organizer/destination", str(destination))
        try:
            plan = build_organization_plan(
                self.tracks,
                root,
                self.template_input.text(),
                self.protected_terms,
            )
        except ValueError as exc:
            self._clear_preview(str(exc))
            return

        self.plan = plan
        self.table.setRowCount(len(plan))
        ready = unchanged = invalid = 0
        for row, item in enumerate(plan):
            ready += item.status == "Ready"
            unchanged += item.status == "Unchanged"
            invalid += item.status == "Needs review"
            values = (
                item.status,
                item.source,
                item.destination,
                item.message,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                cell.setForeground(audio_extension_text_color(item.source))
                self.table.setItem(row, column, cell)
        self.info_label.setText(
            f"Preview: {ready} ready to move, {unchanged} already at the destination, "
            f"{invalid} need review."
        )
        self.organize_button.setEnabled(ready > 0)

    def _confirm_and_organize(self) -> None:
        ready = sum(item.status == "Ready" for item in self.plan)
        if not ready:
            return
        answer = ask_question(
            self,
            "Confirm Move",
            f"Move {ready} file(s) to the destination folder? Source files will be moved, "
            "and existing destination files will not be overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.organize_button.setEnabled(False)
        self.destination_input.setEnabled(False)
        self.template_input.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.new_folder_button.setEnabled(False)
        self.info_label.setText("Moving files…")
        self.worker = OrganizationWorker(
            self.catalog,
            self.plan,
            str(self.library_root),
        )
        self.worker.completed.connect(self._organization_completed)
        self.worker.failed.connect(self._organization_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _organization_completed(self, result: OrganizationResult) -> None:
        self._worker_result = result
        self.plan = []
        self.table.setRowCount(0)
        if result.failed:
            QMessageBox.warning(
                self,
                "Organizer Completed with Errors",
                f"Moved: {result.moved}\nUnchanged: {result.unchanged}\n\n"
                + "\n".join(result.failed[:10]),
            )
        else:
            show_success_dialog(
                self,
                "Organizer Completed",
                f"Successfully moved {result.moved} file(s).",
            )

    def _worker_finished(self) -> None:
        if self._worker_result is not None:
            self.accept()

    def _organization_failed(self, error: str) -> None:
        QMessageBox.critical(self, "Organizer Failed", error)
        self.destination_input.setEnabled(True)
        self.template_input.setEnabled(True)
        self.browse_button.setEnabled(True)
        self.new_folder_button.setEnabled(True)
        self._build_preview()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.worker and self.worker.isRunning():
            event.ignore()
            return
        event.accept()
