from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTableView


_AUDIO_TABLE_STYLESHEET = (
    "QTableView, QTableWidget {"
    " background-color: #FFFFFF;"
    " alternate-background-color: #EAF4FF;"
    " gridline-color: #C6D9EA;"
    " selection-background-color: #2563EB;"
    " selection-color: #FFFFFF;"
    "}"
    "QHeaderView::section {"
    " background-color: #082F49;"
    " color: #A5F3FC;"
    " font-weight: bold;"
    " border: 1px solid #164E63;"
    " padding: 5px;"
    "}"
)

AUDIO_EXTENSION_TEXT_COLORS: dict[str, str] = {
    ".mp3": "#000000",
    ".m4a": "#1D4ED8",
    ".wma": "#0F766E",
}


def apply_audio_table_style(table: QTableView) -> None:
    table.setAlternatingRowColors(True)
    table.verticalHeader().setDefaultSectionSize(24)
    table.horizontalHeader().setFixedHeight(30)
    table.setStyleSheet(_AUDIO_TABLE_STYLESHEET)


def audio_extension_text_color(path: str) -> QColor:
    extension = Path(path).suffix.casefold()
    return QColor(AUDIO_EXTENSION_TEXT_COLORS.get(extension, "#475569"))
