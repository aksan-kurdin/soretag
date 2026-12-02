import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.organizer import build_organization_plan, execute_organization


class OrganizerTests(unittest.TestCase):
    def test_preview_proper_cases_artist_and_title_and_accepts_track_alias(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.mp3"
            source.write_bytes(b"audio")
            stat = source.stat()
            track = AudioTrack(
                path=str(source),
                metadata=AudioMetadata(
                    title="mIXed title",
                    artist="dJ",
                    track_number="07",
                ),
                rating=0,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            plan = build_organization_plan(
                [track],
                temporary,
                "<artist>\\<track>-<title>.<ext>",
                ["DJ"],
            )

            self.assertEqual(plan[0].status, "Ready")
            self.assertEqual(
                Path(plan[0].destination).relative_to(base).as_posix(),
                "DJ/07-Mixed Title.mp3",
            )

            legacy_plan = build_organization_plan(
                [track],
                temporary,
                "<track_number>.<ext>",
            )
            self.assertEqual(legacy_plan[0].status, "Ready")
            self.assertEqual(Path(legacy_plan[0].destination).name, "07.mp3")

    def test_preview_sanitizes_windows_names_and_adds_collision_counters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source_dir = base / "source"
            destination_root = base / "organized"
            source_dir.mkdir()
            destination_root.mkdir()
            tracks = []
            for name in ("first.mp3", "second.mp3"):
                path = source_dir / name
                path.write_bytes(b"audio")
                stat = path.stat()
                tracks.append(
                    AudioTrack(
                        path=str(path),
                        metadata=AudioMetadata(
                            title="Song: One",
                            artist="Artist",
                            year="2024",
                        ),
                        rating=0,
                        file_size=stat.st_size,
                        modified_ns=stat.st_mtime_ns,
                    )
                )

            plan = build_organization_plan(
                tracks,
                str(destination_root),
                "<artist>\\<title>-<tahun>.<ext>",
            )

            self.assertEqual([item.status for item in plan], ["Ready", "Ready"])
            self.assertEqual(
                Path(plan[0].destination).relative_to(destination_root).as_posix(),
                "Artist/Song_ One-2024.mp3",
            )
            self.assertEqual(Path(plan[1].destination).name, "Song_ One-2024 (2).mp3")

    def test_preview_flags_missing_tag_and_rejects_extension_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "song.mp3"
            source.write_bytes(b"audio")
            stat = source.stat()
            track = AudioTrack(
                path=str(source),
                metadata=AudioMetadata(title="Song"),
                rating=0,
                file_size=stat.st_size,
                modified_ns=stat.st_mtime_ns,
            )

            missing_artist = build_organization_plan(
                [track],
                temporary,
                "<artist>\\<title>.<ext>",
            )[0]
            wrong_extension = build_organization_plan(
                [track],
                temporary,
                "<title>.wma",
            )[0]

            self.assertEqual(missing_artist.status, "Needs review")
            self.assertIn("Tag artist is empty", missing_artist.message)
            self.assertEqual(wrong_extension.status, "Needs review")
            self.assertIn("cannot change the extension", wrong_extension.message)

    def test_execute_moves_file_and_updates_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source_dir = base / "source"
            destination_root = base / "organized"
            source_dir.mkdir()
            destination_root.mkdir()
            source = source_dir / "song.mp3"
            source.write_bytes(b"audio")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_root(str(source_dir))

            with patch(
                "audio_manager.catalog.read_audio_tags",
                return_value=(AudioMetadata(title="Song", artist="Artist", year="2024"), 0),
            ):
                catalog.synchronize()

            track = catalog.get_track(str(source))
            self.assertIsNotNone(track)
            if track is None:
                self.fail("Synchronized file was not found in the catalog.")
            plan = build_organization_plan(
                [track],
                str(destination_root),
                "<artist>\\<title>-<year>.<ext>",
            )
            destination = destination_root / "Artist" / "Song-2024.mp3"
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"existing file")
            result = execute_organization(catalog, plan, str(destination_root))

            counter_destination = destination_root / "Artist" / "Song-2024 (2).mp3"
            self.assertEqual(result.moved, 1)
            self.assertEqual(destination.read_bytes(), b"existing file")
            self.assertEqual(counter_destination.read_bytes(), b"audio")
            self.assertFalse(source.exists())
            moved = catalog.get_track(str(counter_destination))
            self.assertIsNotNone(moved)
            if moved is None:
                self.fail("Moved file was not found in the catalog.")
            self.assertEqual(moved.metadata.title, "Song")


if __name__ == "__main__":
    unittest.main()
