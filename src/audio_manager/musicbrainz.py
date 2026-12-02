from dataclasses import dataclass
from urllib.parse import urlencode

from audio_manager.models import AudioMetadata


_RECORDING_SEARCH_URL = "https://musicbrainz.org/ws/2/recording/"


@dataclass(frozen=True)
class MetadataCandidate:
    recording_id: str
    score: int
    metadata: AudioMetadata
    release_id: str = ""


def build_recording_search_url(title: str, artist: str) -> str:
    title = title.strip()
    artist = artist.strip()
    if not title:
        raise ValueError("Enter a track title to search for metadata.")

    terms = [f"recording:{_quote_term(title)}"]
    if artist:
        terms.append(f"artist:{_quote_term(artist)}")
    query = " AND ".join(terms)
    parameters = urlencode(
        {
            "query": query,
            "fmt": "json",
            "limit": "10",
            "inc": "releases",
        }
    )
    return f"{_RECORDING_SEARCH_URL}?{parameters}"


def parse_recording_results(payload: object) -> list[MetadataCandidate]:
    if not isinstance(payload, dict):
        return []
    recordings = payload.get("recordings")
    if not isinstance(recordings, list):
        return []

    candidates: list[MetadataCandidate] = []
    for recording in recordings:
        if not isinstance(recording, dict):
            continue
        title = _text(recording.get("title"))
        if not title:
            continue
        releases = recording.get("releases", recording.get("release-list", []))
        album = ""
        release_id = ""
        if isinstance(releases, list):
            album = next(
                (
                    release_title
                    for release in releases
                    if isinstance(release, dict)
                    for release_title in [_text(release.get("title"))]
                    if release_title
                ),
                "",
            )
            release_id = next(
                (
                    _text(release.get("id"))
                    for release in releases
                    if isinstance(release, dict) and _text(release.get("id"))
                ),
                "",
            )
        year = _year(recording.get("first-release-date"))
        if not year and isinstance(releases, list):
            year = next(
                (
                    release_year
                    for release in releases
                    if isinstance(release, dict)
                    for release_year in [_year(release.get("date"))]
                    if release_year
                ),
                "",
            )
        score_value = recording.get("score", 0)
        try:
            score = (
                int(score_value)
                if isinstance(score_value, (int, float, str))
                else 0
            )
        except (TypeError, ValueError):
            score = 0
        candidates.append(
            MetadataCandidate(
                recording_id=_text(recording.get("id")),
                score=score,
                release_id=release_id,
                metadata=AudioMetadata(
                    title=title,
                    artist=_artist_name(recording.get("artist-credit")),
                    album=album,
                    year=year,
                    genre=_top_tag(recording.get("tags")),
                ),
            )
        )
    return candidates


def _quote_term(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _year(value: object) -> str:
    text = _text(value)
    year = text[:4]
    return year if len(year) == 4 and year.isdigit() else ""


def _artist_name(credits: object) -> str:
    if not isinstance(credits, list):
        return ""
    parts: list[str] = []
    for credit in credits:
        if isinstance(credit, str):
            parts.append(credit)
        elif isinstance(credit, dict):
            name = _text(credit.get("name"))
            artist = credit.get("artist")
            if not name and isinstance(artist, dict):
                name = _text(artist.get("name"))
            parts.append(name)
            joinphrase = credit.get("joinphrase")
            parts.append(joinphrase if isinstance(joinphrase, str) else "")
    return "".join(parts).strip()


def _top_tag(tags: object) -> str:
    if not isinstance(tags, list):
        return ""
    named_tags = [
        tag for tag in tags if isinstance(tag, dict) and _text(tag.get("name"))
    ]

    def count(tag: dict[str, object]) -> int:
        value = tag.get("count", 0)
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if not isinstance(value, str):
            return 0
        try:
            return int(value)
        except ValueError:
            return 0

    if not named_tags:
        return ""
    return _text(max(named_tags, key=count).get("name"))
