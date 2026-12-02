import os
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from mutagen import MutagenError

from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.tags import write_audio_tags
from audio_manager.text_case import DEFAULT_PROTECTED_TERMS, proper_text


_TOKEN_PATTERN = re.compile(r"<([a-z_]+)>", re.IGNORECASE)
_FIELD_ALIASES = {
    "artist": "artist",
    "title": "title",
    "album": "album",
    "year": "year",
    "tahun": "year",
    "genre": "genre",
    "track": "track_number",
    "track_number": "track_number",
}
@dataclass(frozen=True)
class FilenameTagPreview:
    track: AudioTrack
    metadata: AudioMetadata | None
    matched: bool
    message: str = ""


@dataclass(frozen=True)
class FilenameTagApplyResult:
    updated: int
    failed: tuple[str, ...] = ()


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    cleaned = pattern.strip()
    if not cleaned:
        raise ValueError("Filename pattern is required.")
    if "/" in cleaned or "\\" in cleaned:
        raise ValueError("The pattern applies to filenames, not folder names.")

    pieces: list[str] = []
    fields: set[str] = set()
    cursor = 0
    for match in _TOKEN_PATTERN.finditer(cleaned):
        pieces.append(re.escape(cleaned[cursor : match.start()]))
        token = match.group(1).lower()
        if token == "void":
            pieces.append(".+?")
            cursor = match.end()
            continue
        field = _FIELD_ALIASES.get(token)
        if field is None:
            raise ValueError(f"Unknown placeholder: <{match.group(1)}>")
        if field in fields:
            raise ValueError(f"Placeholder <{token}> is used more than once.")
        fields.add(field)
        pieces.append(f"(?P<{field}>.+?)")
        cursor = match.end()

    pieces.append(re.escape(cleaned[cursor:]))
    if not fields:
        raise ValueError("The pattern must contain at least one tag placeholder.")
    if "<" in cleaned or ">" in cleaned:
        remainder = _TOKEN_PATTERN.sub("", cleaned)
        if "<" in remainder or ">" in remainder:
            raise ValueError("Invalid placeholder format.")

    return re.compile("^" + "".join(pieces) + "$", re.IGNORECASE)


def preview_filename_tags(
    tracks: list[AudioTrack],
    pattern: str,
    protected_terms: Sequence[str] = DEFAULT_PROTECTED_TERMS,
) -> list[FilenameTagPreview]:
    compiled = _compile_pattern(pattern)
    previews: list[FilenameTagPreview] = []
    directory_names: dict[Path, dict[str, str]] = {}
    for track in tracks:
        path = Path(track.path)
        if not path.is_file():
            previews.append(
                FilenameTagPreview(
                    track=track,
                    metadata=None,
                    matched=False,
                    message="File not found.",
                )
            )
            continue
        if path.parent not in directory_names:
            try:
                with os.scandir(path.parent) as entries:
                    directory_names[path.parent] = {
                        entry.name.casefold(): entry.name for entry in entries
                    }
            except OSError as exc:
                previews.append(
                    FilenameTagPreview(
                        track=track,
                        metadata=None,
                        matched=False,
                        message=f"Could not read the file's folder: {exc}",
                    )
                )
                continue
        actual_name = directory_names[path.parent].get(path.name.casefold())
        if actual_name is None:
            previews.append(
                FilenameTagPreview(
                    track=track,
                    metadata=None,
                    matched=False,
                    message="File not found.",
                )
            )
            continue

        match = compiled.fullmatch(Path(actual_name).stem)
        if not match:
            previews.append(
                FilenameTagPreview(
                    track=track,
                    metadata=None,
                    matched=False,
                    message="Filename does not match the pattern.",
                )
            )
            continue

        updates = {
            field: proper_text(value.strip(), protected_terms)
            for field, value in match.groupdict().items()
        }
        if any(not value for value in updates.values()):
            previews.append(
                FilenameTagPreview(
                    track=track,
                    metadata=None,
                    matched=False,
                    message="A filename component is empty.",
                )
            )
            continue

        previews.append(
            FilenameTagPreview(
                track=track,
                metadata=replace(track.metadata, **updates),
                matched=True,
            )
        )
    return previews


def apply_filename_tag_previews(
    catalog: Catalog,
    previews: list[FilenameTagPreview],
) -> FilenameTagApplyResult:
    updated = 0
    failed: list[str] = []
    for preview in previews:
        if not preview.matched or preview.metadata is None:
            continue

        path = preview.track.path
        try:
            current = catalog.get_track(path)
            if current is None or current.missing:
                raise ValueError("The file is no longer available in the catalog.")
            write_audio_tags(path, preview.metadata, current.rating)
            catalog.update_track(path, preview.metadata, current.rating)
            updated += 1
        except (OSError, MutagenError, sqlite3.Error, ValueError) as exc:
            failed.append(f"{path}: {exc}")

    return FilenameTagApplyResult(updated=updated, failed=tuple(failed))
