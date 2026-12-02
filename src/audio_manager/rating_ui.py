from PySide6.QtWidgets import QComboBox


def format_rating(rating: int) -> str:
    return "★" * rating


def populate_rating_combo(combo: QComboBox) -> None:
    combo.setStyleSheet(
        "QComboBox { color: #000000; } "
        "QComboBox QAbstractItemView { color: #000000; }"
    )
    combo.addItem("No rating", 0)
    for rating in range(1, 6):
        combo.addItem(format_rating(rating), rating)
