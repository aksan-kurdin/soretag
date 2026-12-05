import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mutagen import File as MutagenFile
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from audio_manager.catalog import Catalog
from audio_manager.ffmpeg_player import (
    EQUALIZER_PRESETS,
    PlaybackState,
    build_ffmpeg_segment_arguments,
)
from audio_manager.mp3_cutter_dialog import (
    MP3CutterDialog,
    MP3TrackEditor,
    WaveformWidget,
    cut_timeline_segments,
    export_mp3_segment,
    export_mp3_segments,
    get_ffmpeg_executable,
    keep_timeline_segments,
    timestamped_copy_path,
)


class MP3CutterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_timestamped_copy_path_avoids_existing_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "song.mp3"
            source.touch()
            first_copy = folder / "song_20261128111001.mp3"
            first_copy.touch()

            path = timestamped_copy_path(source, folder, "20261128111001")

            self.assertEqual(path, folder / "song_20261128111001_2.mp3")

    def test_export_copies_selected_segment_and_can_replace_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "source.mp3"
            subprocess.run(
                [
                    get_ffmpeg_executable(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=4",
                    "-codec:a",
                    "libmp3lame",
                    "-q:a",
                    "4",
                    str(source),
                ],
                check=True,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            original = MutagenFile(str(source))
            assert original is not None and original.info is not None
            original_duration = original.info.length

            playback = subprocess.run(
                [
                    get_ffmpeg_executable(),
                    *build_ffmpeg_segment_arguments(
                        str(source),
                        ((0, 2000),),
                        500,
                        EQUALIZER_PRESETS["FLAT"],
                    ),
                ],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            self.assertEqual(
                playback.returncode,
                0,
                playback.stderr.decode(errors="replace"),
            )
            self.assertGreater(len(playback.stdout), 0)

            copy = export_mp3_segment(source, 1000, 3000, folder / "copy.mp3", False)
            copied_audio = MutagenFile(str(copy))
            assert copied_audio is not None and copied_audio.info is not None
            self.assertGreaterEqual(copied_audio.info.length, 1.8)
            self.assertLessEqual(copied_audio.info.length, 2.2)
            source_after_copy = MutagenFile(str(source))
            assert source_after_copy is not None and source_after_copy.info is not None
            self.assertAlmostEqual(
                source_after_copy.info.length,
                original_duration,
                delta=0.1,
            )

            joined = export_mp3_segments(
                source,
                ((0, 1000), (3000, 4000)),
                folder / "joined.mp3",
                False,
            )
            joined_audio = MutagenFile(str(joined))
            assert joined_audio is not None and joined_audio.info is not None
            self.assertGreaterEqual(joined_audio.info.length, 1.8)
            self.assertLessEqual(joined_audio.info.length, 2.2)

            replaced = export_mp3_segment(source, 1000, 2500, source, True)
            replaced_audio = MutagenFile(str(replaced))
            assert replaced_audio is not None and replaced_audio.info is not None
            self.assertGreaterEqual(replaced_audio.info.length, 1.3)
            self.assertLessEqual(replaced_audio.info.length, 1.7)

    def test_cut_maps_selection_across_existing_segments(self) -> None:
        result = cut_timeline_segments(
            ((0, 1000), (2000, 5000)),
            500,
            1500,
        )

        self.assertEqual(result, ((0, 500), (2500, 5000)))

    def test_keep_maps_selection_across_existing_segments(self) -> None:
        result = keep_timeline_segments(
            ((0, 1000), (2000, 5000)),
            500,
            1500,
        )

        self.assertEqual(result, ((500, 1000), (2000, 2500)))

    def test_keep_rejects_invalid_timeline_ranges(self) -> None:
        for start_ms, end_ms in ((-1, 100), (100, 100), (0, 5001)):
            with self.subTest(start_ms=start_ms, end_ms=end_ms):
                with self.assertRaises(ValueError):
                    keep_timeline_segments(((0, 5000),), start_ms, end_ms)

    def test_keep_selection_is_undoable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.duration_ms = 10_000
            editor._source_duration_ms = 10_000
            editor._segments = ((0, 10_000),)
            editor._saved_segments = editor._segments
            editor._original_waveform = QImage(
                1600,
                180,
                QImage.Format.Format_RGB32,
            )
            editor.waveform.set_waveform(editor._original_waveform, 10_000)
            editor.waveform.set_selection(2000, 6000)
            editor.start_input.setRange(0, 9.999)
            editor.end_input.setRange(0, 10)
            editor.start_input.setValue(2)
            editor.end_input.setValue(6)

            editor._keep_selection()

            self.assertEqual(editor._segments, ((2000, 6000),))
            self.assertFalse(editor.waveform.has_selection)
            self.assertTrue(editor._has_unsaved_edits)
            self.assertEqual(len(editor._undo_stack), 1)

            editor._undo_cut()

            self.assertEqual(editor._segments, ((0, 10_000),))
            self.assertEqual((editor.start_input.value(), editor.end_input.value()), (2, 6))
            self.assertFalse(editor._has_unsaved_edits)
            editor.deleteLater()

    def test_editor_actions_are_icon_only_and_in_requested_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            buttons = (
                editor.mute_button,
                editor.play_button,
                editor.stop_button,
                editor.keep_button,
                editor.cut_button,
                editor.clear_selection_button,
                editor.delete_button,
            )
            header = editor.layout().itemAt(0).layout()
            self.assertIsNotNone(header)
            self.assertEqual(
                [header.itemAt(index + 1).widget() for index in range(len(buttons))],
                list(buttons),
            )
            for button in buttons:
                self.assertIsInstance(button, QToolButton)
                self.assertEqual(button.width(), 28)
                self.assertEqual(button.height(), 28)
                self.assertTrue(button.toolTip())
            self.assertEqual(editor.play_button.text(), "")
            self.assertFalse(editor.play_button.icon().isNull())
            self.assertEqual(editor.mute_button.text(), "")
            self.assertFalse(editor.mute_button.icon().isNull())
            self.assertEqual(editor.keep_button.text(), "⌗")
            self.assertEqual(editor.cut_button.text(), "✂")
            editor.deleteLater()

    def test_editor_supports_multiple_undo_steps_to_saved_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.duration_ms = 10_000
            editor._source_duration_ms = 10_000
            editor._segments = ((0, 10_000),)
            editor._saved_segments = editor._segments
            editor._original_waveform = QImage(
                1600,
                180,
                QImage.Format.Format_RGB32,
            )
            editor.waveform.set_waveform(editor._original_waveform, 10_000)
            editor.start_input.setRange(0, 9.999)
            editor.end_input.setRange(0.001, 10)

            editor.start_input.setValue(1)
            editor.end_input.setValue(2)
            editor._cut_selection()
            editor.start_input.setValue(0.5)
            editor.end_input.setValue(1.5)
            editor._cut_selection()

            self.assertEqual(editor._segments, ((0, 500), (2500, 10_000)))
            self.assertEqual(len(editor._undo_stack), 2)
            self.assertTrue(editor._has_unsaved_edits)

            with (
                patch.object(editor.catalog, "index_audio_file", return_value=None),
                patch(
                    "audio_manager.mp3_cutter_dialog.QMessageBox.information"
                ) as show_information,
            ):
                editor._export_completed("saved_copy.mp3", 8000)
            show_information.assert_called_once()
            self.assertFalse(editor._undo_stack)
            self.assertFalse(editor._has_unsaved_edits)

            editor.start_input.setValue(0.5)
            editor.end_input.setValue(1.0)
            editor._cut_selection()
            editor._undo_cut()
            self.assertEqual(editor._segments, ((0, 500), (2500, 10_000)))
            self.assertFalse(editor._undo_stack)
            self.assertFalse(editor._has_unsaved_edits)
            editor.deleteLater()

    def test_play_uses_selection_or_current_playhead(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.duration_ms = 10_000
            editor._segments = ((0, 10_000),)
            editor.waveform.set_waveform(
                QImage(1600, 180, QImage.Format.Format_RGB32),
                10_000,
            )
            editor.waveform.set_playhead(4000)

            with patch.object(editor.player, "play_segments") as play_segments:
                editor._play()

            play_segments.assert_called_once_with(
                str(editor.source),
                ((0, 10_000),),
                4000,
            )
            self.assertIsNone(editor._play_end_ms)

            editor.waveform.set_selection(1000, 2500, emit=True)
            self.assertEqual(editor.waveform.playhead_ms, 1000)

            with patch.object(editor.player, "play_segments") as play_segments:
                editor._play()

            self.assertEqual(editor.waveform.playhead_ms, 1000)
            play_segments.assert_called_once_with(
                str(editor.source),
                ((0, 10_000),),
                1000,
            )
            self.assertEqual(editor._play_end_ms, 2500)
            editor.deleteLater()

    def test_play_button_toggles_pause_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.player._state = PlaybackState.PlayingState
            editor._playback_state_changed(PlaybackState.PlayingState)
            self.assertEqual(editor.play_button.toolTip(), "Pause playback")

            with patch.object(editor.player, "pause") as pause:
                editor._play()
            pause.assert_called_once_with()

            editor.player._state = PlaybackState.PausedState
            editor._playback_state_changed(PlaybackState.PausedState)
            self.assertEqual(editor.play_button.toolTip(), "Play selected audio")
            with patch.object(editor.player, "resume") as resume:
                editor._play()
            resume.assert_called_once_with()
            editor.deleteLater()

    def test_stop_keeps_selection_and_returns_cursor_to_selection_start(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.duration_ms = 10_000
            editor.start_input.setRange(0, 9.999)
            editor.end_input.setRange(0, 10)
            editor.waveform.set_waveform(
                QImage(1600, 180, QImage.Format.Format_RGB32),
                10_000,
            )
            editor.waveform.set_selection(1000, 2500)
            editor.start_input.setValue(1)
            editor.end_input.setValue(2.5)
            editor.player._state = PlaybackState.PausedState
            editor._playback_state_changed(PlaybackState.PausedState)

            editor.stop_button.click()

            self.assertTrue(editor.waveform.has_selection)
            self.assertEqual(editor.waveform.playhead_ms, 1000)
            self.assertEqual(editor.start_input.value(), 1)
            self.assertEqual(editor.end_input.value(), 2.5)
            self.assertEqual(editor.play_button.toolTip(), "Play selected audio")
            editor.deleteLater()

    def test_segment_playback_is_paced_after_trimming(self) -> None:
        arguments = build_ffmpeg_segment_arguments(
            "source.mp3",
            ((0, 10_000),),
            4_000,
            EQUALIZER_PRESETS["FLAT"],
        )

        self.assertNotIn("-re", arguments)
        self.assertNotIn("-af", arguments)
        filter_graph = arguments[arguments.index("-filter_complex") + 1]
        self.assertIn("[output]arealtime[realtime]", filter_graph)
        self.assertEqual(arguments[arguments.index("-map") + 1], "[realtime]")

    def test_clear_selection_returns_cursor_to_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.source = Path(temporary) / "source.mp3"
            editor.duration_ms = 10_000
            editor.start_input.setRange(0, 9.999)
            editor.end_input.setRange(0, 10)
            editor.waveform.set_waveform(
                QImage(1600, 180, QImage.Format.Format_RGB32),
                10_000,
            )
            editor.waveform.set_selection(1000, 2500)
            editor._waveform_selection_changed(1000, 2500)

            editor._clear_selection()

            self.assertFalse(editor.waveform.has_selection)
            self.assertEqual(editor.waveform.playhead_ms, 0)
            self.assertEqual(editor.start_input.value(), 0)
            self.assertEqual(editor.end_input.value(), 0)
            self.assertEqual(
                editor.selection_length_label.text(),
                "Selection length: 00:00.000",
            )
            editor.deleteLater()

    def test_export_rejects_empty_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source.mp3"
            source.touch()
            with self.assertRaisesRegex(ValueError, "selection end must be later"):
                export_mp3_segment(source, 1000, 1000, Path(temporary) / "copy.mp3", False)

    def test_editors_have_independent_playback_mute_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            dialog = MP3CutterDialog(Catalog(Path(temporary) / "catalog.sqlite3"))
            first = dialog.editor_one
            second = dialog.editor_two
            self.assertIsNot(first.player, second.player)

            with (
                patch.object(first.player, "setVolume") as first_volume,
                patch.object(second.player, "setVolume") as second_volume,
            ):
                first._set_muted(True)

            first_volume.assert_called_once_with(0.0)
            second_volume.assert_not_called()
            dialog.deleteLater()
            self.app.processEvents()

    def test_waveform_zoom_and_fit_all_adjust_visible_time_range(self) -> None:
        waveform = WaveformWidget()
        waveform.set_waveform(
            QImage(1600, 180, QImage.Format.Format_RGB32),
            10_000,
        )

        waveform.zoom_in()
        self.assertEqual(waveform.zoom_factor, 2.0)
        self.assertEqual(waveform.view_range, (2500, 7500))

        waveform.set_view_position(1.0)
        self.assertEqual(waveform.view_range, (5000, 10_000))

        for _ in range(5):
            waveform.zoom_in()
        self.assertEqual(waveform.zoom_factor, waveform.MAX_ZOOM)
        waveform.fit_all()
        self.assertEqual(waveform.zoom_factor, 1.0)
        self.assertEqual(waveform.view_range, (0, 10_000))

    def test_waveform_mouse_selection_uses_zoomed_time_range(self) -> None:
        waveform = WaveformWidget()
        waveform.resize(1000, 130)
        waveform.set_waveform(
            QImage(1600, 180, QImage.Format.Format_RGB32),
            10_000,
        )
        waveform.zoom_in()
        waveform.set_view_position(1.0)
        waveform.show()
        self.app.processEvents()

        QTest.mousePress(
            waveform,
            Qt.MouseButton.LeftButton,
            pos=QPoint(500, 65),
        )
        QTest.mouseMove(waveform, QPoint(600, 65))
        QTest.mouseRelease(
            waveform,
            Qt.MouseButton.LeftButton,
            pos=QPoint(600, 65),
        )

        self.assertTrue(waveform.has_selection)
        self.assertEqual((waveform._start_ms, waveform._end_ms), (7500, 8000))
        waveform.close()

    def test_waveform_click_sets_cursor_without_a_selection(self) -> None:
        waveform = WaveformWidget()
        waveform.resize(1000, 130)
        waveform.set_waveform(
            QImage(1600, 180, QImage.Format.Format_RGB32),
            10_000,
        )
        waveform.show()
        self.app.processEvents()

        QTest.mouseClick(
            waveform,
            Qt.MouseButton.LeftButton,
            pos=QPoint(500, 65),
        )

        self.assertFalse(waveform.has_selection)
        self.assertEqual(waveform.playhead_ms, 5000)
        waveform.close()

    def test_waveform_expands_while_bottom_controls_keep_their_height(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            editor = MP3TrackEditor(Catalog(Path(temporary) / "catalog.sqlite3"))
            editor.resize(1000, 600)
            editor.show()
            self.app.processEvents()

            large_waveform_height = editor.waveform.height()
            bottom_height = editor.bottom_panel.height()
            large_scroll_width = editor.waveform_scroll.width()
            button_size = editor.play_button.size()

            editor.resize(1200, 420)
            self.app.processEvents()

            self.assertLess(editor.waveform.height(), large_waveform_height)
            self.assertEqual(editor.bottom_panel.height(), bottom_height)
            self.assertGreater(editor.waveform_scroll.width(), large_scroll_width)
            self.assertEqual(editor.play_button.size(), button_size)
            self.assertTrue(editor.waveform_scroll.isVisible())
            editor.close()


if __name__ == "__main__":
    unittest.main()
