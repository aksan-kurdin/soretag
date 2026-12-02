import unittest
from urllib.parse import parse_qs, urlsplit

from audio_manager.musicbrainz import (
    build_recording_search_url,
    parse_recording_results,
)


class MusicBrainzTests(unittest.TestCase):
    def test_search_url_encodes_title_and_optional_artist(self) -> None:
        url = build_recording_search_url('Song "Live" & More', "Artist")
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(
            query["query"],
            ['recording:"Song \\"Live\\" & More" AND artist:"Artist"'],
        )
        self.assertEqual(query["fmt"], ["json"])
        self.assertEqual(query["limit"], ["10"])
        self.assertEqual(query["inc"], ["releases"])

    def test_search_url_requires_a_title(self) -> None:
        with self.assertRaises(ValueError):
            build_recording_search_url("  ", "Artist")

    def test_parses_recording_and_release_metadata(self) -> None:
        results = parse_recording_results(
            {
                "recordings": [
                    {
                        "id": "recording-id",
                        "score": 98,
                        "title": "Song",
                        "artist-credit": [
                            {"name": "Artist A", "joinphrase": " feat. "},
                            {"name": "Artist B"},
                        ],
                        "first-release-date": "2004-05-06",
                        "releases": [
                            {
                                "id": "110ec58a-a0f2-4ac4-8393-c866d813b8d1",
                                "title": "Album",
                            }
                        ],
                        "tags": [
                            {"name": "pop", "count": 2},
                            {"name": "rock", "count": 8},
                        ],
                    }
                ]
            }
        )
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.recording_id, "recording-id")
        self.assertEqual(result.score, 98)
        self.assertEqual(result.metadata.title, "Song")
        self.assertEqual(result.metadata.artist, "Artist A feat. Artist B")
        self.assertEqual(result.metadata.album, "Album")
        self.assertEqual(
            result.release_id,
            "110ec58a-a0f2-4ac4-8393-c866d813b8d1",
        )
        self.assertEqual(result.metadata.year, "2004")
        self.assertEqual(result.metadata.genre, "rock")

    def test_ignores_malformed_recordings(self) -> None:
        self.assertEqual(
            parse_recording_results({"recordings": [None, {}, {"title": ""}]}),
            [],
        )
        self.assertEqual(parse_recording_results({"recordings": "invalid"}), [])


if __name__ == "__main__":
    unittest.main()
