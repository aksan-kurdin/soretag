import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs

from audio_manager.fingerprint_lookup import (
    AudioFingerprint,
    build_acoustid_lookup_body,
    find_fpcalc,
    parse_acoustid_results,
    parse_fpcalc_output,
)


class FingerprintLookupTests(unittest.TestCase):
    def test_parse_fpcalc_json(self) -> None:
        fingerprint = parse_fpcalc_output(
            b'{"duration": 215.7, "fingerprint": "encoded-fingerprint"}'
        )
        self.assertEqual(
            fingerprint,
            AudioFingerprint(215, "encoded-fingerprint"),
        )

    def test_rejects_invalid_fpcalc_json_and_short_audio(self) -> None:
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            parse_fpcalc_output(b"not-json")
        with self.assertRaisesRegex(ValueError, "too short"):
            parse_fpcalc_output(b'{"duration": 0.7, "fingerprint": "abc"}')
        with self.assertRaisesRegex(ValueError, "duration and fingerprint"):
            parse_fpcalc_output(b'{"duration": 10, "fingerprint": ""}')

    def test_lookup_body_encodes_fingerprint_and_metadata_options(self) -> None:
        body = build_acoustid_lookup_body(
            AudioFingerprint(123, "fingerprint+with/slashes")
        )
        values = parse_qs(body.decode("ascii"))
        self.assertEqual(values["duration"], ["123"])
        self.assertEqual(values["fingerprint"], ["fingerprint+with/slashes"])
        self.assertEqual(values["format"], ["json"])
        self.assertEqual(
            values["meta"],
            ["recordings releases releasegroups compress"],
        )

    def test_parse_acoustid_matches_with_musicbrainz_metadata(self) -> None:
        candidates = parse_acoustid_results(
            {
                "status": "ok",
                "results": [
                    {
                        "score": 0.83,
                        "recordings": [
                            {
                                "id": "recording-a",
                                "title": "Song",
                                "artists": [
                                    {"name": "Artist A", "joinphrase": " feat. "},
                                    {"name": "Artist B"},
                                ],
                                "releases": [
                                    {
                                        "id": "release-a",
                                        "title": "Album",
                                        "date": "2003-05-01",
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "score": 0.95,
                        "recordings": [
                            {
                                "id": "recording-a",
                                "title": "Song",
                                "artists": [{"name": "Artist A"}],
                            },
                            {
                                "id": "recording-b",
                                "title": "Another Song",
                            },
                        ],
                    },
                ],
            }
        )
        self.assertEqual([candidate.score for candidate in candidates], [95, 95])
        self.assertEqual(candidates[0].recording_id, "recording-a")
        self.assertEqual(candidates[0].metadata.artist, "Artist A")
        self.assertEqual(candidates[0].metadata.album, "Album")
        self.assertEqual(candidates[0].metadata.year, "2003")
        self.assertEqual(candidates[0].release_id, "release-a")
        self.assertEqual(candidates[1].metadata.title, "Another Song")

    def test_duplicate_recordings_keep_the_best_score(self) -> None:
        candidates = parse_acoustid_results(
            {
                "status": "ok",
                "results": [
                    {
                        "score": 0.4,
                        "recordings": [{"id": "same", "title": "Song"}],
                    },
                    {
                        "score": 0.8,
                        "recordings": [{"id": "same", "title": "Song"}],
                    },
                ],
            }
        )
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].score, 80)

    def test_user_key_requirement_is_reported_explicitly(self) -> None:
        with self.assertRaisesRegex(ValueError, "user key"):
            parse_acoustid_results(
                {
                    "status": "error",
                    "error": {
                        "code": 21,
                        "message": "user_key_required",
                    },
                }
            )

    def test_configured_fpcalc_path_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "fpcalc.exe"
            path.touch()
            self.assertEqual(find_fpcalc(str(path)), str(path))
            with self.assertRaises(FileNotFoundError):
                find_fpcalc(str(path.with_name("missing.exe")))


if __name__ == "__main__":
    unittest.main()
