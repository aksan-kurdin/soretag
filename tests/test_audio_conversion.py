import subprocess
import tempfile
import unittest
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

from audio_manager.audio_conversion import convert_audio_to_mp3
from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata
from audio_manager.tags import read_audio_artwork, read_audio_tags


class AudioConversionTests(unittest.TestCase):
    def _create_m4a(self, path: Path) -> None:
        subprocess.run(
            [
                get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-f",
                "mp4",
                str(path),
            ],
            capture_output=True,
            check=True,
        )

    def test_conversion_keeps_source_and_writes_mp3_tags_and_artwork(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "song.m4a"
            destination = folder / "song.mp3"
            self._create_m4a(source)
            catalog = Catalog(folder / "catalog.sqlite3")
            catalog.add_root(str(folder))
            source_track = catalog.index_audio_file(str(source))
            self.assertIsNotNone(source_track)
            metadata = AudioMetadata(
                title="Song",
                artist="Artist",
                album="Album",
                year="2026",
                genre="Pop",
                track_number="3",
                lyrics="Lyrics",
            )
            artwork = b"\xff\xd8\xfftest artwork"

            output = convert_audio_to_mp3(
                str(source),
                str(destination),
                metadata,
                4,
                artwork,
            )

            self.assertEqual(output, destination)
            self.assertTrue(source.is_file())
            self.assertTrue(destination.is_file())
            saved_metadata, rating = read_audio_tags(str(destination))
            self.assertEqual(saved_metadata, metadata)
            self.assertEqual(rating, 4)
            self.assertEqual(read_audio_artwork(str(destination)), artwork)
            root_path = catalog.root_path_for_track(str(source))
            indexed = catalog.index_audio_file(
                str(destination),
                root_path=root_path,
            )
            self.assertIsNotNone(indexed)
            if indexed is not None:
                self.assertEqual(indexed.metadata, metadata)
                self.assertEqual(indexed.rating, 4)
            playback = subprocess.run(
                [
                    get_ffmpeg_exe(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(destination),
                    "-map",
                    "0:a:0",
                    "-f",
                    "null",
                    "NUL",
                ],
                capture_output=True,
                check=False,
            )
            self.assertEqual(playback.returncode, 0, playback.stderr.decode())

    def test_conversion_does_not_overwrite_existing_mp3(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "song.m4a"
            destination = folder / "song.mp3"
            self._create_m4a(source)
            destination.write_bytes(b"existing output")

            with self.assertRaises(FileExistsError):
                convert_audio_to_mp3(
                    str(source),
                    str(destination),
                    AudioMetadata(),
                    0,
                    None,
                )

            self.assertEqual(destination.read_bytes(), b"existing output")


if __name__ == "__main__":
    unittest.main()
