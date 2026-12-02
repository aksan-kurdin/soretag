from dataclasses import dataclass


@dataclass(frozen=True)
class AudioMetadata:
    title: str = ""
    artist: str = ""
    album: str = ""
    year: str = ""
    genre: str = ""
    track_number: str = ""
    lyrics: str = ""


@dataclass(frozen=True)
class AudioTrack:
    path: str
    metadata: AudioMetadata
    rating: int
    file_size: int
    modified_ns: int
    missing: bool = False
    scan_error: str = ""


@dataclass(frozen=True)
class SyncSummary:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    missing: int = 0
    errors: tuple[str, ...] = ()
