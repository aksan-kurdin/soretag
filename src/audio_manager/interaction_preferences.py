from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox, QWidget


ADVANCE_AFTER_SAVE_KEY = "behavior/advance_after_save"
SHOW_CONFIRMATIONS_KEY = "behavior/show_confirmations"
SHOW_SUCCESS_DIALOGS_KEY = "behavior/show_success_dialogs"


def ask_question(
    parent: QWidget,
    title: str,
    text: str,
    buttons: QMessageBox.StandardButton,
    default_button: QMessageBox.StandardButton,
    *,
    destructive: bool = False,
) -> QMessageBox.StandardButton:
    if not _confirmations_enabled() and not destructive:
        return _affirmative_button(buttons, default_button)
    return QMessageBox.question(parent, title, text, buttons, default_button)


def ask_warning(
    parent: QWidget,
    title: str,
    text: str,
    buttons: QMessageBox.StandardButton,
    default_button: QMessageBox.StandardButton,
    *,
    destructive: bool = False,
) -> QMessageBox.StandardButton:
    if not _confirmations_enabled() and not destructive:
        return _affirmative_button(buttons, default_button)
    return QMessageBox.warning(parent, title, text, buttons, default_button)


def show_success_dialog(parent: QWidget, title: str, text: str) -> None:
    if _setting_bool(SHOW_SUCCESS_DIALOGS_KEY, False):
        QMessageBox.information(parent, title, text)


def _confirmations_enabled() -> bool:
    return _setting_bool(SHOW_CONFIRMATIONS_KEY, True)


def _setting_bool(key: str, default: bool) -> bool:
    value = QSettings().value(key, default, bool)
    return value if isinstance(value, bool) else default


def _affirmative_button(
    buttons: QMessageBox.StandardButton,
    default_button: QMessageBox.StandardButton,
) -> QMessageBox.StandardButton:
    for button in (
        QMessageBox.StandardButton.Yes,
        QMessageBox.StandardButton.YesToAll,
        QMessageBox.StandardButton.Ok,
        QMessageBox.StandardButton.Save,
        QMessageBox.StandardButton.Apply,
        QMessageBox.StandardButton.Open,
        QMessageBox.StandardButton.Retry,
    ):
        if buttons & button:
            return button
    return default_button
