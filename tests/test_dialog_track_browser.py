import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QModelIndex, QPoint, QSize, Qt, QSettings
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QMenu,
    QMessageBox,
    QStyleOptionViewItem,
)

from audio_manager.about_dialog import AboutDialog
from audio_manager.catalog import Catalog, normalize_path
from audio_manager.ffmpeg_player import EQUALIZER_PRESETS
from audio_manager.equalizer_dialog import (
    EqualizerDialog,
    load_custom_equalizer_presets,
)
from audio_manager.filename_tags_dialog import FilenameTagsDialog
from audio_manager.main_window import MainWindow, TrackTableModel
from audio_manager.metadata_lookup_dialog import MetadataLookupDialog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.musicbrainz import MetadataCandidate
from audio_manager.organizer_dialog import OrganizerDialog
from audio_manager.preferences_dialog import PreferencesDialog
from audio_manager.proper_case_dialog import ProperCasePreviewDialog


class TrackBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setOrganizationName("AudioLibraryManagerTests")
        cls.app.setApplicationName("TrackBrowserTests")

    def setUp(self) -> None:
        self.settings = QSettings()
        self.settings.clear()
        self.settings.sync()
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.settings.clear()
        self.settings.sync()
        self.temp_dir.cleanup()

    def test_multi_sort_preserves_other_keys_and_toggles_clicked_key(self) -> None:
        model = TrackTableModel()
        tracks = [
            self._track("zulu.mp3", "Zulu", "Artist B"),
            self._track("alpha-z.mp3", "Zulu", "Artist A"),
            self._track("alpha-a.mp3", "Alpha", "Artist A"),
        ]
        model.set_tracks(tracks)

        model.sort_by_column(1, False)
        self.assertEqual(
            [track.metadata.artist for track in model.tracks],
            ["Artist A", "Artist A", "Artist B"],
        )
        model.sort_by_column(0, True)
        self.assertEqual(model.sort_keys, [(1, True), (0, True)])
        self.assertEqual([track.metadata.title for track in model.tracks], ["Alpha", "Zulu", "Zulu"])
        model.sort_by_column(0, True)
        self.assertEqual(model.sort_keys, [(1, True), (0, False)])
        self.assertEqual([track.metadata.title for track in model.tracks], ["Zulu", "Alpha", "Zulu"])
        self.assertEqual(model.headerData(1, Qt.Orientation.Horizontal), "Artist ↑1")
        self.assertEqual(model.headerData(0, Qt.Orientation.Horizontal), "Title ↓2")

    def test_main_actions_use_compact_icon_toolbar_with_tooltips(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertEqual(window.windowTitle(), "SORETAG [Sora Elong Tagging]")
            self.assertEqual(
                window.actions_toolbar.toolButtonStyle(),
                Qt.ToolButtonStyle.ToolButtonIconOnly,
            )
            for button, label in (
                (window.organize_button, "Organize Files…"),
                (window.filename_tags_button, "Filename → Tags…"),
                (window.convert_to_mp3_button, "Convert to MP3…"),
                (window.mp3_cutter_button, "MP3 Cutter…"),
                (window.find_duplicates_button, "Find Duplicate Files…"),
                (window.check_case_button, "Check Case"),
                (window.swap_artist_title_button, "Swap Artist ↔ Title"),
                (window.clear_tags_button, "Clear Tags"),
                (window.delete_button, "Delete"),
            ):
                self.assertEqual(button.text(), "")
                self.assertEqual(button.toolTip(), label)
                self.assertEqual(button.accessibleName(), label)
                self.assertEqual(button.size(), QSize(30, 30))
                self.assertFalse(button.icon().isNull())
            self.assertIn(
                window.find_duplicates_button,
                [
                    window.actions_toolbar.widgetForAction(action)
                    for action in window.actions_toolbar.actions()
                ],
            )
            for button, label in (
                (window.add_watch_folder_button, "Add Watch Folder…"),
                (window.remove_watch_folder_button, "Remove Watch Folder"),
                (window.sync_watch_folder_button, "Sync Selected Watch Folder"),
            ):
                self.assertEqual(button.text(), "")
                self.assertEqual(button.toolTip(), label)
                self.assertEqual(button.accessibleName(), label)
                self.assertEqual(button.size(), QSize(30, 30))
                self.assertFalse(button.icon().isNull())
            for button, label in (
                (window.set_library_root_button, "Set Library Root…"),
                (window.show_library_root_button, "Show Root"),
                (window.sync_button, "Check / Sync"),
                (window.reset_database_button, "Reset Database…"),
            ):
                self.assertEqual(button.text(), "")
                self.assertEqual(button.toolTip(), label)
                self.assertEqual(button.accessibleName(), label)
                self.assertEqual(button.size(), QSize(30, 30))
                self.assertFalse(button.icon().isNull())
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_stable_watched_file_is_added_to_the_song_list_automatically(self) -> None:
        base = Path(self.temp_dir.name)
        watched = base / "watched"
        watched.mkdir()
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_watch_folder(str(watched))
        window = MainWindow(catalog)
        try:
            watched_path = normalize_path(str(watched))
            window.watch_folder_list.setCurrentRow(0)
            audio_file = watched / "new-song.mp3"
            audio_file.write_bytes(b"new audio")
            audio_path = normalize_path(str(audio_file))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="New Song", artist="Artist"), 0),
            ):
                window.folder_monitor._directory_changed(watched_path)
                window.folder_monitor._check_candidates()
                window.folder_monitor._check_candidates()
                worker = window._watch_index_worker
                if worker is None:
                    self.fail("The watched-file indexing worker did not start.")
                self.assertTrue(worker.wait(5000))
                QTest.qWait(50)

            self.assertIsNone(window._watch_index_worker)
            self.assertIsNotNone(catalog.get_track(audio_path))
            self.assertEqual(
                [track.path for track in window.model.tracks],
                [audio_path],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_existing_watched_files_are_indexed_on_startup(self) -> None:
        base = Path(self.temp_dir.name)
        watched = base / "watched"
        watched.mkdir()
        audio_file = watched / "already-there.mp3"
        audio_file.write_bytes(b"existing audio")
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_watch_folder(str(watched))
        window = MainWindow(catalog)
        try:
            window.watch_folder_list.setCurrentRow(0)
            audio_path = normalize_path(str(audio_file))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Existing Song"), 0),
            ):
                window.folder_monitor._check_candidates()
                window.folder_monitor._check_candidates()
                worker = window._watch_index_worker
                if worker is None:
                    self.fail("The startup indexing worker did not start.")
                self.assertTrue(worker.wait(5000))
                QTest.qWait(50)

            self.assertIsNotNone(catalog.get_track(audio_path))
            self.assertEqual(
                [track.path for track in window.model.tracks],
                [audio_path],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_failed_watched_file_indexing_is_reported(self) -> None:
        base = Path(self.temp_dir.name)
        watched = base / "watched"
        watched.mkdir()
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_watch_folder(str(watched))
        window = MainWindow(catalog)
        try:
            window.watch_folder_list.setCurrentRow(0)
            audio_file = watched / "unreadable.mp3"
            audio_file.write_bytes(b"bad audio")
            audio_path = normalize_path(str(audio_file))
            with (
                patch(
                    "audio_manager.catalog.read_audio_tags",
                    side_effect=ValueError("invalid tags"),
                ),
                patch("audio_manager.main_window.QMessageBox.warning") as warning,
            ):
                window.folder_monitor._directory_changed(str(watched))
                window.folder_monitor._check_candidates()
                window.folder_monitor._check_candidates()
                worker = window._watch_index_worker
                if worker is None:
                    self.fail("The watched-file indexing worker did not start.")
                self.assertTrue(worker.wait(5000))
                QTest.qWait(50)

            self.assertIsNone(catalog.get_track(audio_path))
            warning.assert_called_once()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_about_dialog_show_on_startup_option_defaults_enabled(self) -> None:
        dialog = AboutDialog()
        try:
            self.assertEqual(dialog.windowTitle(), "About SORETAG")
            self.assertTrue(dialog.show_on_startup_checkbox.isChecked())
            dialog.show_on_startup_checkbox.setChecked(False)
            self.assertFalse(dialog.show_on_startup_checkbox.isChecked())
        finally:
            dialog.close()

    def test_first_start_shows_about_and_saves_startup_preference(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            dialog = AboutDialog(window, show_on_startup=True)
            dialog.show_on_startup_checkbox.setChecked(False)
            with (
                patch.object(dialog, "exec", return_value=0),
                patch(
                    "audio_manager.main_window.AboutDialog",
                    return_value=dialog,
                ) as about,
            ):
                window._show_startup_about()

            about.assert_called_once_with(window, show_on_startup=True)
            self.assertFalse(self.settings.value("about/show_on_startup", True, bool))

            with patch("audio_manager.main_window.AboutDialog") as about:
                window._show_startup_about()
            about.assert_not_called()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_help_menu_opens_about_dialog(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            with patch.object(window, "_show_about") as show_about:
                window.about_action.trigger()
            show_about.assert_called_once_with()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_pulldown_menus_group_existing_application_actions(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            menus: dict[str, set[str]] = {}
            for menu_action in window.menuBar().actions():
                menu = menu_action.menu()
                if not isinstance(menu, QMenu):
                    continue
                menus[menu.title().replace("&", "")] = {
                    item.text()
                    for item in menu.actions()
                    if not item.isSeparator()
                }

            self.assertEqual(
                list(menus),
                [
                    "Library",
                    "Song List",
                    "Tag Editor",
                    "Playback",
                    "Help",
                ],
            )
            self.assertIn("Exit", menus["Library"])
            self.assertIn("Set Library Root…", menus["Library"])
            self.assertIn("Add Watch Folder…", menus["Library"])
            self.assertIn("Remove Watch Folder", menus["Library"])
            self.assertIn("Sync Selected Watch Folder", menus["Library"])
            self.assertIn("Scan / Sync Active Root", menus["Library"])
            self.assertIn("Reset Database…", menus["Library"])
            self.assertIn("Select All Tracks", menus["Song List"])
            self.assertIn("Edit Selected Cell (F2)", menus["Song List"])
            self.assertIn("Clear Search", menus["Song List"])
            self.assertIn("Organize Files…", menus["Song List"])
            self.assertIn("Filename → Tags…", menus["Song List"])
            self.assertIn("Convert Selected to MP3…", menus["Song List"])
            self.assertIn("Check Case…", menus["Song List"])
            self.assertIn("Swap Artist ↔ Title", menus["Song List"])
            self.assertIn("Clear Tags…", menus["Song List"])
            self.assertIn("MP3 Cutter…", menus["Song List"])
            self.assertIn("Find Duplicate Files…", menus["Song List"])
            self.assertIn("Delete Selected Tracks…", menus["Song List"])
            self.assertIn("Preferences…", menus["Song List"])
            self.assertIn("Save Tags", menus["Tag Editor"])
            self.assertIn("Search Online Metadata…", menus["Tag Editor"])
            self.assertIn("Search Lyrics Online", menus["Tag Editor"])
            self.assertIn("Set Artwork…", menus["Tag Editor"])
            self.assertIn("Remove Artwork", menus["Tag Editor"])
            self.assertIn("Play / Pause", menus["Playback"])
            self.assertIn("Equalizer…", menus["Playback"])
            self.assertNotIn("Tools", menus)
            self.assertIn("About SORETAG…", menus["Help"])
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_selected_file_actions_only_receive_selected_tracks_and_preview(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        tracks = [
            self._track("first.mp3", "First", "Artist"),
            self._track("second.mp3", "Second", "Artist"),
            self._track("third.mp3", "Third", "Artist"),
        ]
        paths = [track.path for track in tracks]
        library_root = Path(self.temp_dir.name) / "library"
        library_root.mkdir()
        try:
            window._library_root = str(library_root)
            window.model.set_tracks(tracks)
            window._restore_track_selection(paths[:2], paths[1])
            self.assertFalse(window._selected_path)
            self.assertTrue(window.organize_button.isEnabled())
            self.assertTrue(window.filename_tags_button.isEnabled())
            self.assertFalse(window.convert_to_mp3_button.isEnabled())

            organizer_dialog = Mock()
            with patch(
                "audio_manager.main_window.OrganizerDialog",
                return_value=organizer_dialog,
            ) as organizer:
                window._open_organizer()

            organizer.assert_called_once_with(
                window.catalog,
                tracks[:2],
                str(library_root),
                window,
                protected_terms=[
                    "DJ",
                    "EDM",
                    "iTunes",
                    "MP3",
                    "M4A",
                    "WMA",
                    "UK",
                    "USA",
                ],
            )
            organizer_dialog._build_preview.assert_called_once_with()
            organizer_dialog.exec.assert_called_once_with()

            window.model.set_tracks(tracks)
            window._restore_track_selection(paths[1:], paths[1])
            filename_dialog = Mock()
            with patch(
                "audio_manager.main_window.FilenameTagsDialog",
                return_value=filename_dialog,
            ) as filename_tags:
                window._open_filename_tags()

            filename_tags.assert_called_once()
            self.assertEqual(
                filename_tags.call_args.args,
                (window.catalog, tracks[1:], window),
            )
            self.assertEqual(
                filename_tags.call_args.kwargs["protected_terms"],
                ["DJ", "EDM", "iTunes", "MP3", "M4A", "WMA", "UK", "USA"],
            )
            filename_dialog._build_preview.assert_not_called()
            filename_dialog.exec.assert_called_once_with()

            m4a_track = self._track("fourth.m4a", "Fourth", "Artist")
            window.model.set_tracks([m4a_track])
            window._restore_track_selection([m4a_track.path], m4a_track.path)
            self.assertTrue(window.convert_to_mp3_button.isEnabled())
            self.assertTrue(window.convert_to_mp3_action.isEnabled())
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_organizer_dialog_confines_folders_and_inserts_placeholders(self) -> None:
        library_root = Path(self.temp_dir.name) / "library"
        library_root.mkdir()
        child = library_root / "child"
        child.mkdir()
        outside = Path(self.temp_dir.name) / "outside"
        outside.mkdir()
        dialog = OrganizerDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [],
            str(library_root),
        )
        try:
            self.assertTrue(dialog.library_root_input.isReadOnly())
            self.assertTrue(dialog.destination_input.isReadOnly())
            self.assertEqual(
                Path(dialog.destination_input.text()),
                library_root.resolve(),
            )

            dialog.template_input.setText("<title>")
            dialog.template_input.setCursorPosition(0)
            dialog.placeholder_buttons["artist"].click()
            self.assertEqual(
                dialog.template_input.text(),
                "<artist><title>",
            )
            self.assertEqual(
                dialog.placeholder_buttons["track"].toolTip(),
                "Insert <track> at the cursor",
            )

            with patch(
                "audio_manager.organizer_dialog.QFileDialog.getExistingDirectory",
                return_value=str(child),
            ):
                dialog._browse()
            self.assertEqual(
                Path(dialog.destination_input.text()),
                child.resolve(),
            )

            with (
                patch(
                    "audio_manager.organizer_dialog.QFileDialog.getExistingDirectory",
                    return_value=str(outside),
                ),
                patch(
                    "audio_manager.organizer_dialog.QMessageBox.warning"
                ) as warning,
            ):
                dialog._browse()
            warning.assert_called_once()
            self.assertEqual(
                Path(dialog.destination_input.text()),
                child.resolve(),
            )

            with patch(
                "audio_manager.organizer_dialog.QInputDialog.getText",
                return_value=("created", True),
            ):
                dialog._create_destination_folder()
            self.assertTrue((child / "created").is_dir())
            self.assertEqual(
                Path(dialog.destination_input.text()),
                (child / "created").resolve(),
            )
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_organizer_preview_updates_when_template_changes(self) -> None:
        library_root = Path(self.temp_dir.name) / "library"
        library_root.mkdir()
        source = library_root / "song.mp3"
        source.write_bytes(b"audio")
        stat = source.stat()
        track = AudioTrack(
            path=str(source),
            metadata=AudioMetadata(title="Song", artist="Artist", year="2024"),
            rating=0,
            file_size=stat.st_size,
            modified_ns=stat.st_mtime_ns,
        )
        dialog = OrganizerDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [track],
            str(library_root),
        )
        try:
            self.assertFalse(hasattr(dialog, "preview_button"))
            self.assertEqual(len(dialog.plan), 1)
            self.assertTrue(dialog.organize_button.isEnabled())
            initial_destination = dialog.plan[0].destination

            dialog.template_input.setText("<artist>\\<title>.<ext>")

            self.assertEqual(dialog.plan[0].status, "Ready")
            self.assertNotEqual(dialog.plan[0].destination, initial_destination)
            self.assertEqual(
                Path(dialog.plan[0].destination).relative_to(library_root).as_posix(),
                "Artist/Song.mp3",
            )
            self.assertTrue(dialog.organize_button.isEnabled())

            dialog.template_input.setText("")

            self.assertEqual(dialog.plan, [])
            self.assertEqual(dialog.table.rowCount(), 0)
            self.assertFalse(dialog.organize_button.isEnabled())
            self.assertIn("Preview unavailable", dialog.info_label.text())
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_organizer_restores_last_destination_and_template(self) -> None:
        library_root = Path(self.temp_dir.name) / "library"
        library_root.mkdir()
        child = library_root / "selected"
        child.mkdir()
        catalog_path = Path(self.temp_dir.name) / "catalog.sqlite3"
        dialog = OrganizerDialog(Catalog(catalog_path), [], str(library_root))
        try:
            with patch(
                "audio_manager.organizer_dialog.QFileDialog.getExistingDirectory",
                return_value=str(child),
            ):
                dialog._browse()
            dialog.template_input.setText("<artist>\\<album>.<ext>")
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

        reopened = OrganizerDialog(Catalog(catalog_path), [], str(library_root))
        try:
            self.assertEqual(
                Path(reopened.destination_input.text()),
                child.resolve(),
            )
            self.assertEqual(
                reopened.template_input.text(),
                "<artist>\\<album>.<ext>",
            )
        finally:
            reopened.close()
            reopened.deleteLater()
            self.app.processEvents()

    def test_multi_selection_tag_editor_applies_checked_fields_with_ctrl_s(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        tracks = [
            self._track("first.mp3", "First", "Artist"),
            self._track("second.mp3", "Second", "Artist"),
        ]
        paths = [track.path for track in tracks]
        try:
            window.model.set_tracks(tracks)
            window._restore_track_selection(paths, paths[0])

            self.assertTrue(window._batch_mode)
            self.assertIsNone(window._selected_path)
            self.assertFalse(window.title_input.isEnabled())
            self.assertFalse(window.tag_field_checkboxes["title"].isHidden())
            self.assertEqual(window.save_button.text(), "")
            self.assertEqual(
                window.save_button.toolTip(),
                "Apply tags to 2 selected tracks",
            )
            self.assertEqual(
                window.save_tags_action.shortcut(),
                QKeySequence(QKeySequence.StandardKey.Save),
            )

            window.tag_field_checkboxes["title"].setChecked(True)
            window.title_input.setText("Shared Title")
            with (
                patch(
                    "audio_manager.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as confirmation,
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.BatchTagWorker.start") as start,
            ):
                window.save_tags_action.trigger()

            confirmation.assert_called_once()
            start.assert_called_once()
            worker = window._batch_tag_worker
            if worker is None:
                self.fail("Batch tag worker was not created.")
            self.assertEqual(
                [item.path for item in worker.plan],
                paths,
            )
            self.assertEqual(worker.plan[0].fields, {"title": "Shared Title"})
            self.assertIsNone(worker.plan[0].rating)
            window._batch_tags_finished()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_preferences_persist_visible_column_selection(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        window = MainWindow(catalog)
        try:
            dialog = PreferencesDialog(
                window.model.HEADERS,
                set(range(window.model.columnCount())),
                window,
            )
            self.assertEqual(dialog.tabs.count(), 4)
            self.assertEqual(dialog.tabs.tabText(0), "Visible Fields")
            self.assertEqual(dialog.tabs.tabText(1), "Fingerprint Lookup")
            self.assertEqual(dialog.tabs.tabText(2), "Filename → Tags")
            self.assertEqual(dialog.tabs.tabText(3), "Behavior")
            self.assertTrue(dialog.advance_after_save)
            self.assertTrue(dialog.show_confirmations)
            self.assertFalse(dialog.show_success_dialogs)
            dialog.advance_after_save_checkbox.setChecked(False)
            dialog.show_confirmations_checkbox.setChecked(False)
            dialog.show_success_dialogs_checkbox.setChecked(True)
            dialog.protected_terms_input.setPlainText("AC/DC\nDJ\niTunes\nDJ")
            dialog.column_checkboxes[3].setChecked(False)
            with (
                patch.object(dialog, "exec", return_value=1),
                patch(
                    "audio_manager.main_window.PreferencesDialog",
                    return_value=dialog,
                ),
            ):
                window._open_preferences()

            self.assertTrue(window.table.isColumnHidden(3))
            self.assertNotIn(
                3,
                {
                    int(column)
                    for column in self.settings.value("library/visible_columns")
                },
            )
            self.assertEqual(
                self.settings.value("filenameTags/protected_terms"),
                ["AC/DC", "DJ", "iTunes"],
            )
            self.assertFalse(
                self.settings.value("behavior/advance_after_save", True, bool)
            )
            self.assertFalse(
                self.settings.value("behavior/show_confirmations", True, bool)
            )
            self.assertTrue(
                self.settings.value("behavior/show_success_dialogs", False, bool)
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

        restored_window = MainWindow(catalog)
        try:
            self.assertTrue(restored_window.table.isColumnHidden(3))
        finally:
            restored_window.folder_monitor.timer.stop()
            restored_window.close()
            restored_window.deleteLater()
            self.app.processEvents()

    def test_saving_tags_proper_cases_names_and_advances_only_when_enabled(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        for name in ("one.mp3", "two.mp3", "three.mp3"):
            (library / name).write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(), 0),
        ):
            catalog.synchronize()
        self.settings.setValue("library/root", normalize_path(str(library)))

        window = MainWindow(catalog)
        try:
            window._refresh_tracks()
            paths = [track.path for track in window.model.tracks]
            self.assertEqual(len(paths), 3)
            window._restore_track_selection([paths[0]], paths[0])
            window.title_input.setText("mY dj fAvorite")
            window.artist_input.setText("tHE bEATLES")
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.write_audio_tags") as write_tags,
            ):
                window.save_tags_action.trigger()

                saved_metadata = write_tags.call_args.args[1]
                self.assertEqual(saved_metadata.title, "My DJ Favorite")
                self.assertEqual(saved_metadata.artist, "The Beatles")
                self.assertEqual(window._selected_path, paths[1])

                window.settings.setValue("behavior/advance_after_save", False)
                window.title_input.setText("another tITle")
                window.artist_input.setText("another aRTist")
                window.save_tags_action.trigger()

            self.assertEqual(window._selected_path, paths[1])
            self.assertEqual(
                write_tags.call_args.args[1].title,
                "Another Title",
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_filename_tags_dialog_shows_placeholder_legend(self) -> None:
        dialog = FilenameTagsDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [],
        )
        try:
            legend = dialog.placeholder_legend
            self.assertEqual(legend.textFormat(), Qt.TextFormat.PlainText)
            self.assertIn("<track>", legend.text())
            self.assertIn("<void>", legend.text())
            self.assertNotIn("<track_number>", legend.text())
            self.assertEqual(
                dialog.table.verticalHeader().defaultSectionSize(),
                24,
            )
            self.assertEqual(dialog.table.horizontalHeader().height(), 30)
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_filename_tag_placeholder_buttons_insert_at_cursor_and_replace_selection(
        self,
    ) -> None:
        dialog = FilenameTagsDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [],
        )
        try:
            dialog.pattern_input.setText(" - <title>")
            dialog.pattern_input.setCursorPosition(0)
            dialog.placeholder_buttons["track"].click()
            self.assertEqual(
                dialog.pattern_input.text(),
                "<track> - <title>",
            )
            self.assertEqual(
                dialog.placeholder_buttons["track"].focusPolicy(),
                Qt.FocusPolicy.NoFocus,
            )

            dialog.pattern_input.setText("keep replace")
            dialog.pattern_input.setSelection(5, 7)
            dialog.placeholder_buttons["artist"].click()
            self.assertEqual(
                dialog.pattern_input.text(),
                "keep <artist>",
            )
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_filename_tag_preview_updates_live_and_clears_invalid_patterns(self) -> None:
        path = Path(self.temp_dir.name) / "041. purnama indah.mp3"
        path.write_bytes(b"audio")
        stat = path.stat()
        track = AudioTrack(
            path=str(path),
            metadata=AudioMetadata(),
            rating=0,
            file_size=stat.st_size,
            modified_ns=stat.st_mtime_ns,
        )
        dialog = FilenameTagsDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [track],
        )
        try:
            with patch(
                "audio_manager.filename_tags_dialog.QMessageBox.warning"
            ) as warning:
                dialog.pattern_input.setText("<track>. <title>")
                self.assertEqual(dialog.table.rowCount(), 1)
                self.assertTrue(dialog.apply_button.isEnabled())
                track_cell = dialog.table.item(0, 7)
                title_cell = dialog.table.item(0, 3)
                if track_cell is None or title_cell is None:
                    self.fail("Live preview did not populate the parsed tag cells.")
                self.assertEqual(track_cell.text(), "041")
                self.assertEqual(title_cell.text(), "Purnama Indah")

                dialog.pattern_input.setText("<unregistered> - <title>")

            self.assertEqual(dialog.previews, [])
            self.assertEqual(dialog.table.rowCount(), 0)
            self.assertFalse(dialog.apply_button.isEnabled())
            warning.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_filename_tag_preview_preserves_terms_and_syncs_edits(self) -> None:
        path = Path(self.temp_dir.name) / "aC-dC - dJ kHaLeD.mp3"
        path.write_bytes(b"audio")
        stat = path.stat()
        track = AudioTrack(
            path=str(path),
            metadata=AudioMetadata(),
            rating=0,
            file_size=stat.st_size,
            modified_ns=stat.st_mtime_ns,
        )
        dialog = FilenameTagsDialog(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"),
            [track],
            protected_terms=["AC-DC", "DJ"],
        )
        try:
            dialog.pattern_input.setText("<artist> - <title>")
            artist_cell = dialog.table.item(0, 2)
            title_cell = dialog.table.item(0, 3)
            if artist_cell is None or title_cell is None:
                self.fail("Preview did not populate editable tag cells.")

            self.assertEqual(artist_cell.text(), "AC-DC")
            self.assertEqual(title_cell.text(), "DJ Khaled")
            self.assertTrue(
                artist_cell.flags() & Qt.ItemFlag.ItemIsEditable
            )
            title_cell.setText("DJ KHALED (corrected)")
            with (
                patch(
                    "audio_manager.filename_tags_dialog.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ),
                patch(
                    "audio_manager.filename_tags_dialog.FilenameTagsWorker.start"
                ) as start,
            ):
                dialog._confirm_and_apply()
            start.assert_called_once()
            preview = dialog.previews[0]
            if preview.metadata is None:
                self.fail("Edited preview did not retain metadata.")
            self.assertEqual(preview.metadata.title, "DJ KHALED (corrected)")
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_proper_case_preview_dialog_allows_suggestion_corrections(self) -> None:
        track = self._track("song.mp3", "mIXed title", "dJ")
        dialog = ProperCasePreviewDialog(
            [
                (
                    track,
                    {
                        "title": "Mixed Title",
                        "artist": "DJ",
                    },
                )
            ]
        )
        try:
            self.assertEqual(dialog.table.rowCount(), 2)
            artist_suggestion = dialog.table.item(0, 3)
            title_suggestion = dialog.table.item(1, 3)
            if artist_suggestion is None or title_suggestion is None:
                self.fail("Proper-case preview did not populate suggestions.")
            self.assertEqual(artist_suggestion.text(), "DJ")
            self.assertEqual(title_suggestion.text(), "Mixed Title")
            title_suggestion.setText("Mixed Title (Edited)")
            self.assertEqual(
                dialog.changes,
                {
                    track.path: {
                        "artist": "DJ",
                        "title": "Mixed Title (Edited)",
                    }
                },
            )
            apply_button = dialog.button_box.button(
                QDialogButtonBox.StandardButton.Apply
            )
            if apply_button is None:
                self.fail("Proper-case preview has no Apply button.")
            apply_button.click()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_check_case_button_previews_and_batches_selected_changes(self) -> None:
        tracks = [
            self._track("first.mp3", "fIRST title", "dJ"),
            self._track("second.mp3", "sECOND title", "aRTIST"),
        ]
        paths = [track.path for track in tracks]
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window.model.set_tracks(tracks)
            window._restore_track_selection(paths, paths[0])
            self.assertTrue(window.check_case_button.isEnabled())
            preview = Mock()
            preview.exec.return_value = 1
            preview.changes = {
                paths[0]: {"artist": "DJ", "title": "First Title"},
                paths[1]: {"artist": "Artist", "title": "Second Title"},
            }
            with (
                patch(
                    "audio_manager.main_window.ProperCasePreviewDialog",
                    return_value=preview,
                ) as preview_factory,
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.BatchTagWorker.start") as start,
            ):
                window.check_case_button.click()

            preview_factory.assert_called_once()
            preview.exec.assert_called_once_with()
            start.assert_called_once()
            worker = window._batch_tag_worker
            if worker is None:
                self.fail("Proper-case batch worker was not created.")
            self.assertEqual(
                [(item.path, item.fields) for item in worker.plan],
                [
                    (paths[0], {"artist": "DJ", "title": "First Title"}),
                    (paths[1], {"artist": "Artist", "title": "Second Title"}),
                ],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_swap_artist_title_button_confirms_and_batches_selection(self) -> None:
        tracks = [
            self._track("first.mp3", "First Title", "First Artist"),
            self._track("second.mp3", "Second Title", "Second Artist"),
        ]
        paths = [track.path for track in tracks]
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window.model.set_tracks(tracks)
            window._restore_track_selection(paths, paths[0])
            self.assertTrue(window.swap_artist_title_button.isEnabled())
            with (
                patch(
                    "audio_manager.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as confirmation,
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.BatchTagWorker.start") as start,
            ):
                window.swap_artist_title_button.click()

            confirmation.assert_called_once()
            start.assert_called_once()
            worker = window._batch_tag_worker
            if worker is None:
                self.fail("Artist/title swap worker was not created.")
            self.assertEqual(
                [(item.path, item.fields) for item in worker.plan],
                [
                    (paths[0], {"artist": "First Title", "title": "First Artist"}),
                    (
                        paths[1],
                        {"artist": "Second Title", "title": "Second Artist"},
                    ),
                ],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_preferences_persist_acoustid_lookup_configuration(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            dialog = PreferencesDialog(
                window.model.HEADERS,
                set(range(window.model.columnCount())),
                window,
            )
            dialog.acoustid_client_key_input.setText("application-key")
            dialog.acoustid_user_key_input.setText("user-key")
            dialog.fpcalc_path_input.setText(r"C:\tools\fpcalc.exe")
            with (
                patch.object(dialog, "exec", return_value=1),
                patch(
                    "audio_manager.main_window.PreferencesDialog",
                    return_value=dialog,
                ),
            ):
                window._open_preferences()

            self.assertEqual(
                self.settings.value("acoustid/client_key"),
                "application-key",
            )
            self.assertEqual(
                self.settings.value("acoustid/user_key"),
                "user-key",
            )
            self.assertEqual(
                self.settings.value("acoustid/fpcalc_path"),
                r"C:\tools\fpcalc.exe",
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_clear_tags_confirmation_clears_metadata_rating_and_artwork(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        audio_file = library / "song.mp3"
        audio_file.write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(
                AudioMetadata(
                    title="Title",
                    artist="Artist",
                    album="Album",
                    lyrics="Lyrics",
                ),
                4,
            ),
        ):
            catalog.synchronize()
        track = catalog.get_track(str(audio_file))
        if track is None:
            self.fail("Test track was not indexed.")
        self.settings.setValue("library/root", normalize_path(str(library)))
        window = MainWindow(catalog)
        try:
            window._display_track(track)
            with (
                patch(
                    "audio_manager.main_window.QMessageBox.warning",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as confirmation,
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.write_audio_tags") as write_tags,
            ):
                window.clear_tags_button.click()

            confirmation.assert_called_once()
            write_tags.assert_called_once()
            self.assertTrue(write_tags.call_args.kwargs["clear_artwork"])
            cleared = catalog.get_track(str(audio_file))
            if cleared is None:
                self.fail("Cleared track was removed from the catalog.")
            self.assertEqual(cleared.metadata, AudioMetadata())
            self.assertEqual(cleared.rating, 0)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_clear_tags_button_clears_all_selected_tracks(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        tracks: list[AudioTrack] = []
        for name in ("first.mp3", "second.mp3"):
            path = library / name
            path.write_bytes(b"audio")
            stat = path.stat()
            tracks.append(
                AudioTrack(
                    path=str(path),
                    metadata=AudioMetadata(
                        title=Path(name).stem,
                        artist="Artist",
                        album="Album",
                        lyrics="Lyrics",
                    ),
                    rating=3,
                    file_size=stat.st_size,
                    modified_ns=stat.st_mtime_ns,
                )
            )
        window = MainWindow(
            Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        )
        try:
            window.model.set_tracks(tracks)
            paths = [track.path for track in tracks]
            window._restore_track_selection(paths, paths[0])
            self.assertTrue(window._batch_mode)
            self.assertTrue(window.clear_tags_button.isEnabled())

            with (
                patch(
                    "audio_manager.main_window.QMessageBox.warning",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as confirmation,
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.BatchTagWorker.start") as start,
            ):
                window.clear_tags_button.click()

            confirmation.assert_called_once()
            start.assert_called_once()
            worker = window._batch_tag_worker
            if worker is None:
                self.fail("Clear-tags worker was not created.")
            self.assertEqual([item.path for item in worker.plan], paths)
            self.assertTrue(all(item.clear_artwork for item in worker.plan))
            self.assertTrue(all(item.rating == 0 for item in worker.plan))
            self.assertTrue(
                all(
                    not any(item.fields.values())
                    for item in worker.plan
                )
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_clear_tags_keeps_editor_values_when_file_write_fails(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        window = MainWindow(catalog)
        try:
            window._selected_path = str(Path(self.temp_dir.name) / "song.mp3")
            window.title_input.setText("Keep this title")
            window.rating_input.setCurrentIndex(4)
            with (
                patch(
                    "audio_manager.main_window.QMessageBox.warning",
                    return_value=QMessageBox.StandardButton.Yes,
                ),
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch(
                    "audio_manager.main_window.write_audio_tags",
                    side_effect=OSError("write failed"),
                ),
                patch("audio_manager.main_window.QMessageBox.critical"),
            ):
                window._clear_tags()

            self.assertEqual(window.title_input.text(), "Keep this title")
            self.assertEqual(window.rating_input.currentData(), 4)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_confirmed_extension_correction_renames_file_and_catalog_entry(self) -> None:
        base = Path(self.temp_dir.name)
        library = base / "library"
        library.mkdir()
        source = library / "song.mp3"
        source.write_bytes(b"audio")
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Song"), 0),
        ):
            catalog.synchronize()

        window = MainWindow(catalog)
        destination = library / "song.m4a"
        try:
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".m4a",
                ),
                patch(
                    "audio_manager.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as confirmation,
            ):
                corrected = window._correct_track_extensions([str(source)])

            confirmation.assert_called_once()
            self.assertEqual(
                corrected,
                {normalize_path(str(source)): normalize_path(str(destination))},
            )
            self.assertFalse(source.exists())
            self.assertTrue(destination.exists())
            self.assertIsNone(catalog.get_track(str(source)))
            self.assertIsNotNone(catalog.get_track(str(destination)))
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_saving_tags_corrects_extension_before_writing(self) -> None:
        base = Path(self.temp_dir.name)
        library = base / "library"
        library.mkdir()
        source = library / "song.mp3"
        destination = library / "song.m4a"
        source.write_bytes(b"audio")
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Song"), 0),
        ):
            catalog.synchronize()
        track = catalog.get_track(str(source))
        if track is None:
            self.fail("Test track was not indexed.")

        window = MainWindow(catalog)
        try:
            window._display_track(track)
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".m4a",
                ),
                patch(
                    "audio_manager.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ),
                patch("audio_manager.main_window.write_audio_tags") as write_tags,
            ):
                window._save_tags()

            write_tags.assert_called_once()
            self.assertEqual(
                normalize_path(write_tags.call_args.args[0]),
                normalize_path(str(destination)),
            )
            self.assertFalse(source.exists())
            self.assertTrue(destination.exists())
            self.assertIsNotNone(catalog.get_track(str(destination)))
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_artwork_import_and_removal_update_the_audio_file(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        audio_file = library / "song.mp3"
        audio_file.write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Title"), 0),
        ):
            catalog.synchronize()
        track = catalog.get_track(str(audio_file))
        if track is None:
            self.fail("Test track was not indexed.")
        self.settings.setValue("library/root", normalize_path(str(library)))
        window = MainWindow(catalog)
        try:
            with patch(
                "audio_manager.main_window.read_audio_artwork",
                return_value=None,
            ):
                window._display_track(track)
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.write_audio_artwork") as write_artwork,
            ):
                artwork = b"\xff\xd8\xfftest artwork"
                window._save_artwork(str(audio_file), artwork)
                window._save_artwork(str(audio_file), None)

            self.assertEqual(
                [call.args for call in write_artwork.call_args_list],
                [(str(audio_file), artwork), (str(audio_file), None)],
            )
            self.assertEqual(window.artwork_preview.text(), "No cover artwork")
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_online_metadata_apply_passes_selected_cover_to_tag_writer(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        audio_file = library / "song.mp3"
        audio_file.write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Old title"), 0),
        ):
            catalog.synchronize()
        track = catalog.get_track(str(audio_file))
        if track is None:
            self.fail("Test track was not indexed.")
        self.settings.setValue("library/root", normalize_path(str(library)))
        self.settings.sync()
        window = MainWindow(catalog)
        dialog = MetadataLookupDialog(
            track.metadata.title,
            track.metadata.artist,
            [track],
            track.path,
            window,
        )
        try:
            cover = b"\x89PNG\r\n\x1a\ncover"
            dialog._cover_artwork_data = cover
            dialog.use_cover_artwork_checkbox.setEnabled(True)
            dialog.use_cover_artwork_checkbox.setChecked(True)
            candidate = MetadataCandidate(
                recording_id="recording-id",
                score=100,
                metadata=AudioMetadata(title="Online title"),
            )
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.write_audio_tags") as write_tags,
                patch.object(window, "_set_artwork_preview") as preview,
            ):
                window._apply_metadata_candidate(candidate, track.path, dialog)

            self.assertEqual(
                write_tags.call_args.kwargs["artwork_data"],
                cover,
            )
            preview.assert_any_call(cover)
            self.assertTrue(dialog.has_applied)
        finally:
            dialog.close()
            dialog.deleteLater()
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_resizing_header_section_does_not_sort_tracks(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window.resize(1280, 760)
            window.show()
            self.app.processEvents()
            header = window.sort_header
            section = 0
            original_width = header.sectionSize(section)
            x = header.sectionViewportPosition(section) + original_width - 1
            y = header.height() // 2
            QTest.mousePress(
                header.viewport(),
                Qt.MouseButton.LeftButton,
                pos=QPoint(x, y),
            )
            QTest.mouseMove(
                header.viewport(),
                QPoint(x + 40, y),
                delay=100,
            )
            QTest.mouseRelease(
                header.viewport(),
                Qt.MouseButton.LeftButton,
                pos=QPoint(x + 40, y),
            )
            self.app.processEvents()

            self.assertEqual(window.model.sort_keys, [])
            self.assertGreater(header.sectionSize(section), original_width)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_player_controls_are_fixed_while_seek_slider_expands(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window.resize(1280, 760)
            window.show()
            self.app.processEvents()
            initial_seek_width = window.position_slider.width()
            volume_size = window.volume_slider.size()
            button_sizes = [
                button.size()
                for button in (
                    window.previous_button,
                    window.play_button,
                    window.stop_button,
                    window.next_button,
                    window.equalizer_button,
                    window.mute_button,
                )
            ]
            preset_size = window.equalizer_preset_combo.size()

            window.resize(1600, 760)
            self.app.processEvents()

            self.assertGreater(window.position_slider.width(), initial_seek_width)
            self.assertEqual(window.volume_slider.size(), volume_size)
            self.assertEqual(
                [
                    button.size()
                    for button in (
                        window.previous_button,
                        window.play_button,
                        window.stop_button,
                        window.next_button,
                        window.equalizer_button,
                        window.mute_button,
                    )
                ],
                button_sizes,
            )
            self.assertEqual(window.equalizer_preset_combo.size(), preset_size)
            player_layout = window.player_bar.layout()
            if player_layout is None:
                self.fail("Player layout was not created.")
            self.assertEqual(player_layout.count(), 2)
            self.assertIs(player_layout.itemAt(0).widget(), window.play_button)
            self.assertLess(
                window.play_button.mapTo(window.player_bar, QPoint(0, 0)).x(),
                window.previous_button.mapTo(window.player_bar, QPoint(0, 0)).x(),
            )
            self.assertGreaterEqual(
                window.play_button.height(),
                2 * window.previous_button.height(),
            )
            player_rows = player_layout.itemAt(1).widget().layout()
            self.assertIsNotNone(player_rows)
            self.assertEqual(player_rows.count(), 2)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_content_panels_and_folder_path_have_the_requested_order(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertEqual(window.library_panel.title(), "Library Folder")
            self.assertEqual(window.song_list_panel.title(), "Song List")
            folder_layout = window.library_panel.layout()
            if folder_layout is None:
                self.fail("Library panel layout was not created.")
            self.assertLess(
                folder_layout.indexOf(window.folder_tree),
                folder_layout.indexOf(window.library_root_label),
            )
            player_layout = window.player_bar.layout()
            if player_layout is None:
                self.fail("Player layout was not created.")
            play_item = player_layout.itemAt(0)
            if play_item is None or play_item.widget() is not window.play_button:
                self.fail("Large Play/Pause button was not placed at the left.")
            rows_item = player_layout.itemAt(1)
            if rows_item is None or rows_item.widget() is None:
                self.fail("Player control rows were not created.")
            rows_layout = rows_item.widget().layout()
            if rows_layout is None:
                self.fail("Player control rows layout was not created.")
            transport_item = rows_layout.itemAt(0)
            if transport_item is None:
                self.fail("Player transport row was not created.")
            transport_row = transport_item.layout()
            if transport_row is None:
                self.fail("Player transport row layout was not created.")
            transport_widgets = []
            for index in range(5):
                item = transport_row.itemAt(index)
                if item is None:
                    self.fail("A transport control was not created.")
                transport_widgets.append(item.widget())
            self.assertEqual(
                transport_widgets,
                [
                    window.previous_button,
                    window.stop_button,
                    window.next_button,
                    window.equalizer_preset_combo,
                    window.equalizer_button,
                ],
            )
            seek_volume_item = rows_layout.itemAt(1)
            if seek_volume_item is None:
                self.fail("Player seek and volume row was not created.")
            seek_volume_row = seek_volume_item.layout()
            if seek_volume_row is None:
                self.fail("Player seek and volume row layout was not created.")
            seek_volume_widgets = []
            for index in range(5):
                item = seek_volume_row.itemAt(index)
                if item is None:
                    self.fail("A seek or volume control was not created.")
                seek_volume_widgets.append(item.widget())
            self.assertEqual(
                seek_volume_widgets,
                [
                    window.position_slider,
                    window.time_label,
                    window.volume_label,
                    window.volume_slider,
                    window.mute_button,
                ],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_mute_toggle_preserves_volume_slider_and_equalizer_combo_applies_presets(
        self,
    ) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertEqual(
                [
                    window.equalizer_preset_combo.itemText(index)
                    for index in range(window.equalizer_preset_combo.count())
                ],
                [
                    "BASS BOOST",
                    "TREBLE BOOST",
                    "ROCK",
                    "POP",
                    "JAZZ",
                    "VOCAL",
                    "TRIBUNE",
                    "FLAT",
                    "CUSTOM",
                ],
            )
            self.assertEqual(window.mute_button.size(), QSize(30, 30))
            self.assertEqual(window.mute_button.text(), "")
            self.assertFalse(window.mute_button.icon().isNull())
            with (
                patch.object(window.player, "setVolume") as set_volume,
                patch.object(window.player, "setEqualizer") as set_equalizer,
            ):
                window.mute_button.click()
                set_volume.assert_called_with(0)
                self.assertEqual(window.mute_button.text(), "")
                self.assertEqual(window.mute_button.toolTip(), "Restore audio")

                window.volume_slider.setValue(42)
                set_volume.assert_called_with(0)
                window.mute_button.click()
                set_volume.assert_called_with(0.42)
                self.assertEqual(window.mute_button.text(), "")
                self.assertEqual(window.mute_button.toolTip(), "Mute audio")

                window.equalizer_preset_combo.setCurrentText("ROCK")
                set_equalizer.assert_called_with(EQUALIZER_PRESETS["ROCK"])
                self.assertEqual(
                    window._equalizer_gains,
                    EQUALIZER_PRESETS["ROCK"],
                )
                window._apply_equalizer((1,) * 10)
                self.assertEqual(
                    window.equalizer_preset_combo.currentText(),
                    "CUSTOM",
                )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_tag_editor_actions_use_icon_only_toolbar_buttons(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            toolbar = window.tag_editor_toolbar
            self.assertEqual(
                toolbar.toolButtonStyle(),
                Qt.ToolButtonStyle.ToolButtonIconOnly,
            )
            self.assertFalse(toolbar.isMovable())
            self.assertFalse(toolbar.isFloatable())
            buttons = (
                (window.save_button, "Save Tags"),
                (window.metadata_lookup_button, "Search Online Metadata…"),
                (window.lyrics_lookup_button, "Search Lyrics Online"),
            )
            self.assertEqual(len(toolbar.actions()), len(buttons))
            for index, (button, label) in enumerate(buttons):
                self.assertIs(toolbar.widgetForAction(toolbar.actions()[index]), button)
                self.assertEqual(button.text(), "")
                self.assertEqual(button.toolTip(), label)
                self.assertEqual(button.accessibleName(), label)
                self.assertEqual(button.size(), QSize(30, 30))
                self.assertFalse(button.icon().isNull())
            self.assertNotIn(
                window.clear_tags_button,
                [
                    toolbar.widgetForAction(action)
                    for action in toolbar.actions()
                ],
            )

            window._display_track(self._track("song.mp3", "Song", "Artist"))
            self.assertTrue(window.lyrics_lookup_button.isEnabled())
            window._show_batch_tag_editor(2)
            self.assertFalse(window.lyrics_lookup_button.isEnabled())
            window._clear_editor()
            self.assertFalse(window.lyrics_lookup_button.isEnabled())
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_lyrics_lookup_opens_encoded_lrclib_search(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window._selected_path = str(Path(self.temp_dir.name) / "fallback.mp3")
            window.title_input.setText("Song & Title")
            window.artist_input.setText("Artist / Band")
            with patch(
                "audio_manager.main_window.QDesktopServices.openUrl",
                return_value=True,
            ) as open_url:
                window._search_lyrics_online()

            open_url.assert_called_once()
            self.assertEqual(
                bytes(open_url.call_args.args[0].toEncoded()).decode("ascii"),
                "https://lrclib.net/search/Song%20%26%20Title%20Artist%20%2F%20Band",
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_lyrics_editor_uses_fixed_consolas_style(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertFalse(window.lyrics_input.acceptRichText())
            self.assertIn("color: #000000", window.lyrics_input.styleSheet())
            self.assertIn(
                "background-color: #FFFFFF",
                window.lyrics_input.styleSheet(),
            )
            self.assertIn("font-family: Consolas", window.lyrics_input.styleSheet())
            self.assertIn("font-size: 9pt", window.lyrics_input.styleSheet())
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_lyrics_lookup_falls_back_to_filename_and_reports_browser_failure(
        self,
    ) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            window._selected_path = str(
                Path(self.temp_dir.name) / "Fallback Song.mp3"
            )
            with (
                patch(
                    "audio_manager.main_window.QDesktopServices.openUrl",
                    return_value=False,
                ) as open_url,
                patch(
                    "audio_manager.main_window.QMessageBox.warning"
                ) as warning,
            ):
                window._search_lyrics_online()

            self.assertEqual(
                bytes(open_url.call_args.args[0].toEncoded()).decode("ascii"),
                "https://lrclib.net/search/Fallback%20Song",
            )
            warning.assert_called_once_with(
                window,
                "Could Not Open Browser",
                "Could not open the LRCLIB search in your browser.",
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_equalizer_custom_presets_persist_and_slider_applies_on_release(self) -> None:
        dialog = EqualizerDialog(
            EQUALIZER_PRESETS["FLAT"],
            custom_presets={},
            settings=self.settings,
        )
        try:
            changed = QSignalSpy(dialog.gainsChanged)
            slider = dialog.sliders[0]
            slider.setSliderDown(True)
            slider.setValue(3)
            self.assertEqual(changed.count(), 0)
            slider.setSliderDown(False)
            self.assertEqual(changed.count(), 1)
            self.assertEqual(changed.at(0)[0][0], 3)

            custom_gains = dialog.gains()
            self.assertTrue(
                dialog._store_custom_presets({"My EQ": custom_gains})
            )
            self.assertEqual(
                load_custom_equalizer_presets(self.settings),
                {"My EQ": custom_gains},
            )
        finally:
            dialog.close()

    def test_custom_equalizer_preset_can_be_saved_renamed_and_deleted(self) -> None:
        dialog = EqualizerDialog(
            EQUALIZER_PRESETS["FLAT"],
            custom_presets={},
            settings=self.settings,
        )
        try:
            dialog.sliders[0].setValue(4)
            with patch(
                "audio_manager.equalizer_dialog.QInputDialog.getText",
                return_value=("Warm Mix", True),
            ):
                dialog._save_custom_preset()
            self.assertEqual(dialog.selected_preset, "Warm Mix")
            self.assertIn("Warm Mix", load_custom_equalizer_presets(self.settings))

            with patch(
                "audio_manager.equalizer_dialog.QInputDialog.getText",
                return_value=("Soft Mix", True),
            ):
                dialog._rename_custom_preset()
            self.assertEqual(dialog.selected_preset, "Soft Mix")
            self.assertNotIn("Warm Mix", load_custom_equalizer_presets(self.settings))

            with patch(
                "audio_manager.equalizer_dialog.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                dialog._delete_custom_preset()
            self.assertEqual(dialog.selected_preset, "CUSTOM")
            self.assertEqual(load_custom_equalizer_presets(self.settings), {})
        finally:
            dialog.close()

    def test_custom_equalizer_preset_restores_with_last_gains(self) -> None:
        custom_gains = (2, 1, 0, 0, 0, 0, 0, 0, 0, 0)
        self.settings.setValue(
            "equalizer/custom_presets",
            '{"Warm": [2, 1, 0, 0, 0, 0, 0, 0, 0, 0]}',
        )
        self.settings.setValue("equalizer/gains", list(custom_gains))
        self.settings.setValue("equalizer/preset", "Warm")
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertEqual(window._equalizer_gains, custom_gains)
            self.assertEqual(window.equalizer_preset_combo.currentText(), "Warm")
            with patch.object(window.player, "setEqualizer") as set_equalizer:
                window.equalizer_preset_combo.setCurrentText("FLAT")
                window.equalizer_preset_combo.setCurrentText("Warm")
                set_equalizer.assert_called_with(custom_gains)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_legacy_custom_preset_name_restores_as_uppercase_custom(self) -> None:
        custom_gains = (2, 1, 0, 0, 0, 0, 0, 0, 0, 0)
        self.settings.setValue("equalizer/gains", list(custom_gains))
        self.settings.setValue("equalizer/preset", "Custom")
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertEqual(window._equalizer_gains, custom_gains)
            self.assertEqual(window.equalizer_preset_combo.currentText(), "CUSTOM")
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_rating_uses_black_filled_stars_and_unrated_is_blank(self) -> None:
        model = TrackTableModel()
        unrated = self._track("unrated.mp3", "Song", "Artist")
        rated = AudioTrack(
            path=str(Path(tempfile.gettempdir()) / "rated.mp3"),
            metadata=AudioMetadata(title="Rated", artist="Artist"),
            rating=3,
            file_size=0,
            modified_ns=0,
        )
        model.set_tracks([unrated, rated])

        self.assertEqual(model.data(model.index(0, 6)), "")
        self.assertEqual(model.data(model.index(0, 8)), Path(unrated.path).name)
        self.assertEqual(model.data(model.index(0, 9)), str(Path(unrated.path).parent))
        self.assertEqual(model.data(model.index(1, 6)), "★★★")
        color = model.data(
            model.index(1, 6),
            Qt.ItemDataRole.ForegroundRole,
        )
        if not isinstance(color, QColor):
            self.fail("Rating foreground was not returned as a QColor.")
        self.assertEqual(color.name(), "#000000")
        self.assertEqual(model.columnCount(), 10)

    def test_rating_combos_show_only_filled_black_stars(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            expected = ["No rating", "★", "★★", "★★★", "★★★★", "★★★★★"]
            self.assertEqual(
                [
                    window.rating_input.itemText(index)
                    for index in range(window.rating_input.count())
                ],
                expected,
            )
            delegate = window.table.itemDelegateForColumn(6)
            editor = delegate.createEditor(
                window.table,
                QStyleOptionViewItem(),
                QModelIndex(),
            )
            if not isinstance(editor, QComboBox):
                self.fail("Rating editor did not create a combo box.")
            self.assertEqual(
                [editor.itemText(index) for index in range(editor.count())],
                expected,
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_empty_title_stays_blank_and_sorts_as_blank(self) -> None:
        model = TrackTableModel()
        tagged_track = self._track("a-file.mp3", "Tagged title", "Artist")
        untagged_track = self._track("z-file.mp3", "", "Artist")
        model.set_tracks([tagged_track, untagged_track])

        model.sort_by_column(0, False)

        self.assertEqual(model.tracks, [untagged_track, tagged_track])
        self.assertEqual(model.data(model.index(0, 0)), "")
        self.assertEqual(model.data(model.index(0, 8)), "z-file.mp3")

    def test_track_rows_use_extension_colors(self) -> None:
        model = TrackTableModel()
        tracks = [
            self._track("song.mp3", "MP3", "Artist"),
            self._track("song.m4a", "M4A", "Artist"),
            self._track("song.wma", "WMA", "Artist"),
            self._track("song.other", "Other", "Artist"),
        ]
        model.set_tracks(tracks)

        for row, expected_color in enumerate(
            ("#000000", "#1d4ed8", "#0f766e", "#475569")
        ):
            color = model.data(
                model.index(row, 0),
                Qt.ItemDataRole.ForegroundRole,
            )
            if not isinstance(color, QColor):
                self.fail("The model did not return a QColor for the file type.")
            self.assertEqual(color.name(), expected_color)

    def test_track_table_uses_blue_theme(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            self.assertTrue(window.table.alternatingRowColors())
            self.assertEqual(
                window.table.verticalHeader().defaultSectionSize(),
                24,
            )
            self.assertEqual(window.table.horizontalHeader().height(), 30)
            stylesheet = window.table.styleSheet()
            for color in (
                "#FFFFFF",
                "#EAF4FF",
                "#082F49",
                "#A5F3FC",
                "#2563EB",
            ):
                self.assertIn(color, stylesheet)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_inline_edit_model_allows_tag_and_rating_but_not_file_type(self) -> None:
        model = TrackTableModel()
        track = self._track("song.mp3", "Song", "Artist")
        model.set_tracks([track])
        edits: list[tuple[str, int, object]] = []
        model.editRequested.connect(
            lambda path, column, value: edits.append((path, column, value))
        )

        self.assertTrue(
            model.setData(
                model.index(0, 0),
                "Updated Title",
                Qt.ItemDataRole.EditRole,
            )
        )
        self.assertTrue(
            model.setData(
                model.index(0, 6),
                4,
                Qt.ItemDataRole.EditRole,
            )
        )
        self.assertFalse(
            model.flags(model.index(0, 7)) & Qt.ItemFlag.ItemIsEditable
        )
        self.assertFalse(
            model.setData(
                model.index(0, 7),
                "WMA",
                Qt.ItemDataRole.EditRole,
            )
        )
        self.assertEqual(edits, [(track.path, 0, "Updated Title"), (track.path, 6, 4)])

    def test_grid_editing_requires_f2_and_double_click_plays_track(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        audio_file = Path(self.temp_dir.name) / "song.mp3"
        audio_file.write_bytes(b"audio")
        track = AudioTrack(
            path=str(audio_file),
            metadata=AudioMetadata(title="Song", artist="Artist"),
            rating=0,
            file_size=5,
            modified_ns=0,
        )
        window = MainWindow(catalog)
        try:
            with patch.object(window.player, "play") as play:
                window.resize(1280, 760)
                window.model.set_tracks([track])
                window.show()
                self.app.processEvents()
                index = window.model.index(0, 0)
                window._restore_track_selection([track.path], track.path)
                self.app.processEvents()

                self.assertEqual(
                    window.table.editTriggers(),
                    QAbstractItemView.EditTrigger.EditKeyPressed,
                )
                window.table.doubleClicked.emit(index)
                play.assert_called_once_with(str(audio_file))
                self.assertNotEqual(
                    window.table.state(),
                    QAbstractItemView.State.EditingState,
                )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_header_order_is_saved_and_restored(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        first = MainWindow(catalog)
        try:
            self.assertTrue(first.sort_header.sectionsMovable())
            first.sort_header.moveSection(0, 1)
            self.app.processEvents()
            self.assertTrue(self.settings.value("library/table_header"))
        finally:
            first.folder_monitor.timer.stop()
            first.close()
            first.deleteLater()
            self.app.processEvents()

        second = MainWindow(catalog)
        try:
            self.assertEqual(second.sort_header.visualIndex(0), 1)
        finally:
            second.folder_monitor.timer.stop()
            second.close()
            second.deleteLater()
            self.app.processEvents()

    def test_file_name_inline_edit_renames_file_and_catalog_entry(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        source = library / "old-name.mp3"
        destination = library / "new-name.mp3"
        source.write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Song"), 0),
        ):
            catalog.synchronize()
        self.settings.setValue("library/root", normalize_path(str(library)))
        window = MainWindow(catalog)
        try:
            with patch.object(window, "_stop_player_for_file_change"):
                window._apply_inline_edit(str(source), 8, "new-name")

            self.assertFalse(source.exists())
            self.assertTrue(destination.exists())
            self.assertIsNone(catalog.get_track(str(source)))
            renamed = catalog.get_track(str(destination))
            if renamed is None:
                self.fail("Renamed track is missing from the catalog.")
            self.assertEqual(renamed.metadata.title, "Song")
            self.assertEqual(window._selected_path, normalize_path(str(destination)))
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_inline_metadata_edit_updates_file_tags_and_catalog(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        audio_file = library / "song.mp3"
        audio_file.write_bytes(b"audio")
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(title="Original"), 0),
        ):
            catalog.synchronize()
        self.settings.setValue("library/root", normalize_path(str(library)))
        window = MainWindow(catalog)
        try:
            with (
                patch(
                    "audio_manager.main_window.detect_audio_extension",
                    return_value=".mp3",
                ),
                patch("audio_manager.main_window.write_audio_tags") as write_tags,
            ):
                window._apply_inline_edit(str(audio_file), 0, "Updated")

            write_tags.assert_called_once()
            updated = catalog.get_track(str(audio_file))
            if updated is None:
                self.fail("Edited track is missing from the catalog.")
            self.assertEqual(updated.metadata.title, "Updated")
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_folder_checkbox_and_enter_search_use_expected_scope(self) -> None:
        base = Path(self.temp_dir.name)
        library = base / "library"
        child = library / "child"
        child.mkdir(parents=True)
        outside = base / "outside"
        outside.mkdir()
        (library / "direct.mp3").write_bytes(b"direct audio")
        (child / "nested.mp3").write_bytes(b"nested audio")
        (outside / "outside.mp3").write_bytes(b"outside audio")
        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_root(str(library))
        catalog.add_root(str(outside))

        def metadata_for(path: str) -> tuple[AudioMetadata, int]:
            if Path(path).name == "nested.mp3":
                return AudioMetadata(title="Nested Target", album="Album Only"), 0
            if Path(path).name == "outside.mp3":
                return AudioMetadata(title="Outside Root"), 0
            return AudioMetadata(title="Direct Track"), 0

        with patch(
            "audio_manager.catalog.read_audio_tags",
            side_effect=metadata_for,
        ):
            catalog.synchronize()

        window = MainWindow(catalog)
        try:
            window.show()
            self.app.processEvents()
            header = window.table.horizontalHeader()
            self._click_header(header, 1)
            self._click_header(header, 0, control=True)
            self._click_header(header, 0, control=True)
            self.assertEqual(window.model.sort_keys, [(1, True), (0, False)])
            self.assertEqual(
                header.sectionResizeMode(0),
                QHeaderView.ResizeMode.Interactive,
            )

            with patch.object(window, "_start_sync"):
                window._set_library_root(str(library))
            self.assertEqual([Path(track.path).name for track in window.model.tracks], ["direct.mp3"])

            window.include_subfolders_checkbox.setChecked(True)
            self.assertEqual(len(window.model.tracks), 2)

            self.app.processEvents()
            child_index = window.folder_model.index(str(child))
            window.folder_tree.setCurrentIndex(child_index)
            self.app.processEvents()
            self.assertEqual(window._selected_folder, normalize_path(str(child)))
            self.assertEqual([Path(track.path).name for track in window.model.tracks], ["nested.mp3"])

            window.search_input.setText("direct track")
            window.search_input.returnPressed.emit()
            self.assertEqual([Path(track.path).name for track in window.model.tracks], ["direct.mp3"])

            window.search_input.setText("album only")
            window._search_library()
            self.assertEqual(window.model.tracks, [])

            window.search_input.setText("outside root")
            window._search_library()
            self.assertEqual(window.model.tracks, [])

            window.clear_search_button.click()
            self.assertEqual(window.search_input.text(), "")
            self.assertEqual(window._search_query, "")
            self.assertEqual(
                [Path(track.path).name for track in window.model.tracks],
                ["nested.mp3"],
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_watch_folder_checkbox_filters_tracks_recursively(self) -> None:
        base = Path(self.temp_dir.name)
        watched = base / "watched"
        nested = watched / "nested"
        deeper = nested / "deeper"
        deeper.mkdir(parents=True)
        direct_file = watched / "direct.mp3"
        nested_file = nested / "nested.mp3"
        deeper_file = deeper / "deeper.mp3"
        for path in (direct_file, nested_file, deeper_file):
            path.write_bytes(b"audio")

        catalog = Catalog(base / "catalog.sqlite3")
        catalog.add_root(str(watched))
        catalog.add_watch_folder(str(watched))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(), 0),
        ):
            catalog.synchronize()

        window = MainWindow(catalog)
        try:
            self.assertEqual(window.watch_folder_list.count(), 1)
            self.assertFalse(hasattr(window, "watch_folder_tree"))
            self.assertFalse(window.include_watch_subfolders_checkbox.isChecked())
            window.watch_folder_list.setCurrentRow(0)
            self.assertEqual(
                [Path(track.path).name for track in window.model.tracks],
                ["direct.mp3"],
            )

            window.include_subfolders_checkbox.setChecked(True)
            self.assertEqual(
                [Path(track.path).name for track in window.model.tracks],
                ["direct.mp3"],
            )
            window.include_watch_subfolders_checkbox.setChecked(True)
            self.assertEqual(
                {Path(track.path).name for track in window.model.tracks},
                {"direct.mp3", "nested.mp3", "deeper.mp3"},
            )
            window.include_watch_subfolders_checkbox.setChecked(False)
            self.assertEqual(
                {Path(track.path).name for track in window.model.tracks},
                {"direct.mp3"},
            )
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_mp3_cutter_uses_multiselection_from_library_list(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        window = MainWindow(catalog)
        paths = [
            self._track("first.mp3", "First", "Artist").path,
            self._track("second.mp3", "Second", "Artist").path,
        ]
        try:
            window.model.set_tracks(
                [
                    self._track("first.mp3", "First", "Artist"),
                    self._track("second.mp3", "Second", "Artist"),
                ]
            )
            window._restore_track_selection(paths, paths[1])

            self.assertEqual(
                window.table.selectionMode(),
                QAbstractItemView.SelectionMode.ExtendedSelection,
            )
            self.assertEqual(window._selected_track_paths(), paths)
            self.assertIsNone(window._selected_path)
            self.assertTrue(window._batch_mode)

            with patch("audio_manager.main_window.MP3CutterDialog") as cutter:
                window._open_mp3_cutter()

            cutter.assert_called_once_with(catalog, paths, window)
            cutter.return_value.exec.assert_called_once_with()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_playback_completion_navigates_to_next_active_track(self) -> None:
        window = MainWindow(Catalog(Path(self.temp_dir.name) / "catalog.sqlite3"))
        try:
            with patch.object(window, "_navigate_track") as navigate:
                window.player.ended.emit()

            navigate.assert_called_once_with(1)
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_mp3_cutter_rejects_more_than_two_selected_mp3_files(self) -> None:
        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        window = MainWindow(catalog)
        tracks = [
            self._track(f"track-{number}.mp3", f"Track {number}", "Artist")
            for number in range(3)
        ]
        paths = [track.path for track in tracks]
        try:
            window.model.set_tracks(tracks)
            window._restore_track_selection(paths, paths[0])

            with (
                patch("audio_manager.main_window.QMessageBox.warning") as warning,
                patch("audio_manager.main_window.MP3CutterDialog") as cutter,
            ):
                window._open_mp3_cutter()

            warning.assert_called_once()
            cutter.assert_not_called()
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_delete_selected_files_removes_them_from_disk_and_active_catalog(self) -> None:
        library = Path(self.temp_dir.name) / "library"
        library.mkdir()
        paths = [library / "first.mp3", library / "second.mp3"]
        for path in paths:
            path.write_bytes(b"audio")

        catalog = Catalog(Path(self.temp_dir.name) / "catalog.sqlite3")
        catalog.add_root(str(library))
        with patch(
            "audio_manager.catalog.read_audio_tags",
            return_value=(AudioMetadata(), 0),
        ):
            catalog.synchronize()

        self.settings.setValue("library/root", normalize_path(str(library)))
        window = MainWindow(catalog)
        try:
            selected_paths = [track.path for track in catalog.list_tracks()]
            window._restore_track_selection(selected_paths, selected_paths[0])
            self.assertTrue(window.delete_button.isEnabled())

            with patch(
                "audio_manager.main_window.QMessageBox.warning",
                return_value=QMessageBox.StandardButton.Yes,
            ) as confirmation:
                window._delete_selected_tracks()

            confirmation.assert_called_once()
            self.assertFalse(any(path.exists() for path in paths))
            self.assertEqual(catalog.list_tracks(), [])
            self.assertIsNone(catalog.get_track(str(paths[0])))
            self.assertFalse(window.delete_button.isEnabled())
        finally:
            window.folder_monitor.timer.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    @staticmethod
    def _click_header(header, column: int, control: bool = False) -> None:
        x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
        y = header.height() // 2
        modifiers = (
            Qt.KeyboardModifier.ControlModifier
            if control
            else Qt.KeyboardModifier.NoModifier
        )
        QTest.mouseClick(
            header.viewport(),
            Qt.MouseButton.LeftButton,
            modifiers,
            QPoint(x, y),
        )

    @staticmethod
    def _track(name: str, title: str, artist: str) -> AudioTrack:
        path = str(Path(tempfile.gettempdir()) / name)
        return AudioTrack(
            path=path,
            metadata=AudioMetadata(title=title, artist=artist),
            rating=0,
            file_size=0,
            modified_ns=0,
        )
if __name__ == "__main__":
    unittest.main()
