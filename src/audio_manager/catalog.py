import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Generator

from mutagen import MutagenError

from audio_manager.models import AudioMetadata, AudioTrack, SyncSummary
from audio_manager.tags import SUPPORTED_EXTENSIONS, read_audio_tags


def normalize_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


class Catalog:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS roots (
                    path TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS tracks (
                    path TEXT PRIMARY KEY,
                    root_path TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    artist TEXT NOT NULL DEFAULT '',
                    album TEXT NOT NULL DEFAULT '',
                    year TEXT NOT NULL DEFAULT '',
                    genre TEXT NOT NULL DEFAULT '',
                    track_number TEXT NOT NULL DEFAULT '',
                    lyrics TEXT NOT NULL DEFAULT '',
                    rating INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
                    file_size INTEGER NOT NULL,
                    modified_ns INTEGER NOT NULL,
                    missing INTEGER NOT NULL DEFAULT 0,
                    scan_error TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS tracks_artist_title
                    ON tracks(artist COLLATE NOCASE, title COLLATE NOCASE);
                CREATE INDEX IF NOT EXISTS tracks_root_path
                    ON tracks(root_path);
                CREATE TABLE IF NOT EXISTS watch_folders (
                    path TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS duplicate_hashes (
                    path TEXT PRIMARY KEY,
                    file_size INTEGER NOT NULL,
                    modified_ns INTEGER NOT NULL,
                    sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ignored_duplicate_pairs (
                    path_a TEXT NOT NULL,
                    path_b TEXT NOT NULL,
                    signature_a TEXT NOT NULL,
                    signature_b TEXT NOT NULL,
                    PRIMARY KEY (path_a, path_b)
                );
                """
            )
            connection.execute("DROP TABLE IF EXISTS review_queue")

    def add_root(self, path: str) -> str:
        root = normalize_path(path)
        if not Path(root).is_dir():
            raise ValueError("Source folder not found or is not a folder.")
        with self._connection() as connection:
            connection.execute("INSERT OR IGNORE INTO roots(path) VALUES (?)", (root,))
        return root

    def roots(self) -> list[str]:
        with self._connection() as connection:
            rows = connection.execute("SELECT path FROM roots ORDER BY path").fetchall()
        return [row["path"] for row in rows]

    def reset_database(self) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM tracks")

    def add_watch_folder(self, path: str) -> str:
        folder = normalize_path(path)
        if not Path(folder).is_dir():
            raise ValueError("Watched folder not found or is not a folder.")
        with self._connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO watch_folders(path) VALUES (?)",
                (folder,),
            )
        return folder

    def remove_watch_folder(self, path: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM watch_folders WHERE path = ?",
                (normalize_path(path),),
            )

    def watch_folders(self) -> list[str]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT path FROM watch_folders ORDER BY path"
            ).fetchall()
        return [row["path"] for row in rows]

    def cached_file_hash(
        self,
        path: str,
        file_size: int,
        modified_ns: int,
    ) -> str | None:
        normalized = normalize_path(path)
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT sha256 FROM duplicate_hashes
                WHERE path = ? AND file_size = ? AND modified_ns = ?
                """,
                (normalized, file_size, modified_ns),
            ).fetchone()
        return row["sha256"] if row else None

    def cache_file_hash(
        self,
        path: str,
        file_size: int,
        modified_ns: int,
        sha256: str,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO duplicate_hashes(path, file_size, modified_ns, sha256)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    file_size = excluded.file_size,
                    modified_ns = excluded.modified_ns,
                    sha256 = excluded.sha256
                """,
                (normalize_path(path), file_size, modified_ns, sha256),
            )

    def duplicate_pair_is_ignored(
        self,
        path_a: str,
        signature_a: str,
        path_b: str,
        signature_b: str,
    ) -> bool:
        pair = self._ordered_duplicate_pair(
            path_a,
            signature_a,
            path_b,
            signature_b,
        )
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM ignored_duplicate_pairs
                WHERE path_a = ? AND path_b = ?
                    AND signature_a = ? AND signature_b = ?
                """,
                pair,
            ).fetchone()
        return row is not None

    def ignore_duplicate_pair(
        self,
        path_a: str,
        signature_a: str,
        path_b: str,
        signature_b: str,
    ) -> None:
        pair = self._ordered_duplicate_pair(
            path_a,
            signature_a,
            path_b,
            signature_b,
        )
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO ignored_duplicate_pairs(
                    path_a, path_b, signature_a, signature_b
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(path_a, path_b) DO UPDATE SET
                    signature_a = excluded.signature_a,
                    signature_b = excluded.signature_b
                """,
                pair,
            )

    @staticmethod
    def _ordered_duplicate_pair(
        path_a: str,
        signature_a: str,
        path_b: str,
        signature_b: str,
    ) -> tuple[str, str, str, str]:
        normalized_a = normalize_path(path_a)
        normalized_b = normalize_path(path_b)
        if normalized_a <= normalized_b:
            return normalized_a, normalized_b, signature_a, signature_b
        return normalized_b, normalized_a, signature_b, signature_a

    @staticmethod
    def _clear_duplicate_state(
        connection: sqlite3.Connection,
        path: str,
    ) -> None:
        connection.execute("DELETE FROM duplicate_hashes WHERE path = ?", (path,))
        connection.execute(
            """
            DELETE FROM ignored_duplicate_pairs
            WHERE path_a = ? OR path_b = ?
            """,
            (path, path),
        )

    def get_track(self, path: str) -> AudioTrack | None:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM tracks WHERE path = ?", (normalize_path(path),)).fetchone()
        return self._track_from_row(row) if row else None

    def root_path_for_track(self, path: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT root_path FROM tracks WHERE path = ?",
                (normalize_path(path),),
            ).fetchone()
        return row["root_path"] if row else None

    def mark_missing(self, path: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE tracks SET missing = 1 WHERE path = ?",
                (normalize_path(path),),
            )
        return cursor.rowcount > 0

    def remove_track(self, path: str) -> bool:
        normalized = normalize_path(path)
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM tracks WHERE path = ?",
                (normalized,),
            )
            self._clear_duplicate_state(connection, normalized)
        return cursor.rowcount > 0

    def index_audio_file(
        self,
        path: str,
        root_path: str | None = None,
    ) -> AudioTrack | None:
        normalized = normalize_path(path)
        if root_path is not None:
            root = normalize_path(root_path)
            if not self._is_path_within(normalized, root):
                return None
        else:
            matching_roots = [
                root
                for root in [*self.roots(), *self.watch_folders()]
                if self._is_path_within(normalized, root)
            ]
            if not matching_roots:
                return None
            root = max(matching_roots, key=len)
        stat = os.stat(normalized)
        metadata, embedded_rating = read_audio_tags(normalized)
        old_track = self.get_track(normalized)
        rating = (
            embedded_rating
            if embedded_rating is not None
            else old_track.rating if old_track else 0
        )
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO tracks (
                    path, root_path, title, artist, album, year, genre,
                    track_number, lyrics, rating, file_size, modified_ns,
                    missing, scan_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '')
                ON CONFLICT(path) DO UPDATE SET
                    root_path = excluded.root_path,
                    title = excluded.title,
                    artist = excluded.artist,
                    album = excluded.album,
                    year = excluded.year,
                    genre = excluded.genre,
                    track_number = excluded.track_number,
                    lyrics = excluded.lyrics,
                    rating = excluded.rating,
                    file_size = excluded.file_size,
                    modified_ns = excluded.modified_ns,
                    missing = 0,
                    scan_error = ''
                """,
                (
                    normalized,
                    root,
                    metadata.title,
                    metadata.artist,
                    metadata.album,
                    metadata.year,
                    metadata.genre,
                    metadata.track_number,
                    metadata.lyrics,
                    rating,
                    stat.st_size,
                    stat.st_mtime_ns,
                ),
            )
        return self.get_track(normalized)

    def list_tracks(
        self,
        query: str = "",
        folder_path: str | None = None,
        include_subfolders: bool = True,
    ) -> list[AudioTrack]:
        conditions = ["missing = 0"]
        parameters: list[object] = []
        if query.strip():
            conditions.append(
                "instr(lower(title || ' ' || artist), lower(?)) > 0"
            )
            parameters.append(query.strip().casefold())
        if folder_path:
            folder = normalize_path(folder_path)
            prefix = folder if folder.endswith(os.sep) else folder + os.sep
            conditions.append("substr(path, 1, ?) = ?")
            parameters.extend((len(prefix), prefix))
            if not include_subfolders:
                conditions.append("instr(substr(path, ?), ?) = 0")
                parameters.extend((len(prefix) + 1, os.sep))

        where_clause = " AND ".join(conditions)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM tracks
                WHERE {where_clause}
                ORDER BY artist COLLATE NOCASE, title COLLATE NOCASE, path COLLATE NOCASE
                """,
                parameters,
            ).fetchall()
        return [self._track_from_row(row) for row in rows]

    def update_track(self, path: str, metadata: AudioMetadata, rating: int) -> AudioTrack:
        normalized = normalize_path(path)
        stat = os.stat(normalized)
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE tracks
                SET title = ?, artist = ?, album = ?, year = ?, genre = ?,
                    track_number = ?, lyrics = ?, rating = ?, file_size = ?,
                    modified_ns = ?, missing = 0, scan_error = ''
                WHERE path = ?
                """,
                (
                    metadata.title,
                    metadata.artist,
                    metadata.album,
                    metadata.year,
                    metadata.genre,
                    metadata.track_number,
                    metadata.lyrics,
                    rating,
                    stat.st_size,
                    stat.st_mtime_ns,
                    normalized,
                ),
            )
        track = self.get_track(normalized)
        if track is None:
            raise ValueError("Track not found in the catalog. Run Check / Sync first.")
        return track

    def record_moved_track(self, source: str, destination: str, root_path: str) -> None:
        old_path = normalize_path(source)
        new_path = normalize_path(destination)
        normalized_root = normalize_path(root_path)
        stat = os.stat(new_path)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM tracks WHERE path = ?",
                (old_path,),
            ).fetchone()
            if row is None:
                raise ValueError("The moved file could not be found in the catalog.")
            self._clear_duplicate_state(connection, old_path)
            self._clear_duplicate_state(connection, new_path)
            connection.execute(
                "INSERT OR IGNORE INTO roots(path) VALUES (?)",
                (normalized_root,),
            )
            connection.execute(
                """
                UPDATE tracks
                SET path = ?, root_path = ?, file_size = ?, modified_ns = ?,
                    missing = 0, scan_error = ''
                WHERE path = ?
                """,
                (new_path, normalized_root, stat.st_size, stat.st_mtime_ns, old_path),
            )

    def rename_track(self, source: str, destination: str) -> AudioTrack:
        old_path = normalize_path(source)
        new_path = normalize_path(destination)
        stat = os.stat(new_path)
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE tracks
                SET path = ?, file_size = ?, modified_ns = ?, missing = 0, scan_error = ''
                WHERE path = ?
                """,
                (new_path, stat.st_size, stat.st_mtime_ns, old_path),
            )
            if cursor.rowcount == 0:
                raise ValueError("Track not found in the catalog.")
            self._clear_duplicate_state(connection, old_path)
            self._clear_duplicate_state(connection, new_path)
        track = self.get_track(new_path)
        if track is None:
            raise ValueError("The renamed track could not be found in the catalog.")
        return track

    def synchronize(
        self,
        root_paths: list[str] | None = None,
        progress: Callable[[str, int, int], None] | None = None,
    ) -> SyncSummary:
        roots = [
            normalize_path(root)
            for root in (root_paths if root_paths is not None else self.roots())
        ]
        added = updated = unchanged = missing_count = 0
        errors: list[str] = []
        claimed_paths: set[str] = set()
        files_since_commit = 0
        discovered_files: list[tuple[str, list[str], bool]] = []
        discovered_count = 0

        for root in roots:
            if not Path(root).is_dir():
                errors.append(f"Source folder is unavailable: {root}")
                discovered_files.append((root, [], False))
                continue

            root_complete = True
            paths: list[str] = []

            def on_walk_error(error: OSError) -> None:
                nonlocal root_complete
                root_complete = False
                errors.append(
                    f"Could not read folder: {error.filename or root} ({error})"
                )

            for current, _, filenames in os.walk(root, onerror=on_walk_error):
                for filename in filenames:
                    if Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
                        continue
                    path = normalize_path(os.path.join(current, filename))
                    if path in claimed_paths:
                        continue
                    claimed_paths.add(path)
                    paths.append(path)
                    discovered_count += 1
                    if progress and discovered_count % 25 == 0:
                        progress("discovering", discovered_count, 0)
            discovered_files.append((root, paths, root_complete))

        if progress:
            progress("discovering", discovered_count, 0)
            progress("indexing", 0, discovered_count)

        with self._connection() as connection:
            processed_count = 0
            for root, paths, root_complete in discovered_files:
                root_seen: set[str] = set()
                for path in paths:
                    try:
                        stat = os.stat(path)
                    except OSError as exc:
                        root_complete = False
                        errors.append(f"Could not read file: {path} ({exc})")
                        processed_count += 1
                        if progress and (
                            processed_count % 25 == 0
                            or processed_count == discovered_count
                        ):
                            progress("indexing", processed_count, discovered_count)
                        continue

                    root_seen.add(path)
                    files_since_commit += 1
                    old = connection.execute(
                        "SELECT file_size, modified_ns, missing, rating FROM tracks WHERE path = ?",
                        (path,),
                    ).fetchone()

                    if (
                        old
                        and old["file_size"] == stat.st_size
                        and old["modified_ns"] == stat.st_mtime_ns
                        and not old["missing"]
                    ):
                        unchanged += 1
                    else:
                        try:
                            metadata, embedded_rating = read_audio_tags(path)
                            if embedded_rating is not None:
                                rating = embedded_rating
                            elif old:
                                rating = old["rating"]
                            else:
                                rating = 0
                            scan_error = ""
                        except (OSError, MutagenError, ValueError) as exc:
                            metadata = AudioMetadata()
                            rating = old["rating"] if old else 0
                            scan_error = str(exc)
                            errors.append(f"Could not read tags: {path} ({exc})")

                        if scan_error and old:
                            connection.execute(
                                """
                                UPDATE tracks
                                SET file_size = ?, modified_ns = ?, missing = 0, scan_error = ?
                                WHERE path = ?
                                """,
                                (stat.st_size, stat.st_mtime_ns, scan_error, path),
                            )
                        else:
                            connection.execute(
                                """
                                INSERT INTO tracks (
                                    path, root_path, title, artist, album, year, genre,
                                    track_number, lyrics, rating, file_size, modified_ns,
                                    missing, scan_error
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                                ON CONFLICT(path) DO UPDATE SET
                                    root_path = excluded.root_path,
                                    title = excluded.title,
                                    artist = excluded.artist,
                                    album = excluded.album,
                                    year = excluded.year,
                                    genre = excluded.genre,
                                    track_number = excluded.track_number,
                                    lyrics = excluded.lyrics,
                                    rating = excluded.rating,
                                    file_size = excluded.file_size,
                                    modified_ns = excluded.modified_ns,
                                    missing = 0,
                                    scan_error = excluded.scan_error
                                """,
                                (
                                    path,
                                    root,
                                    metadata.title,
                                    metadata.artist,
                                    metadata.album,
                                    metadata.year,
                                    metadata.genre,
                                    metadata.track_number,
                                    metadata.lyrics,
                                    rating,
                                    stat.st_size,
                                    stat.st_mtime_ns,
                                    scan_error,
                                ),
                            )

                        if old:
                            updated += 1
                        else:
                            added += 1

                    processed_count += 1
                    if progress and (
                        processed_count % 25 == 0
                        or processed_count == discovered_count
                    ):
                        progress("indexing", processed_count, discovered_count)
                    if files_since_commit >= 500:
                        connection.commit()
                        files_since_commit = 0

                if root_complete:
                    old_paths = connection.execute(
                        "SELECT path FROM tracks WHERE root_path = ? AND missing = 0",
                        (root,),
                    ).fetchall()
                    missing_paths = [row["path"] for row in old_paths if row["path"] not in root_seen]
                    if missing_paths:
                        connection.executemany(
                            "UPDATE tracks SET missing = 1 WHERE path = ?",
                            [(path,) for path in missing_paths],
                        )
                        missing_count += len(missing_paths)
                connection.commit()

        return SyncSummary(added, updated, unchanged, missing_count, tuple(errors))

    @staticmethod
    def _is_path_within(path: str, root: str) -> bool:
        try:
            common = os.path.commonpath((path, root))
        except ValueError:
            return False
        return normalize_path(common) == normalize_path(root)

    @staticmethod
    def _track_from_row(row: sqlite3.Row) -> AudioTrack:
        return AudioTrack(
            path=row["path"],
            metadata=AudioMetadata(
                title=row["title"],
                artist=row["artist"],
                album=row["album"],
                year=row["year"],
                genre=row["genre"],
                track_number=row["track_number"],
                lyrics=row["lyrics"],
            ),
            rating=row["rating"],
            file_size=row["file_size"],
            modified_ns=row["modified_ns"],
            missing=bool(row["missing"]),
            scan_error=row["scan_error"],
        )
