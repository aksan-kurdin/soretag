import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from audio_manager.metadata_lookup_dialog import MetadataLookupDialog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.musicbrainz import MetadataCandidate


class MetadataNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tracks: list[AudioTrack] = []
        for index in range(3):
            path = str(Path(self.temp_dir.name) / f"track-{index}.mp3")
            Path(path).touch()
            self.tracks.append(
                AudioTrack(
                    path=path,
                    metadata=AudioMetadata(
                        title=f"Title {index}",
                        artist=f"Artist {index}",
                    ),
                    rating=0,
                    file_size=0,
                    modified_ns=0,
                )
            )
        self.dialog = MetadataLookupDialog(
            self.tracks[1].metadata.title,
            self.tracks[1].metadata.artist,
            self.tracks,
            self.tracks[1].path,
        )

    def tearDown(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temp_dir.cleanup()

    def test_previous_and_next_follow_active_list_without_wrapping(self) -> None:
        changes: list[AudioTrack] = []
        self.dialog.target_changed.connect(changes.append)

        self.dialog.previous_file_button.click()
        self.assertEqual(self.dialog.current_path, self.tracks[0].path)
        self.assertEqual(self.dialog.title_input.text(), "Title 0")
        self.assertFalse(self.dialog.previous_file_button.isEnabled())
        self.assertTrue(self.dialog.next_file_button.isEnabled())

        self.dialog.next_file_button.click()
        self.dialog.next_file_button.click()
        self.assertEqual(self.dialog.current_path, self.tracks[2].path)
        self.assertEqual(changes, [self.tracks[0], self.tracks[1], self.tracks[2]])
        self.assertTrue(self.dialog.previous_file_button.isEnabled())
        self.assertFalse(self.dialog.next_file_button.isEnabled())

    def test_fingerprint_lookup_reports_missing_configuration(self) -> None:
        self.dialog._identify_by_audio()
        self.assertIn("application key", self.dialog.status_label.text())
        self.assertIsNone(self.dialog._fingerprint_process)

        self.dialog._acoustid_client_key = "application-key"
        self.dialog._fpcalc_path = str(
            Path(self.temp_dir.name) / "missing-fpcalc.exe"
        )
        self.dialog._identify_by_audio()
        self.assertIn("fpcalc.exe was not found", self.dialog.status_label.text())
        self.assertIsNone(self.dialog._fingerprint_process)

    def test_apply_is_explicit_and_leaves_dialog_open_for_next_track(self) -> None:
        applied: list[tuple[str, MetadataCandidate]] = []
        finished: list[int] = []
        self.dialog.apply_requested.connect(
            lambda path, candidate: applied.append((path, candidate))
        )
        self.dialog.finished.connect(finished.append)
        candidate = MetadataCandidate(
            recording_id="recording-id",
            score=100,
            metadata=AudioMetadata(title="Online title", artist="Online artist"),
        )
        self.dialog._show_candidates([candidate])
        self.dialog.results.selectRow(0)

        self.dialog.next_file_button.click()
        self.assertEqual(applied, [])
        self.assertIsNone(self.dialog._selected_candidate)

        self.dialog._show_candidates([candidate])
        self.dialog.results.selectRow(0)
        self.dialog.apply_button.click()
        self.assertEqual(applied, [(self.tracks[2].path, candidate)])
        self.assertEqual(finished, [])

        self.dialog.mark_applied(candidate.metadata)
        self.assertTrue(self.dialog.has_applied)
        self.assertFalse(self.dialog.apply_button.isEnabled())
        self.dialog.previous_file_button.click()
        self.assertEqual(self.dialog.current_path, self.tracks[1].path)

    def test_selected_release_can_supply_optional_cover_artwork(self) -> None:
        candidate = MetadataCandidate(
            recording_id="recording-id",
            score=100,
            metadata=AudioMetadata(title="Online title"),
            release_id="110ec58a-a0f2-4ac4-8393-c866d813b8d1",
        )
        with patch.object(self.dialog, "_fetch_cover_artwork") as fetch_cover:
            self.dialog._show_candidates([candidate])
            self.dialog.results.selectRow(0)
            fetch_cover.assert_called_once_with(candidate)

        self.dialog._cover_artwork_data = b"\x89PNG\r\n\x1a\nartwork"
        self.dialog.use_cover_artwork_checkbox.setEnabled(True)
        self.dialog.use_cover_artwork_checkbox.setChecked(True)
        self.assertEqual(
            self.dialog.cover_artwork_to_apply,
            b"\x89PNG\r\n\x1a\nartwork",
        )
        self.dialog.use_cover_artwork_checkbox.setChecked(False)
        self.assertIsNone(self.dialog.cover_artwork_to_apply)

    def test_header_click_sorts_and_toggles_order_without_losing_candidate(self) -> None:
        candidates = [
            MetadataCandidate(
                recording_id="zulu",
                score=15,
                metadata=AudioMetadata(title="Zulu"),
            ),
            MetadataCandidate(
                recording_id="alpha",
                score=100,
                metadata=AudioMetadata(title="Alpha"),
            ),
            MetadataCandidate(
                recording_id="bravo",
                score=60,
                metadata=AudioMetadata(title="Bravo"),
            ),
        ]
        self.dialog._show_candidates(candidates)
        self.dialog.show()
        self.app.processEvents()
        header = self.dialog.results.horizontalHeader()

        self._click_header(header, 0)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._cell_text(0, 0), "15%")
        self._click_header(header, 0)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)
        self.assertEqual(self._cell_text(0, 0), "100%")

        self._click_header(header, 1)
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._cell_text(0, 1), "Alpha")
        self.dialog.results.selectRow(0)
        self.assertEqual(self.dialog._selected_candidate, candidates[1])

        self._click_header(header, 1)
        self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)
        self.assertEqual(self._cell_text(0, 1), "Zulu")
        self.dialog.results.selectRow(0)
        self.assertEqual(self.dialog._selected_candidate, candidates[0])

        self.assertEqual(self.dialog.previous_file_button.minimumWidth(), 76)
        self.assertEqual(self.dialog.previous_file_button.maximumWidth(), 76)
        self.assertEqual(self.dialog.next_file_button.minimumWidth(), 76)
        self.assertEqual(self.dialog.next_file_button.maximumWidth(), 76)
        self.assertTrue(
            self.dialog.target_label.alignment() & Qt.AlignmentFlag.AlignCenter
        )

    def _click_header(self, header, section: int) -> None:
        x = header.sectionViewportPosition(section) + header.sectionSize(section) // 2
        y = header.height() // 2
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, y))
        self.app.processEvents()

    def _cell_text(self, row: int, column: int) -> str:
        item = self.dialog.results.item(row, column)
        if item is None:
            self.fail(f"Missing table item at row {row}, column {column}")
        return item.text()


if __name__ == "__main__":
    unittest.main()
