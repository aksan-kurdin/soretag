import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.duplicate_dialog import DuplicateFinderDialog
from audio_manager.duplicate_finder import scan_duplicate_matches
from audio_manager.models import AudioMetadata, AudioTrack


class DuplicateFinderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_hash_detects_identical_content_and_keep_both_suppresses_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "Hartati - Resah.mp3"
            second = base / "Hartati - Resah (2).m4a"
            first.write_bytes(b"identical audio bytes")
            second.write_bytes(b"identical audio bytes")
            catalog = Catalog(base / "catalog.sqlite3")
            tracks = [_track(first), _track(second)]

            result = scan_duplicate_matches(catalog, tracks)

            self.assertEqual(len(result.matches), 1)
            match = result.matches[0]
            self.assertEqual(match.category, "Exact file copy")
            catalog.ignore_duplicate_pair(
                match.path_a,
                match.signature_a,
                match.path_b,
                match.signature_b,
            )
            repeated = scan_duplicate_matches(catalog, tracks)
            self.assertEqual(repeated.matches, ())

    def test_metadata_and_copy_suffix_find_possible_match_not_exact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "Hartati - Resah.mp3"
            second = base / "Hartati - Resah (2).m4a"
            first.write_bytes(b"original audio")
            second.write_bytes(b"transcoded audio")
            catalog = Catalog(base / "catalog.sqlite3")
            metadata = AudioMetadata(artist="Hartati", title="Resah")

            result = scan_duplicate_matches(
                catalog,
                [_track(first, metadata), _track(second, metadata)],
            )

            self.assertEqual(len(result.matches), 1)
            match = result.matches[0]
            self.assertEqual(match.category, "Possible match")
            self.assertIn("artist and title tags match", match.reason)
            self.assertIn("filenames match", match.reason)

    def test_dialog_can_open_cutter_keep_pair_or_delete_one_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "Song.mp3"
            second = base / "Song (2).mp3"
            first.write_bytes(b"same audio")
            second.write_bytes(b"same audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(base))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist"), 0),
            ):
                catalog.synchronize()

            dialog = DuplicateFinderDialog(catalog)
            try:
                _wait_for_scan(self, dialog)
                self.assertEqual(dialog.match_list.count(), 1)
                self.assertTrue(dialog.compare_button.isEnabled())

                with patch(
                    "audio_manager.duplicate_dialog.MP3CutterDialog"
                ) as cutter:
                    dialog._compare_in_cutter()
                cutter.assert_called_once()
                self.assertEqual(
                    set(cutter.call_args.args[1]),
                    {normalize_path(str(first)), normalize_path(str(second))},
                )

                dialog.files_table.clearSelection()
                dialog.files_table.selectRow(0)
                self.assertTrue(dialog.delete_button.isEnabled())
                with patch(
                    "audio_manager.duplicate_dialog.QMessageBox.warning",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    dialog._delete_selected()
                self.assertEqual(sum(path.exists() for path in (first, second)), 1)
                self.assertEqual(dialog.match_list.count(), 0)
            finally:
                dialog.close()
                dialog.deleteLater()
                self.app.processEvents()

    def test_keep_both_dialog_action_persists_intentional_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "Song.mp3"
            second = base / "Song (2).mp3"
            first.write_bytes(b"same audio")
            second.write_bytes(b"same audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(base))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist"), 0),
            ):
                catalog.synchronize()

            dialog = DuplicateFinderDialog(catalog)
            try:
                _wait_for_scan(self, dialog)
                match = dialog._current_match()
                self.assertIsNotNone(match)
                if match is None:
                    self.fail("The duplicate pair was not selected.")
                dialog._keep_both()

                self.assertEqual(dialog.match_list.count(), 0)
                self.assertTrue(
                    catalog.duplicate_pair_is_ignored(
                        match.path_a,
                        match.signature_a,
                        match.path_b,
                        match.signature_b,
                    )
                )
            finally:
                dialog.close()
                dialog.deleteLater()
                self.app.processEvents()


def _track(path: Path, metadata: AudioMetadata = AudioMetadata()) -> AudioTrack:
    stat = path.stat()
    return AudioTrack(
        normalize_path(str(path)),
        metadata,
        0,
        stat.st_size,
        stat.st_mtime_ns,
    )


def _wait_for_scan(test_case: unittest.TestCase, dialog: DuplicateFinderDialog) -> None:
    worker = dialog._scan_worker
    if worker is None:
        test_case.fail("The duplicate scan worker did not start.")
    test_case.assertTrue(worker.wait(5000))
    QTest.qWait(50)


if __name__ == "__main__":
    unittest.main()
