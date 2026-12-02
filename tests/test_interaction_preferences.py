import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from audio_manager.interaction_preferences import (
    SHOW_CONFIRMATIONS_KEY,
    SHOW_SUCCESS_DIALOGS_KEY,
    ask_question,
    ask_warning,
    show_success_dialog,
)


class InteractionPreferencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setOrganizationName("AudioLibraryManagerTests")
        cls.app.setApplicationName("TrackBrowserTests")

    def setUp(self) -> None:
        self.settings = QSettings()
        self.settings.clear()
        self.parent = QWidget()

    def tearDown(self) -> None:
        self.parent.close()
        self.parent.deleteLater()
        self.app.processEvents()

    def test_hidden_non_destructive_confirmation_proceeds_without_dialog(self) -> None:
        self.settings.setValue(SHOW_CONFIRMATIONS_KEY, False)
        with patch(
            "audio_manager.interaction_preferences.QMessageBox.question"
        ) as question:
            answer = ask_question(
                self.parent,
                "Apply?",
                "Apply this change?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )

        self.assertEqual(answer, QMessageBox.StandardButton.Yes)
        question.assert_not_called()

    def test_destructive_confirmation_remains_visible_when_disabled(self) -> None:
        self.settings.setValue(SHOW_CONFIRMATIONS_KEY, False)
        with patch(
            "audio_manager.interaction_preferences.QMessageBox.warning",
            return_value=QMessageBox.StandardButton.Cancel,
        ) as warning:
            answer = ask_warning(
                self.parent,
                "Delete?",
                "Delete this file?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
                destructive=True,
            )

        self.assertEqual(answer, QMessageBox.StandardButton.Cancel)
        warning.assert_called_once()

    def test_success_dialog_visibility_follows_preference(self) -> None:
        with patch(
            "audio_manager.interaction_preferences.QMessageBox.information"
        ) as information:
            self.settings.setValue(SHOW_SUCCESS_DIALOGS_KEY, False)
            show_success_dialog(self.parent, "Saved", "The tags were saved.")
            information.assert_not_called()

            self.settings.setValue(SHOW_SUCCESS_DIALOGS_KEY, True)
            show_success_dialog(self.parent, "Saved", "The tags were saved.")
            information.assert_called_once()


if __name__ == "__main__":
    unittest.main()
