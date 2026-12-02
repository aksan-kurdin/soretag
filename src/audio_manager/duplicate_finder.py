import hashlib
import re
import sqlite3
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Callable

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.models import AudioTrack


@dataclass(frozen=True)
class DuplicateMatch:
    path_a: str
    path_b: str
    signature_a: str
    signature_b: str
    category: str
    reason: str


@dataclass(frozen=True)
class DuplicateScanResult:
    matches: tuple[DuplicateMatch, ...]
    errors: tuple[str, ...]


def scan_duplicate_matches(
    catalog: Catalog,
    tracks: list[AudioTrack],
    progress: Callable[[int, int], None] | None = None,
) -> DuplicateScanResult:
    hashes: dict[str, str] = {}
    signatures: dict[str, str] = {}
    errors: list[str] = []
    tracks_by_path = {
        normalize_path(track.path): track
        for track in tracks
        if not track.missing
    }

    for index, track in enumerate(tracks_by_path.values(), start=1):
        path = track.path
        try:
            stat = Path(path).stat()
            fallback_signature = f"stat:{stat.st_size}:{stat.st_mtime_ns}"
            signatures[path] = fallback_signature
            cached = catalog.cached_file_hash(
                path,
                stat.st_size,
                stat.st_mtime_ns,
            )
            digest = cached or _hash_file(path, stat.st_size, stat.st_mtime_ns)
            if cached is None:
                catalog.cache_file_hash(
                    path,
                    stat.st_size,
                    stat.st_mtime_ns,
                    digest,
                )
            hashes[path] = digest
            signatures[path] = digest
        except (OSError, sqlite3.Error, ValueError) as exc:
            errors.append(f"{path}: {exc}")
        if progress:
            progress(index, len(tracks_by_path))

    pair_reasons: dict[tuple[str, str], set[str]] = defaultdict(set)
    paths_by_hash: dict[str, list[str]] = defaultdict(list)
    for path, digest in hashes.items():
        paths_by_hash[digest].append(path)
    for paths in paths_by_hash.values():
        if len(paths) > 1:
            for path_a, path_b in combinations(sorted(paths), 2):
                pair_reasons[(path_a, path_b)].add("exact")

    metadata_groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    filename_groups: dict[str, list[str]] = defaultdict(list)
    for path, track in tracks_by_path.items():
        artist = _normalize_text(track.metadata.artist)
        title = _normalize_text(track.metadata.title)
        if artist and title:
            metadata_groups[(artist, title)].append(path)
        filename_key = _filename_key(path)
        if filename_key:
            filename_groups[filename_key].append(path)

    for paths in metadata_groups.values():
        if len(paths) > 1:
            for path_a, path_b in combinations(sorted(paths), 2):
                pair_reasons[(path_a, path_b)].add("tags")
    for paths in filename_groups.values():
        if len(paths) > 1:
            for path_a, path_b in combinations(sorted(paths), 2):
                pair_reasons[(path_a, path_b)].add("filename")

    matches: list[DuplicateMatch] = []
    for (path_a, path_b), reasons in pair_reasons.items():
        signature_a = signatures.get(path_a)
        signature_b = signatures.get(path_b)
        if signature_a is None or signature_b is None:
            continue
        if catalog.duplicate_pair_is_ignored(
            path_a,
            signature_a,
            path_b,
            signature_b,
        ):
            continue
        if "exact" in reasons:
            category = "Exact file copy"
            reason = "The SHA-256 file hashes are identical."
        else:
            category = "Possible match"
            matching_reasons = []
            if "tags" in reasons:
                matching_reasons.append("artist and title tags match")
            if "filename" in reasons:
                matching_reasons.append("filenames match after copy suffix normalization")
            reason = "Possible match: " + " and ".join(matching_reasons) + "."
        matches.append(
            DuplicateMatch(
                path_a,
                path_b,
                signature_a,
                signature_b,
                category,
                reason,
            )
        )

    matches.sort(
        key=lambda match: (
            match.category != "Exact file copy",
            match.path_a.casefold(),
            match.path_b.casefold(),
        )
    )
    return DuplicateScanResult(tuple(matches), tuple(errors))


def _hash_file(path: str, expected_size: int, expected_modified_ns: int) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as audio_file:
        for chunk in iter(lambda: audio_file.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = Path(path).stat()
    if stat.st_size != expected_size or stat.st_mtime_ns != expected_modified_ns:
        raise ValueError("The file changed while it was being scanned.")
    return digest.hexdigest()


def _normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    characters = (
        character if character.isalnum() else " "
        for character in decomposed
        if not unicodedata.combining(character)
    )
    return " ".join("".join(characters).split())


def _filename_key(path: str) -> str:
    stem = Path(path).stem
    stem = re.sub(r"\s*\(\d+\)$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s+copy(?:\s+\d+)?$", "", stem, flags=re.IGNORECASE)
    normalized = _normalize_text(stem)
    if len(normalized) < 8 or len(normalized.split()) < 2:
        return ""
    return normalized
