import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audio_manager.catalog import Catalog
from audio_manager.filename_tags import (
    apply_filename_tag_previews,
    preview_filename_tags,
)
from audio_manager.models import AudioMetadata, AudioTrack


class FilenameTagTests(unittest.TestCase):
    def test_track_placeholder_preserves_zero_padded_track_number(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "041. pUrNaMa iNdAh.mp3"
            path.write_bytes(b"audio")
            stat = path.stat()
            track = AudioTrack(
                path=str(path),
                metadata=AudioMetadata(),
                rating=0,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            preview = preview_filename_tags([track], "<track>. <title>")[0]

            self.assertTrue(preview.matched)
            if preview.metadata is None:
                self.fail("Expected filename tags to be parsed.")
            self.assertEqual(preview.metadata.track_number, "041")
            self.assertEqual(preview.metadata.title, "Purnama Indah")

    def test_void_placeholder_ignores_part_without_changing_other_tags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "041. pUrNaMa iNdAh.mp3"
            path.write_bytes(b"audio")
            stat = path.stat()
            track = AudioTrack(
                path=str(path),
                metadata=AudioMetadata(
                    artist="Existing Artist",
                    track_number="009",
                ),
                rating=0,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            preview = preview_filename_tags([track], "<void>. <title>")[0]

            self.assertTrue(preview.matched)
            if preview.metadata is None:
                self.fail("Expected filename tags to be parsed.")
            self.assertEqual(preview.metadata.title, "Purnama Indah")
            self.assertEqual(preview.metadata.artist, "Existing Artist")
            self.assertEqual(preview.metadata.track_number, "009")

    def test_preview_extracts_fields_and_preserves_unmentioned_tags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "The Beatles - Let It Be (1970).mp3"
            path.write_bytes(b"audio")
            stat = path.stat()
            track = AudioTrack(
                path=str(path),
                metadata=AudioMetadata(album="Existing Album", genre="Rock", lyrics="Lyrics"),
                rating=3,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            preview = preview_filename_tags(
                [track],
                "<artist> - <title> (<tahun>)",
            )[0]

            self.assertTrue(preview.matched)
            if preview.metadata is None:
                raise AssertionError("Expected filename tags to be parsed.")
            self.assertEqual(preview.metadata.artist, "The Beatles")
            self.assertEqual(preview.metadata.title, "Let It Be")
            self.assertEqual(preview.metadata.year, "1970")
            self.assertEqual(preview.metadata.album, "Existing Album")
            self.assertEqual(preview.metadata.lyrics, "Lyrics")

    def test_preview_reports_nonmatching_names_and_invalid_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "unstructured.mp3"
            path.write_bytes(b"audio")
            stat = path.stat()
            track = AudioTrack(
                path=str(path),
                metadata=AudioMetadata(),
                rating=0,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            preview = preview_filename_tags([track], "<artist> - <title>")[0]
            self.assertFalse(preview.matched)
            self.assertIn("does not match", preview.message)
            with self.assertRaisesRegex(ValueError, "Unknown placeholder"):
                preview_filename_tags([track], "<artist> - <unknown>")
            with self.assertRaisesRegex(ValueError, "at least one tag placeholder"):
                preview_filename_tags([track], "<void>")

    def test_apply_updates_file_tags_and_catalog_for_matching_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            music = base / "music"
            music.mkdir()
            path = music / "aRTIST - sOME song (2024).mp3"
            path.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(music))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(album="Album"), 2),
            ):
                catalog.synchronize()

            track = catalog.get_track(str(path))
            self.assertIsNotNone(track)
            if track is None:
                raise AssertionError("Synchronized file was not found in the catalog.")
            previews = preview_filename_tags(
                [track],
                "<artist> - <title> (<year>)",
            )
            with patch("audio_manager.filename_tags.write_audio_tags") as write_tags:
                result = apply_filename_tag_previews(catalog, previews)

            self.assertEqual(result.updated, 1)
            self.assertEqual(result.failed, ())
            write_tags.assert_called_once_with(
                track.path,
                AudioMetadata(
                    title="Some Song",
                    artist="Artist",
                    album="Album",
                    year="2024",
                ),
                2,
            )
            updated = catalog.get_track(str(path))
            self.assertIsNotNone(updated)
            if updated is None:
                raise AssertionError("Updated file was not found in the catalog.")
            self.assertEqual(updated.metadata.title, "Some Song")
            self.assertEqual(updated.metadata.year, "2024")
            self.assertEqual(updated.rating, 2)


if __name__ == "__main__":
    unittest.main()
