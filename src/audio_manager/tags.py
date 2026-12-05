import os
import shutil
import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Generator

from mutagen import MutagenError
from mutagen.asf import ASF
from mutagen.id3 import APIC, ID3, POPM, TALB, TCON, TIT2, TPE1, TRCK, TDRC, USLT
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

from audio_manager.models import AudioMetadata


SUPPORTED_EXTENSIONS = {".mp3", ".m4a", ".wma", ".mp4"}
_RATING_EMAIL = "audio-library-manager"
_ASF_SIGNATURE = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"


def _mp4_payload_offset(path: str) -> int | None:
    with open(path, "rb") as audio_file:
        header = audio_file.read(10)
        if len(header) >= 8 and header[4:8] == b"ftyp":
            return 0
        if header[:3] != b"ID3" or len(header) < 10:
            return None
        size = header[6:10]
        if any(value & 0x80 for value in size):
            return None
        offset = (
            10
            + (size[0] << 21)
            + (size[1] << 14)
            + (size[2] << 7)
            + size[3]
        )
        if header[5] & 0x10:
            offset += 10
        audio_file.seek(offset)
        if audio_file.read(8)[4:8] == b"ftyp":
            return offset
    return None


def detect_audio_extension(path: str) -> str | None:
    if _mp4_payload_offset(path) is not None:
        return ".m4a"
    with open(path, "rb") as audio_file:
        if audio_file.read(len(_ASF_SIGNATURE)) == _ASF_SIGNATURE:
            return ".wma"
    try:
        MP3(path)
    except MutagenError:
        return None
    return ".mp3"


@contextmanager
def _mp4_read_path(path: str, offset: int) -> Generator[str, None, None]:
    if offset == 0:
        yield path
        return
    with tempfile.TemporaryDirectory() as temporary:
        clean_path = Path(temporary) / "audio.m4a"
        with open(path, "rb") as source, clean_path.open("wb") as target:
            source.seek(offset)
            shutil.copyfileobj(source, target)
        yield str(clean_path)


def _update_mp4(
    path: str,
    offset: int,
    update: Callable[[str], None],
) -> None:
    if offset == 0:
        update(path)
        return
    destination = Path(path)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{destination.stem}.",
        suffix=".m4a",
        dir=destination.parent,
    )
    os.close(descriptor)
    try:
        with open(path, "rb") as source, open(temporary_path, "wb") as target:
            source.seek(offset)
            shutil.copyfileobj(source, target)
        update(temporary_path)
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _text(value: object) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if value is None:
        return ""
    return str(value).strip()


def _rating_from_byte(value: int) -> int:
    if value <= 0:
        return 0
    if value < 32:
        return 1
    if value < 96:
        return 2
    if value < 160:
        return 3
    if value < 224:
        return 4
    return 5


def _rating_from_asf(value: int) -> int:
    if value <= 0:
        return 0
    return min(5, max(1, round(value / 20)))


def _read_id3(tags: ID3 | None) -> tuple[AudioMetadata, int | None]:
    if tags is None:
        return AudioMetadata(), 0

    def frame_text(frame_id: str) -> str:
        frame = tags.get(frame_id)
        return _text(getattr(frame, "text", ""))

    lyrics_frames = tags.getall("USLT")
    rating_frames = tags.getall("POPM")
    rating = next(
        (
            _rating_from_byte(frame.rating)
            for frame in rating_frames
            if frame.email == _RATING_EMAIL
        ),
        0,
    )
    metadata = AudioMetadata(
        title=frame_text("TIT2"),
        artist=frame_text("TPE1"),
        album=frame_text("TALB"),
        year=frame_text("TDRC"),
        genre=frame_text("TCON"),
        track_number=frame_text("TRCK"),
        lyrics=_text(lyrics_frames[0].text) if lyrics_frames else "",
    )
    return metadata, rating


def _read_mp3(path: str) -> tuple[AudioMetadata, int | None]:
    return _read_id3(MP3(path).tags)


def _read_m4a(path: str, offset: int = 0) -> tuple[AudioMetadata, int | None]:
    with _mp4_read_path(path, offset) as mp4_path:
        tags = MP4(mp4_path).tags or {}
    track = tags.get("trkn", [])
    metadata = AudioMetadata(
        title=_text(tags.get("\xa9nam")),
        artist=_text(tags.get("\xa9ART")),
        album=_text(tags.get("\xa9alb")),
        year=_text(tags.get("\xa9day")),
        genre=_text(tags.get("\xa9gen")),
        track_number=str(track[0][0]) if track and track[0] else "",
        lyrics=_text(tags.get("\xa9lyr")),
    )
    if offset == 0:
        return metadata, None

    id3_tags = ID3(path)
    id3_metadata, _ = _read_id3(id3_tags)
    metadata = AudioMetadata(
        **{
            field: getattr(id3_metadata, field) or getattr(metadata, field)
            for field in AudioMetadata.__dataclass_fields__
        }
    )
    rating_frames = id3_tags.getall("POPM")
    rating = next(
        (
            _rating_from_byte(frame.rating)
            for frame in rating_frames
            if frame.email == _RATING_EMAIL
        ),
        None,
    )
    return metadata, rating


def _asf_value(tags: Any, key: str) -> str:
    values = tags.get(key, [])
    if not values:
        return ""
    return _text(getattr(values[0], "value", values[0]))


def _read_wma(path: str) -> tuple[AudioMetadata, int | None]:
    tags = ASF(path).tags
    if tags is None:
        return AudioMetadata(), 0
    metadata = AudioMetadata(
        title=_asf_value(tags, "Title"),
        artist=_asf_value(tags, "Author"),
        album=_asf_value(tags, "WM/AlbumTitle"),
        year=_asf_value(tags, "WM/Year"),
        genre=_asf_value(tags, "WM/Genre"),
        track_number=_asf_value(tags, "WM/TrackNumber"),
        lyrics=_asf_value(tags, "WM/Lyrics"),
    )
    try:
        rating_value = int(_asf_value(tags, "WM/SharedUserRating"))
    except ValueError:
        rating_value = 0
    return metadata, _rating_from_asf(rating_value)


def read_audio_tags(path: str) -> tuple[AudioMetadata, int | None]:
    suffix = Path(path).suffix.lower()
    mp4_offset = _mp4_payload_offset(path)
    if mp4_offset is not None:
        return _read_m4a(path, mp4_offset)
    if suffix == ".mp3":
        return _read_mp3(path)
    if suffix == ".m4a":
        return _read_m4a(path)
    if suffix == ".wma":
        return _read_wma(path)
    raise ValueError(f"Unsupported audio format: {suffix or '(no extension)'}")


def _image_mime_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise ValueError("Artwork must be a JPEG or PNG image.")


def _decode_asf_picture(data: bytes) -> bytes | None:
    if len(data) < 6:
        return None
    image_size = struct.unpack_from("<I", data, 1)[0]
    offset = 5
    for _ in range(2):
        terminator = next(
            (
                index
                for index in range(offset, len(data) - 1, 2)
                if data[index : index + 2] == b"\x00\x00"
            ),
            -1,
        )
        if terminator < 0:
            return None
        offset = terminator + 2
    image = data[offset : offset + image_size]
    return image if len(image) == image_size else None


def _encode_asf_picture(data: bytes, mime_type: str) -> bytes:
    return (
        b"\x03"
        + struct.pack("<I", len(data))
        + mime_type.encode("utf-16-le")
        + b"\x00\x00"
        + "Cover".encode("utf-16-le")
        + b"\x00\x00"
        + data
    )


def _read_asf_artwork(tags: Any) -> bytes | None:
    if tags is None:
        return None
    pictures = tags.get("WM/Picture", [])
    for picture in pictures:
        value = getattr(picture, "value", picture)
        if isinstance(value, bytes):
            image = _decode_asf_picture(value)
            if image is not None:
                return image
    return None


def read_audio_artwork(path: str) -> bytes | None:
    suffix = Path(path).suffix.lower()
    mp4_offset = _mp4_payload_offset(path)
    if mp4_offset is not None:
        with _mp4_read_path(path, mp4_offset) as mp4_path:
            covers = (MP4(mp4_path).tags or {}).get("covr", [])
            return bytes(covers[0]) if covers else None
    if suffix == ".mp3":
        tags = MP3(path).tags
        if tags is None:
            return None
        frames = tags.getall("APIC")
        return frames[0].data if frames else None
    if suffix == ".m4a":
        covers = (MP4(path).tags or {}).get("covr", [])
        return bytes(covers[0]) if covers else None
    if suffix == ".wma":
        return _read_asf_artwork(ASF(path).tags)
    raise ValueError(f"Unsupported audio format: {suffix or '(no extension)'}")


def _write_mp3_artwork(
    tags: ID3,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    if artwork_data is None and not clear_artwork:
        return
    tags.delall("APIC")
    if artwork_data is not None:
        mime_type = _image_mime_type(artwork_data)
        tags.add(
            APIC(
                encoding=3,
                mime=mime_type,
                type=3,
                desc="Cover",
                data=artwork_data,
            )
        )


def _write_mp4_artwork(
    tags: Any,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    if artwork_data is None and not clear_artwork:
        return
    tags.pop("covr", None)
    if artwork_data is not None:
        mime_type = _image_mime_type(artwork_data)
        image_format = (
            MP4Cover.FORMAT_PNG
            if mime_type == "image/png"
            else MP4Cover.FORMAT_JPEG
        )
        tags["covr"] = [MP4Cover(artwork_data, imageformat=image_format)]


def _write_asf_artwork(
    tags: Any,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    if artwork_data is None and not clear_artwork:
        return
    try:
        del tags["WM/Picture"]
    except KeyError:
        pass
    if artwork_data is not None:
        mime_type = _image_mime_type(artwork_data)
        picture_data = _encode_asf_picture(artwork_data, mime_type)
        tags["WM/Picture"] = [picture_data]


def _replace_id3_text(tags: ID3, frame_id: str, frame_type: type, value: str) -> None:
    tags.delall(frame_id)
    if value:
        tags.add(frame_type(encoding=3, text=value))


def _write_mp3(
    path: str,
    metadata: AudioMetadata,
    rating: int,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    audio = MP3(path)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    if tags is None:
        raise MutagenError("Could not initialize MP3 tags.")
    _replace_id3_text(tags, "TIT2", TIT2, metadata.title)
    _replace_id3_text(tags, "TPE1", TPE1, metadata.artist)
    _replace_id3_text(tags, "TALB", TALB, metadata.album)
    _replace_id3_text(tags, "TDRC", TDRC, metadata.year)
    _replace_id3_text(tags, "TCON", TCON, metadata.genre)
    _replace_id3_text(tags, "TRCK", TRCK, metadata.track_number)
    tags.delall("USLT")
    if metadata.lyrics:
        tags.add(USLT(encoding=3, lang="eng", desc="", text=metadata.lyrics))
    tags.delall(f"POPM:{_RATING_EMAIL}")
    if rating:
        rating_bytes = (0, 1, 64, 128, 196, 255)
        tags.add(POPM(email=_RATING_EMAIL, rating=rating_bytes[rating], count=0))
    _write_mp3_artwork(tags, artwork_data, clear_artwork)
    audio.save()


def _set_mp4_tag(tags: Any, key: str, value: str) -> None:
    if value:
        tags[key] = [value]
    else:
        tags.pop(key, None)


def _write_m4a(
    path: str,
    metadata: AudioMetadata,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    if tags is None:
        raise MutagenError("Could not initialize M4A tags.")
    _set_mp4_tag(tags, "\xa9nam", metadata.title)
    _set_mp4_tag(tags, "\xa9ART", metadata.artist)
    _set_mp4_tag(tags, "\xa9alb", metadata.album)
    _set_mp4_tag(tags, "\xa9day", metadata.year)
    _set_mp4_tag(tags, "\xa9gen", metadata.genre)
    _set_mp4_tag(tags, "\xa9lyr", metadata.lyrics)

    old_track = tags.get("trkn", [])
    if metadata.track_number:
        try:
            track_number = int(metadata.track_number.split("/", 1)[0])
        except ValueError as exc:
            raise ValueError("Track number must be a number or use the number/total format.") from exc
        total = old_track[0][1] if old_track and old_track[0] else 0
        tags["trkn"] = [(track_number, total)]
    else:
        tags.pop("trkn", None)
    _write_mp4_artwork(tags, artwork_data, clear_artwork)
    audio.save()


def _set_asf_tag(tags: Any, key: str, value: str | int) -> None:
    if value == "":
        try:
            del tags[key]
        except KeyError:
            pass
    else:
        tags[key] = value


def _write_wma(
    path: str,
    metadata: AudioMetadata,
    rating: int,
    artwork_data: bytes | None,
    clear_artwork: bool,
) -> None:
    audio = ASF(path)
    tags = audio.tags
    if tags is None:
        raise MutagenError("Could not initialize WMA tags.")
    _set_asf_tag(tags, "Title", metadata.title)
    _set_asf_tag(tags, "Author", metadata.artist)
    _set_asf_tag(tags, "WM/AlbumTitle", metadata.album)
    _set_asf_tag(tags, "WM/Year", metadata.year)
    _set_asf_tag(tags, "WM/Genre", metadata.genre)
    track_number = metadata.track_number.split("/", 1)[0] if metadata.track_number else ""
    if track_number:
        try:
            _set_asf_tag(tags, "WM/TrackNumber", int(track_number))
        except ValueError as exc:
            raise ValueError("Track number must be a number or use the number/total format.") from exc
    else:
        _set_asf_tag(tags, "WM/TrackNumber", "")
    _set_asf_tag(tags, "WM/Lyrics", metadata.lyrics)
    _set_asf_tag(tags, "WM/SharedUserRating", (0, 20, 40, 60, 80, 99)[rating] if rating else "")
    _write_asf_artwork(tags, artwork_data, clear_artwork)
    audio.save()


def write_audio_tags(
    path: str,
    metadata: AudioMetadata,
    rating: int,
    artwork_data: bytes | None = None,
    clear_artwork: bool = False,
) -> None:
    if not 0 <= rating <= 5:
        raise ValueError("Rating must be between 0 and 5.")
    suffix = Path(path).suffix.lower()
    mp4_offset = _mp4_payload_offset(path)
    if mp4_offset is not None:
        _update_mp4(
            path,
            mp4_offset,
            lambda mp4_path: _write_m4a(
                mp4_path,
                metadata,
                artwork_data,
                clear_artwork,
            ),
        )
        return
    if suffix == ".mp3":
        _write_mp3(path, metadata, rating, artwork_data, clear_artwork)
    elif suffix == ".m4a":
        _write_m4a(path, metadata, artwork_data, clear_artwork)
    elif suffix == ".wma":
        _write_wma(path, metadata, rating, artwork_data, clear_artwork)
    else:
        raise ValueError(f"Unsupported audio format: {suffix or '(no extension)'}")


def write_audio_artwork(path: str, artwork_data: bytes | None) -> None:
    if artwork_data is not None:
        _image_mime_type(artwork_data)
    suffix = Path(path).suffix.lower()
    mp4_offset = _mp4_payload_offset(path)
    if mp4_offset is not None:
        def update_mp4(mp4_path: str) -> None:
            audio = MP4(mp4_path)
            if audio.tags is None:
                audio.add_tags()
            tags = audio.tags
            if tags is None:
                raise MutagenError("Could not initialize M4A tags.")
            _write_mp4_artwork(tags, artwork_data, artwork_data is None)
            audio.save()

        _update_mp4(path, mp4_offset, update_mp4)
        return
    if suffix == ".mp3":
        audio = MP3(path)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            raise MutagenError("Could not initialize MP3 tags.")
        _write_mp3_artwork(tags, artwork_data, artwork_data is None)
    elif suffix == ".m4a":
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            raise MutagenError("Could not initialize M4A tags.")
        _write_mp4_artwork(tags, artwork_data, artwork_data is None)
    elif suffix == ".wma":
        audio = ASF(path)
        tags = audio.tags
        if tags is None:
            raise MutagenError("Could not initialize WMA tags.")
        _write_asf_artwork(tags, artwork_data, artwork_data is None)
    else:
        raise ValueError(f"Unsupported audio format: {suffix or '(no extension)'}")
    audio.save()
