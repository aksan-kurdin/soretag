import subprocess
import tempfile
import unittest
from pathlib import Path

from mutagen.asf import ASFTags
from mutagen.id3 import ID3, POPM, TIT2, TPE1
from mutagen.mp4 import MP4, MP4Cover

from audio_manager.models import AudioMetadata
from audio_manager.tags import (
    _decode_asf_picture,
    _encode_asf_picture,
    _image_mime_type,
    _read_asf_artwork,
    _write_asf_artwork,
    _write_mp3_artwork,
    _write_mp4_artwork,
    detect_audio_extension,
    read_audio_tags,
    write_audio_tags,
)
from imageio_ffmpeg import get_ffmpeg_exe


class ArtworkTagTests(unittest.TestCase):
    PNG_DATA = b"\x89PNG\r\n\x1a\nartwork"
    JPEG_DATA = b"\xff\xd8\xffartwork"

    def test_detects_jpeg_and_png_and_rejects_other_data(self) -> None:
        self.assertEqual(_image_mime_type(self.PNG_DATA), "image/png")
        self.assertEqual(_image_mime_type(self.JPEG_DATA), "image/jpeg")
        with self.assertRaises(ValueError):
            _image_mime_type(b"not an image")

    def test_mp3_artwork_is_written_and_removed(self) -> None:
        tags = ID3()

        _write_mp3_artwork(tags, self.JPEG_DATA, False)
        frames = tags.getall("APIC")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].data, self.JPEG_DATA)
        self.assertEqual(frames[0].mime, "image/jpeg")

        _write_mp3_artwork(tags, None, True)
        self.assertEqual(tags.getall("APIC"), [])

    def test_m4a_artwork_is_written_and_removed(self) -> None:
        tags: dict[str, object] = {}

        _write_mp4_artwork(tags, self.PNG_DATA, False)
        self.assertIsInstance(tags["covr"][0], MP4Cover)
        self.assertEqual(bytes(tags["covr"][0]), self.PNG_DATA)
        _write_mp4_artwork(tags, None, True)
        self.assertNotIn("covr", tags)

    def test_wma_picture_payload_round_trips_and_can_be_removed(self) -> None:
        encoded = _encode_asf_picture(self.PNG_DATA, "image/png")
        self.assertEqual(_decode_asf_picture(encoded), self.PNG_DATA)
        tags = ASFTags()

        _write_asf_artwork(tags, self.PNG_DATA, False)
        self.assertEqual(_read_asf_artwork(tags), self.PNG_DATA)
        _write_asf_artwork(tags, None, True)
        self.assertIsNone(_read_asf_artwork(tags))

    def test_malformed_wma_picture_is_ignored(self) -> None:
        self.assertIsNone(_decode_asf_picture(b"bad"))
        self.assertIsNone(_read_asf_artwork({"WM/Picture": [b"bad"]}))


class Mp4ContentDetectionTests(unittest.TestCase):
    def _create_mp4_audio(self, path: Path) -> None:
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
            check=True,
            capture_output=True,
        )

    def _decode_exit_code(self, path: Path) -> int:
        result = subprocess.run(
            [
                get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(path),
                "-f",
                "null",
                "NUL",
            ],
            capture_output=True,
            check=False,
        )
        return result.returncode

    def test_mp4_content_with_mp3_extension_is_tagged_without_id3_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "song.mp3"
            self._create_mp4_audio(path)
            self.assertEqual(detect_audio_extension(str(path)), ".m4a")

            write_audio_tags(
                str(path),
                AudioMetadata(title="Song", artist="Artist"),
                3,
            )

            self.assertNotEqual(path.read_bytes()[:3], b"ID3")
            self.assertEqual(MP4(str(path)).tags["\xa9nam"], ["Song"])
            self.assertEqual(self._decode_exit_code(path), 0)

    def test_id3_prefixed_mp4_is_read_and_repaired_as_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            path = folder / "ai cover - selamat tinggal.mp3"
            id3_path = folder / "tags.id3"
            self._create_mp4_audio(path)

            tags = ID3()
            tags.add(TIT2(encoding=3, text="Selamat Tinggal"))
            tags.add(TPE1(encoding=3, text="AI Cover"))
            tags.add(POPM(email="audio-library-manager", rating=196, count=0))
            tags.save(str(id3_path))
            path.write_bytes(id3_path.read_bytes() + path.read_bytes())
            self.assertNotEqual(self._decode_exit_code(path), 0)

            metadata, rating = read_audio_tags(str(path))
            self.assertEqual(metadata.title, "Selamat Tinggal")
            self.assertEqual(metadata.artist, "AI Cover")
            self.assertEqual(rating, 4)

            write_audio_tags(
                str(path),
                AudioMetadata(title="Selamat Tinggal", artist="AI Cover"),
                4,
            )

            self.assertNotEqual(path.read_bytes()[:3], b"ID3")
            self.assertEqual(self._decode_exit_code(path), 0)
            self.assertEqual(
                MP4(str(path)).tags["\xa9nam"],
                ["Selamat Tinggal"],
            )


if __name__ == "__main__":
    unittest.main()
