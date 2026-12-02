from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from audio_manager.models import AudioTrack
from audio_manager.table_styles import apply_audio_table_style


class ProperCasePreviewDialog(QDialog):
    HEADERS = ("Filename", "Field", "Current", "Proper Text")
    FIELDS = (
        ("artist", "Artist"),
        ("title", "Title"),
        ("album", "Album"),
        ("genre", "Genre"),
    )

    def __init__(
        self,
        changes: list[tuple[AudioTrack, dict[str, str]]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Check Case Preview")
        self.resize(820, 480)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        apply_audio_table_style(self.table)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 240)
        self.table.setColumnWidth(1, 100)
        self.table.setColumnWidth(2, 200)

        row_count = 0
        for track, fields in changes:
            for field, label in self.FIELDS:
                suggested = fields.get(field)
                current = getattr(track.metadata, field)
                if suggested is None or suggested == current:
                    continue
                row = self.table.rowCount()
                self.table.insertRow(row)
                values = (Path(track.path).name, label, current, suggested)
                items: list[QTableWidgetItem] = []
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.table.setItem(row, column, item)
                    items.append(item)
                items[0].setData(Qt.ItemDataRole.UserRole, track.path)
                items[1].setData(Qt.ItemDataRole.UserRole, field)
                items[3].setFlags(
                    items[3].flags() | Qt.ItemFlag.ItemIsEditable
                )
                row_count += 1

        self.info_label = QLabel(
            f"{row_count} suggested tag change(s). "
            "Double-click Proper Text cells to correct suggestions."
        )
        self.info_label.setWordWrap(True)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
        )
        apply_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Apply
        )
        if apply_button is not None:
            apply_button.clicked.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.info_label)
        layout.addWidget(self.table)
        layout.addWidget(self.button_box)

    @property
    def changes(self) -> dict[str, dict[str, str]]:
        changes: dict[str, dict[str, str]] = {}
        for row in range(self.table.rowCount()):
            filename = self.table.item(row, 0)
            field_item = self.table.item(row, 1)
            current = self.table.item(row, 2)
            proper_text = self.table.item(row, 3)
            if (
                filename is None
                or field_item is None
                or current is None
                or proper_text is None
            ):
                continue
            value = proper_text.text()
            if value == current.text():
                continue
            path = str(filename.data(Qt.ItemDataRole.UserRole))
            field = str(field_item.data(Qt.ItemDataRole.UserRole))
            changes.setdefault(path, {})[field] = value
        return changes
