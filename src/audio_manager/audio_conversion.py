import os
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe
from mutagen import MutagenError
from mutagen.mp3 import MP3
from PySide6.QtCore import QThread, Signal

from audio_manager.catalog import Catalog
from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.tags import (
    detect_audio_extension,
    read_audio_artwork,
    write_audio_tags,
)


@dataclass(frozen=True)
class ConversionSummary:
    converted: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()


def convert_audio_to_mp3(
    source: str,
    destination: str,
    metadata: AudioMetadata,
    rating: int,
    artwork_data: bytes | None,
) -> Path:
    source_path = Path(source)
    destination_path = Path(destination)
    if not source_path.is_file():
        raise FileNotFoundError(f"Source file not found: {source_path}")
    if not destination_path.parent.is_dir():
        raise FileNotFoundError(
            f"Output folder does not exist: {destination_path.parent}"
        )
    if destination_path.suffix.lower() != ".mp3":
        raise ValueError("The output filename must have an .mp3 extension.")
    if destination_path.exists():
        raise FileExistsError(f"Output file already exists: {destination_path}")
    if not 0 <= rating <= 5:
        raise ValueError("Rating must be between 0 and 5.")
    source_extension = detect_audio_extension(str(source_path))
    if source_extension not in {".m4a", ".wma"}:
        raise ValueError(f"Only M4A or WMA audio can be converted: {source_path}")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination_path.stem}_",
        suffix=".mp3",
        dir=destination_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        result = subprocess.run(
            [
                get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-y",
                "-i",
                str(source_path),
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-codec:a",
                "libmp3lame",
                "-q:a",
                "2",
                "-id3v2_version",
                "3",
                str(temporary_path),
            ],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if result.returncode:
            detail = result.stderr.strip()
            raise RuntimeError(detail or "FFmpeg could not convert the audio.")
        if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty MP3 file.")
        audio = MP3(str(temporary_path))
        if audio.info.length <= 0:
            raise RuntimeError("FFmpeg produced an invalid MP3 file.")

        write_audio_tags(
            str(temporary_path),
            metadata,
            rating,
            artwork_data=artwork_data,
        )
        os.rename(temporary_path, destination_path)
        return destination_path
    finally:
        temporary_path.unlink(missing_ok=True)


class ConvertToMp3Worker(QThread):
    progress = Signal(int, int, str)
    completed = Signal(object)

    def __init__(self, catalog: Catalog, tracks: list[AudioTrack]) -> None:
        super().__init__()
        self.catalog = catalog
        self.tracks = tracks

    def run(self) -> None:
        converted: list[str] = []
        failed: list[str] = []
        for index, track in enumerate(self.tracks, start=1):
            self.progress.emit(index - 1, len(self.tracks), Path(track.path).name)
            source = Path(track.path)
            destination = source.with_suffix(".mp3")
            try:
                artwork_data = read_audio_artwork(track.path)
                output = convert_audio_to_mp3(
                    track.path,
                    str(destination),
                    track.metadata,
                    track.rating,
                    artwork_data,
                )
                converted.append(str(output))
                root_path = self.catalog.root_path_for_track(track.path)
                indexed = self.catalog.index_audio_file(
                    str(output),
                    root_path=root_path,
                )
                if indexed is None:
                    failed.append(
                        f"{output}: converted, but could not be added to the catalog."
                    )
            except (
                MutagenError,
                OSError,
                RuntimeError,
                sqlite3.Error,
                ValueError,
            ) as exc:
                failed.append(f"{track.path}: {exc}")
            self.progress.emit(index, len(self.tracks), Path(track.path).name)
        self.completed.emit(
            ConversionSummary(converted=tuple(converted), failed=tuple(failed))
        )
