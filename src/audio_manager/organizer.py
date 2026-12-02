import os
import re
import shutil
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.models import AudioTrack
from audio_manager.text_case import DEFAULT_PROTECTED_TERMS, proper_text


_TOKEN_PATTERN = re.compile(r"<([a-z_]+)>", re.IGNORECASE)
_SUPPORTED_TOKENS = {
    "artist",
    "title",
    "album",
    "year",
    "tahun",
    "genre",
    "track",
    "track_number",
    "ext",
}
_INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


@dataclass(frozen=True)
class OrganizationItem:
    source: str
    destination: str
    status: str
    message: str = ""


@dataclass(frozen=True)
class OrganizationResult:
    moved: int
    unchanged: int
    failed: tuple[str, ...] = ()


def _sanitize_component(value: str) -> str:
    cleaned = _INVALID_WINDOWS_CHARS.sub("_", value).rstrip(" .")
    if not cleaned:
        return "_"
    base_name = cleaned.split(".", 1)[0].upper()
    if base_name in _RESERVED_WINDOWS_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def _render_component(
    component: str,
    track: AudioTrack,
    protected_terms: Sequence[str],
) -> str:
    metadata = track.metadata
    values = {
        "artist": proper_text(metadata.artist, protected_terms),
        "title": proper_text(metadata.title, protected_terms),
        "album": metadata.album,
        "year": metadata.year,
        "tahun": metadata.year,
        "genre": metadata.genre,
        "track": metadata.track_number,
        "track_number": metadata.track_number,
        "ext": Path(track.path).suffix.lstrip("."),
    }
    matches = list(_TOKEN_PATTERN.finditer(component))
    for match in matches:
        token = match.group(1).lower()
        if token not in _SUPPORTED_TOKENS:
            raise ValueError(f"Unknown placeholder: <{match.group(1)}>")
        if not values[token]:
            raise ValueError(f"Tag {token} is empty.")

    rendered = _TOKEN_PATTERN.sub(lambda match: values[match.group(1).lower()], component)
    if "<" in rendered or ">" in rendered:
        raise ValueError("Invalid placeholder format.")
    return _sanitize_component(rendered)


def _template_parts(template: str) -> list[str]:
    cleaned = template.strip()
    if not cleaned:
        raise ValueError("The destination template is required.")
    if cleaned.startswith(("\\", "/")) or re.match(r"^[A-Za-z]:", cleaned):
        raise ValueError("The template must be a relative path under the destination folder.")
    parts = [part for part in re.split(r"[\\/]+", cleaned) if part]
    if not parts or any(part in {".", ".."} for part in parts):
        raise ValueError("The destination template contains an unsafe folder component.")
    return parts


def _unique_destination(
    desired: Path,
    source: str,
    reserved: set[str],
) -> tuple[Path, bool]:
    normalized_source = normalize_path(source)
    candidate = desired
    counter = 2
    while True:
        normalized_candidate = normalize_path(str(candidate))
        if normalized_candidate == normalized_source:
            return candidate, True
        if normalized_candidate not in reserved and not candidate.exists():
            reserved.add(normalized_candidate)
            return candidate, False
        candidate = desired.with_name(f"{desired.stem} ({counter}){desired.suffix}")
        counter += 1


def build_organization_plan(
    tracks: list[AudioTrack],
    destination_root: str,
    template: str,
    protected_terms: Sequence[str] = DEFAULT_PROTECTED_TERMS,
) -> list[OrganizationItem]:
    root = Path(destination_root).expanduser()
    if not root.is_dir():
        raise ValueError("Choose an existing destination folder.")
    root = root.resolve()
    parts = _template_parts(template)
    reserved: set[str] = set()
    plan: list[OrganizationItem] = []

    for track in tracks:
        try:
            if track.missing or not Path(track.path).is_file():
                raise ValueError("Source file not found.")
            rendered_parts = [
                _render_component(part, track, protected_terms)
                for part in parts
            ]
            desired = root.joinpath(*rendered_parts)
            resolved = desired.resolve()
            common = os.path.commonpath((str(root), str(resolved)))
            if normalize_path(common) != normalize_path(str(root)):
                raise ValueError("The resulting path is outside the destination folder.")
            if desired.suffix.lower() != Path(track.path).suffix.lower():
                raise ValueError("The template cannot change the extension without converting the audio.")
            destination, unchanged = _unique_destination(desired, track.path, reserved)
            plan.append(
                OrganizationItem(
                    source=track.path,
                    destination=str(destination),
                    status="Unchanged" if unchanged else "Ready",
                )
            )
        except (OSError, ValueError) as exc:
            plan.append(
                OrganizationItem(
                    source=track.path,
                    destination="",
                    status="Needs review",
                    message=str(exc),
                )
            )
    return plan


def execute_organization(
    catalog: Catalog,
    plan: list[OrganizationItem],
    destination_root: str,
) -> OrganizationResult:
    moved = unchanged = 0
    failed: list[str] = []
    root = Path(destination_root).expanduser().resolve()

    for item in plan:
        if item.status == "Unchanged":
            unchanged += 1
            continue
        if item.status != "Ready":
            continue

        source = Path(item.source)
        destination = Path(item.destination)
        try:
            if not source.is_file():
                raise FileNotFoundError(f"Source file not found: {source}")
            original_destination = destination
            counter = 2
            while destination.exists() or catalog.get_track(str(destination)) is not None:
                destination = original_destination.with_name(
                    f"{original_destination.stem} ({counter}){original_destination.suffix}"
                )
                counter += 1
            destination.parent.mkdir(parents=True, exist_ok=True)
            resolved_root = root.resolve()
            resolved_destination = destination.resolve()
            common = os.path.commonpath((str(resolved_root), str(resolved_destination)))
            if normalize_path(common) != normalize_path(str(resolved_root)):
                raise ValueError("The destination path changed to a location outside the destination folder.")
            shutil.move(str(source), str(destination))
            catalog.record_moved_track(str(source), str(destination), str(root))
            moved += 1
        except (OSError, shutil.Error, sqlite3.Error, ValueError) as exc:
            if destination.exists() and not source.exists():
                try:
                    source.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(destination), str(source))
                except (OSError, shutil.Error) as rollback_error:
                    failed.append(
                        f"{item.source}: catalog update failed ({exc}); "
                        f"restoring the source also failed ({rollback_error})"
                    )
                    continue
            failed.append(f"{item.source}: {exc}")

    return OrganizationResult(moved=moved, unchanged=unchanged, failed=tuple(failed))
