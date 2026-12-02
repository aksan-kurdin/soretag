import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.models import AudioMetadata


class CatalogTests(unittest.TestCase):
    def test_initialization_removes_legacy_review_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "catalog.sqlite3"
            connection = sqlite3.connect(database)
            try:
                connection.execute("CREATE TABLE review_queue (path TEXT)")
            finally:
                connection.close()

            Catalog(database)

            connection = sqlite3.connect(database)
            try:
                table = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'review_queue'"
                ).fetchone()
            finally:
                connection.close()
            self.assertIsNone(table)

    def test_sync_indexes_new_file_and_does_not_reread_unchanged_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            audio_file = music / "song.mp3"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist"), 3),
            ) as read_tags:
                first = catalog.synchronize()
                second = catalog.synchronize()

            self.assertEqual(first.added, 1)
            self.assertEqual(first.unchanged, 0)
            self.assertEqual(second.added, 0)
            self.assertEqual(second.unchanged, 1)
            self.assertEqual(read_tags.call_count, 1)
            track = catalog.get_track(str(audio_file))
            self.assertIsNotNone(track)
            self.assertEqual(track.metadata.title, "Song")
            self.assertEqual(track.rating, 3)

    def test_sync_marks_removed_file_missing_without_deleting_its_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            audio_file = music / "song.mp3"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), 0),
            ):
                catalog.synchronize()
                audio_file.unlink()
                summary = catalog.synchronize()

            track = catalog.get_track(str(audio_file))
            self.assertEqual(summary.missing, 1)
            self.assertIsNotNone(track)
            self.assertTrue(track.missing)

    def test_sync_reports_discovered_count_and_indexing_progress(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            (music / "song.mp3").write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))
            progress: list[tuple[str, int, int]] = []

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), 0),
            ):
                catalog.synchronize(
                    root_paths=[str(music)],
                    progress=lambda stage, current, total: progress.append(
                        (stage, current, total)
                    ),
                )

            self.assertIn(("discovering", 1, 0), progress)
            self.assertIn(("indexing", 1, 1), progress)

    def test_search_uses_indexed_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            audio_file = music / "song.mp3"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist"), 0),
            ):
                catalog.synchronize()

            self.assertEqual(len(catalog.list_tracks("artist")), 1)
            self.assertEqual(catalog.list_tracks("missing"), [])

    def test_search_matches_title_and_artist_but_not_album_or_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "library"
            music.mkdir()
            audio_file = music / "path-only-term.mp3"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(
                    AudioMetadata(
                        title="Title Match",
                        artist="Artist Match",
                        album="Album Only Term",
                    ),
                    0,
                ),
            ):
                catalog.synchronize()

            self.assertEqual(len(catalog.list_tracks("title match")), 1)
            self.assertEqual(len(catalog.list_tracks("artist match")), 1)
            self.assertEqual(catalog.list_tracks("album only term"), [])
            self.assertEqual(catalog.list_tracks("path-only-term"), [])

    def test_folder_filter_can_include_or_exclude_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            library = base / "library"
            child = library / "child"
            child.mkdir(parents=True)
            direct_file = library / "direct.mp3"
            nested_file = child / "nested.mp3"
            direct_file.write_bytes(b"direct audio")
            nested_file.write_bytes(b"nested audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(library))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                side_effect=[
                    (AudioMetadata(title="Direct"), 0),
                    (AudioMetadata(title="Nested"), 0),
                ],
            ):
                catalog.synchronize()

            direct_tracks = catalog.list_tracks(
                folder_path=str(library),
                include_subfolders=False,
            )
            recursive_tracks = catalog.list_tracks(
                folder_path=str(library),
                include_subfolders=True,
            )
            self.assertEqual([Path(track.path).name for track in direct_tracks], ["direct.mp3"])
            self.assertEqual(
                {Path(track.path).name for track in recursive_tracks},
                {"direct.mp3", "nested.mp3"},
            )

    def test_watch_folder_can_index_files_without_being_a_library_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            watched = base / "watched"
            watched.mkdir()
            audio_file = watched / "song.mp3"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_watch_folder(str(watched))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), 0),
            ):
                track = catalog.index_audio_file(str(audio_file))

            self.assertIsNotNone(track)
            self.assertEqual(
                [item.path for item in catalog.list_tracks(folder_path=str(watched))],
                [normalize_path(str(audio_file))],
            )
            self.assertNotIn(normalize_path(str(watched)), catalog.roots())

    def test_sync_preserves_local_rating_when_format_has_no_embedded_rating(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            audio_file = music / "song.m4a"
            audio_file.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), None),
            ):
                catalog.synchronize()
                catalog.update_track(str(audio_file), AudioMetadata(title="Song"), 4)
                audio_file.write_bytes(b"changed audio bytes")
                catalog.synchronize()

            track = catalog.get_track(str(audio_file))
            self.assertIsNotNone(track)
            self.assertEqual(track.rating, 4)

    def test_move_updates_catalog_path_and_registers_destination_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            destination_root = base / "organized"
            music.mkdir()
            destination_root.mkdir()
            source = music / "song.mp3"
            destination = destination_root / "Artist" / "Song-2024.mp3"
            source.write_bytes(b"test audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist"), 0),
            ):
                catalog.synchronize()
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            catalog.record_moved_track(str(source), str(destination), str(destination_root))

            self.assertIsNone(catalog.get_track(str(source)))
            moved = catalog.get_track(str(destination))
            self.assertIsNotNone(moved)
            self.assertEqual(moved.metadata.title, "Song")
            self.assertIn(str(destination_root).lower(), [root.lower() for root in catalog.roots()])

    def test_scanning_one_root_does_not_mark_tracks_in_other_roots_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first_root = base / "first"
            second_root = base / "second"
            first_root.mkdir()
            second_root.mkdir()
            first_file = first_root / "first.mp3"
            second_file = second_root / "second.mp3"
            first_file.write_bytes(b"first")
            second_file.write_bytes(b"second")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(first_root))
            catalog.add_root(str(second_root))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(), 0),
            ):
                catalog.synchronize()
                first_file.unlink()
                summary = catalog.synchronize(root_paths=[str(first_root)])

            self.assertEqual(summary.missing, 1)
            first_track = catalog.get_track(str(first_file))
            second_track = catalog.get_track(str(second_file))
            if first_track is None or second_track is None:
                self.fail("A track record was unexpectedly removed.")
            self.assertTrue(first_track.missing)
            self.assertFalse(second_track.missing)

    def test_reset_clears_index_but_preserves_roots_and_watched_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            library = base / "library"
            watched = base / "watched"
            library.mkdir()
            watched.mkdir()
            audio_file = library / "song.mp3"
            audio_file.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(library))
            catalog.add_watch_folder(str(watched))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), 0),
            ):
                catalog.synchronize()

            catalog.reset_database()

            self.assertEqual(catalog.list_tracks(), [])
            self.assertEqual(catalog.roots(), [str(library).lower()])
            self.assertEqual(catalog.watch_folders(), [str(watched).lower()])

    def test_rename_track_updates_catalog_path_after_file_move(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            library = base / "library"
            library.mkdir()
            source = library / "old-name.mp3"
            destination = library / "new-name.mp3"
            source.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(library))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song"), 0),
            ):
                catalog.synchronize()

            source.rename(destination)
            renamed = catalog.rename_track(str(source), str(destination))

            self.assertIsNone(catalog.get_track(str(source)))
            self.assertEqual(renamed.path, str(destination).lower())
            self.assertEqual(renamed.metadata.title, "Song")


if __name__ == "__main__":
    unittest.main()
