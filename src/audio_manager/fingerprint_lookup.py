import json
import math
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlencode

from audio_manager.models import AudioMetadata
from audio_manager.musicbrainz import MetadataCandidate


@dataclass(frozen=True)
class AudioFingerprint:
    duration: int
    value: str


def find_fpcalc(configured_path: str) -> str:
    if configured_path:
        path = Path(configured_path).expanduser()
        if path.is_file():
            return str(path)
        raise FileNotFoundError(f"fpcalc.exe was not found at {path}.")
    executable = shutil.which("fpcalc.exe") or shutil.which("fpcalc")
    if executable:
        return executable
    raise FileNotFoundError(
        "fpcalc.exe was not found. Set its location in Tools > Preferences."
    )


def parse_fpcalc_output(output: bytes) -> AudioFingerprint:
    try:
        payload = json.loads(output.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("fpcalc returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise ValueError("fpcalc returned an unexpected response.")

    duration_value = payload.get("duration")
    fingerprint = payload.get("fingerprint")
    if (
        isinstance(duration_value, bool)
        or not isinstance(duration_value, (int, float))
        or not isinstance(fingerprint, str)
        or not fingerprint.strip()
    ):
        raise ValueError("fpcalc did not return a duration and fingerprint.")
    try:
        duration_value = float(duration_value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("fpcalc returned an invalid duration.") from exc
    if not math.isfinite(duration_value):
        raise ValueError("fpcalc returned an invalid duration.")
    duration = int(duration_value)
    if duration < 1:
        raise ValueError("The audio file is too short to identify.")
    return AudioFingerprint(duration, fingerprint.strip())


def build_acoustid_lookup_body(fingerprint: AudioFingerprint) -> bytes:
    return urlencode(
        {
            "duration": str(fingerprint.duration),
            "fingerprint": fingerprint.value,
            "format": "json",
            "meta": "recordings releases releasegroups compress",
        }
    ).encode("ascii")


def parse_acoustid_results(payload: object) -> list[MetadataCandidate]:
    if not isinstance(payload, dict):
        raise ValueError("AcoustID returned an unexpected response.")

    if payload.get("status") != "ok":
        error = payload.get("error")
        code = ""
        message = ""
        if isinstance(error, dict):
            code = str(error.get("code", ""))
            message = _text(error.get("message"))
        if code == "21" or "user_key_required" in message.casefold():
            raise ValueError(
                "AcoustID now requires a user key. Add it in Tools > Preferences."
            )
        raise ValueError(message or "AcoustID could not complete the lookup.")

    results = payload.get("results")
    if not isinstance(results, list):
        return []

    candidates: dict[str, MetadataCandidate] = {}
    for result in results:
        if not isinstance(result, dict):
            continue
        score = _score(result.get("score"))
        recordings = result.get("recordings")
        if not isinstance(recordings, list):
            continue
        for recording in recordings:
            if not isinstance(recording, dict):
                continue
            recording_id = _text(recording.get("id"))
            title = _text(recording.get("title"))
            if not recording_id or not title:
                continue
            release_id, album, year = _release_metadata(recording)
            candidate = MetadataCandidate(
                recording_id=recording_id,
                score=score,
                release_id=release_id,
                metadata=AudioMetadata(
                    title=title,
                    artist=_artist_name(recording.get("artists")),
                    album=album,
                    year=year,
                ),
            )
            previous = candidates.get(recording_id)
            if previous is None:
                candidates[recording_id] = candidate
            else:
                preferred = (
                    candidate if candidate.score > previous.score else previous
                )
                fallback = previous if preferred is candidate else candidate
                metadata = AudioMetadata(
                    title=preferred.metadata.title or fallback.metadata.title,
                    artist=preferred.metadata.artist or fallback.metadata.artist,
                    album=preferred.metadata.album or fallback.metadata.album,
                    year=preferred.metadata.year or fallback.metadata.year,
                    genre=preferred.metadata.genre or fallback.metadata.genre,
                    track_number=(
                        preferred.metadata.track_number
                        or fallback.metadata.track_number
                    ),
                    lyrics=preferred.metadata.lyrics or fallback.metadata.lyrics,
                )
                candidates[recording_id] = replace(
                    preferred,
                    metadata=metadata,
                    release_id=preferred.release_id or fallback.release_id,
                )
    return sorted(
        candidates.values(),
        key=lambda candidate: candidate.score,
        reverse=True,
    )


def _score(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        score = float(value)
    except (OverflowError, ValueError):
        return 0
    if not math.isfinite(score):
        return 0
    return max(0, min(100, round(score * 100)))


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _artist_name(artists: object) -> str:
    if not isinstance(artists, list):
        return ""
    parts: list[str] = []
    for artist in artists:
        if not isinstance(artist, dict):
            continue
        parts.append(_text(artist.get("name")))
        joinphrase = artist.get("joinphrase")
        if isinstance(joinphrase, str):
            parts.append(joinphrase)
    return "".join(parts).strip()


def _release_metadata(recording: dict[str, object]) -> tuple[str, str, str]:
    releases = recording.get("releases")
    if isinstance(releases, list):
        for release in releases:
            if not isinstance(release, dict):
                continue
            release_id = _text(release.get("id"))
            title = _text(release.get("title"))
            if release_id and title:
                return release_id, title, _year(release.get("date"))

    releasegroups = recording.get("releasegroups")
    if isinstance(releasegroups, list):
        for releasegroup in releasegroups:
            if not isinstance(releasegroup, dict):
                continue
            title = _text(releasegroup.get("title"))
            if title:
                return "", title, _year(releasegroup.get("firstreleasedate"))
    return "", "", _year(recording.get("first-release-date"))


def _year(value: object) -> str:
    text = _text(value)
    year = text[:4]
    return year if len(year) == 4 and year.isdigit() else ""
