import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audio_manager.batch_tags import apply_batch_tag_plan, build_batch_tag_plan
from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata


class BatchTagTests(unittest.TestCase):
    def test_batch_clear_removes_tags_rating_and_artwork(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            path = music / "song.mp3"
            path.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))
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

            track = catalog.get_track(str(path))
            if track is None:
                self.fail("Synchronized file is missing.")
            fields = {
                "title": "",
                "artist": "",
                "album": "",
                "year": "",
                "genre": "",
                "track_number": "",
                "lyrics": "",
            }
            plan = build_batch_tag_plan(
                [track],
                fields,
                0,
                clear_artwork=True,
            )
            with patch("audio_manager.batch_tags.write_audio_tags") as write_tags:
                result = apply_batch_tag_plan(catalog, plan)

            self.assertEqual(result.updated, 1)
            write_tags.assert_called_once()
            self.assertEqual(
                write_tags.call_args.args,
                (str(path).casefold(), AudioMetadata(), 0),
            )
            self.assertEqual(
                write_tags.call_args.kwargs,
                {"clear_artwork": True},
            )
            updated = catalog.get_track(str(path))
            if updated is None:
                self.fail("Updated file is missing.")
            self.assertEqual(updated.metadata, AudioMetadata())
            self.assertEqual(updated.rating, 0)

    def test_batch_update_changes_only_requested_fields_and_preserves_rating(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            first = music / "first.mp3"
            second = music / "second.mp3"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            def read_tags(path: str) -> tuple[AudioMetadata, int]:
                title = "First" if Path(path).name == "first.mp3" else "Second"
                return AudioMetadata(title=title, artist="Existing Artist", album="Old Album"), 3

            with patch("audio_manager.catalog.read_audio_tags", side_effect=read_tags):
                catalog.synchronize()
            tracks = catalog.list_tracks()
            plan = build_batch_tag_plan(tracks, {"album": "New Album"}, None)

            with patch("audio_manager.batch_tags.write_audio_tags") as write_tags:
                result = apply_batch_tag_plan(catalog, plan)

            self.assertEqual(result.updated, 2)
            self.assertEqual(result.failed, ())
            self.assertEqual(write_tags.call_count, 2)
            for path in (first, second):
                updated = catalog.get_track(str(path))
                self.assertIsNotNone(updated)
                if updated is None:
                    raise AssertionError("Updated track is missing from the catalog.")
                self.assertEqual(updated.metadata.album, "New Album")
                self.assertEqual(updated.metadata.artist, "Existing Artist")
                self.assertEqual(updated.rating, 3)

    def test_empty_checked_value_clears_tag_and_invalid_changes_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            path = music / "song.mp3"
            path.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))
            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(album="Album"), 0),
            ):
                catalog.synchronize()

            track = catalog.get_track(str(path))
            self.assertIsNotNone(track)
            if track is None:
                raise AssertionError("Synchronized file is missing.")
            plan = build_batch_tag_plan([track], {"album": ""}, None)
            with patch("audio_manager.batch_tags.write_audio_tags"):
                result = apply_batch_tag_plan(catalog, plan)

            self.assertEqual(result.updated, 1)
            updated = catalog.get_track(str(path))
            self.assertIsNotNone(updated)
            if updated is None:
                raise AssertionError("Updated file is missing.")
            self.assertEqual(updated.metadata.album, "")
            with self.assertRaisesRegex(ValueError, "Track number"):
                build_batch_tag_plan([track], {"track_number": "track two"}, None)
            with self.assertRaisesRegex(ValueError, "Select at least one"):
                build_batch_tag_plan([track], {}, None)


if __name__ == "__main__":
    unittest.main()
