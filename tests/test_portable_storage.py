import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings

from audio_manager.main_window import (
    _configure_portable_settings,
    _database_path,
)


class PortableStorageTests(unittest.TestCase):
    def test_database_is_stored_in_data_next_to_frozen_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "SORETAG.exe"
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
            ):
                self.assertEqual(
                    _database_path(),
                    Path(temporary) / "data" / "library.sqlite3",
                )

    def test_frozen_app_uses_local_ini_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "SORETAG.exe"
            data_directory = Path(temporary) / "data"
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                patch.object(QSettings, "setDefaultFormat") as set_default_format,
                patch.object(QSettings, "setPath") as set_path,
            ):
                _configure_portable_settings()

            self.assertTrue(data_directory.is_dir())
            set_default_format.assert_called_once_with(
                QSettings.Format.IniFormat
            )
            set_path.assert_called_once_with(
                QSettings.Format.IniFormat,
                QSettings.Scope.UserScope,
                str(data_directory),
            )
