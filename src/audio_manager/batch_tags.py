import re
import sqlite3
from dataclasses import dataclass, replace

from mutagen import MutagenError

from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.tags import write_audio_tags


@dataclass(frozen=True)
class BatchTagPlanItem:
    path: str
    fields: dict[str, str]
    rating: int | None
    clear_artwork: bool = False


@dataclass(frozen=True)
class BatchTagResult:
    updated: int
    failed: tuple[str, ...] = ()


def build_batch_tag_plan(
    tracks: list[AudioTrack],
    fields: dict[str, str],
    rating: int | None,
    clear_artwork: bool = False,
) -> list[BatchTagPlanItem]:
    valid_fields = set(AudioMetadata.__dataclass_fields__) - {"lyrics"}
    valid_fields.add("lyrics")
    unknown_fields = set(fields) - valid_fields
    if unknown_fields:
        raise ValueError(f"Unknown tag fields: {', '.join(sorted(unknown_fields))}")
    if not fields and rating is None:
        raise ValueError("Select at least one tag field or rating to change.")
    if rating is not None and not 0 <= rating <= 5:
        raise ValueError("Rating must be between 0 and 5.")
    track_number = fields.get("track_number", "")
    if track_number and not re.fullmatch(r"\d+(?:/\d+)?", track_number.strip()):
        raise ValueError("Track number must be a number or use the number/total format.")

    return [
        BatchTagPlanItem(
            path=track.path,
            fields=dict(fields),
            rating=rating,
            clear_artwork=clear_artwork,
        )
        for track in tracks
        if not track.missing
    ]


def apply_batch_tag_plan(
    catalog: Catalog,
    plan: list[BatchTagPlanItem],
) -> BatchTagResult:
    updated = 0
    failed: list[str] = []
    for item in plan:
        try:
            current = catalog.get_track(item.path)
            if current is None or current.missing:
                raise ValueError("The file is no longer available in the catalog.")
            metadata = replace(current.metadata, **item.fields)
            rating = current.rating if item.rating is None else item.rating
            if item.clear_artwork:
                write_audio_tags(
                    item.path,
                    metadata,
                    rating,
                    clear_artwork=True,
                )
            else:
                write_audio_tags(item.path, metadata, rating)
            catalog.update_track(item.path, metadata, rating)
            updated += 1
        except (OSError, MutagenError, sqlite3.Error, ValueError) as exc:
            failed.append(f"{item.path}: {exc}")

    return BatchTagResult(updated=updated, failed=tuple(failed))
