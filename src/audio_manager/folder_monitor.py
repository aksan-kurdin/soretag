import os
from pathlib import Path

from PySide6.QtCore import QObject, QFileSystemWatcher, QTimer, Signal

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.tags import SUPPORTED_EXTENSIONS


class FolderMonitor(QObject):
    file_ready = Signal(str)
    error = Signal(str)

    def __init__(self, catalog: Catalog, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._directory_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._check_candidates)
        self.root_paths: set[str] = set()
        self.directories: dict[str, str] = {}
        self.known_paths: dict[str, tuple[int, int]] = {}
        self.candidates: dict[str, tuple[int, int, int]] = {}
        self._poll_count = 0

    def start(self) -> None:
        for root in self.catalog.watch_folders():
            self.root_paths.add(root)
            self._register_tree(root)
        self.timer.start()

    def add_folder(self, path: str) -> str:
        root = self.catalog.add_watch_folder(path)
        if root not in self.root_paths:
            self.root_paths.add(root)
            self._register_tree(root)
        return root

    def scan_folder(self, path: str) -> None:
        root = normalize_path(path)
        if root not in self.root_paths:
            raise ValueError("This folder is not being watched.")
        if not Path(root).is_dir():
            raise ValueError("Watched folder not found or is not a folder.")
        self._register_tree(root)

    def remove_folder(self, path: str) -> None:
        root = normalize_path(path)
        self.catalog.remove_watch_folder(root)
        self.root_paths.discard(root)

        remaining_directories: dict[str, str] = {}
        for key, actual_path in self.directories.items():
            if any(Catalog._is_path_within(key, other) for other in self.root_paths):
                remaining_directories[key] = actual_path
        removed = [
            actual_path
            for key, actual_path in self.directories.items()
            if key not in remaining_directories
        ]
        if removed:
            self.watcher.removePaths(removed)
        self.directories = remaining_directories
        self.known_paths = {
            candidate: stat
            for candidate, stat in self.known_paths.items()
            if any(Catalog._is_path_within(candidate, other) for other in self.root_paths)
        }
        self.candidates = {
            candidate: value
            for candidate, value in self.candidates.items()
            if any(Catalog._is_path_within(candidate, other) for other in self.root_paths)
        }

    def watch_folders(self) -> list[str]:
        return self.catalog.watch_folders()

    def _register_tree(self, root: str) -> None:
        def on_error(error: OSError) -> None:
            self.error.emit(f"Could not read watched folder {error.filename or root}: {error}")

        for current, _, filenames in os.walk(root, onerror=on_error):
            self._add_directory(current)
            for filename in filenames:
                if Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                path = normalize_path(os.path.join(current, filename))
                self._observe_file(path)

    def _add_directory(self, path: str) -> None:
        key = normalize_path(path)
        if key in self.directories:
            return
        if self.watcher.addPath(path):
            self.directories[key] = path
        else:
            self.error.emit(f"Could not watch folder: {path}")

    def _directory_changed(self, path: str) -> None:
        key = normalize_path(path)
        if not Path(path).is_dir():
            actual = self.directories.pop(key, None)
            if actual:
                self.watcher.removePath(actual)
            self.known_paths = {
                candidate: stat
                for candidate, stat in self.known_paths.items()
                if not Catalog._is_path_within(candidate, key)
            }
            self.candidates = {
                candidate: value
                for candidate, value in self.candidates.items()
                if not Catalog._is_path_within(candidate, key)
            }
            return
        try:
            present_files: set[str] = set()
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        child = normalize_path(entry.path)
                        if child not in self.directories:
                            self._register_tree(entry.path)
                    elif (
                        entry.is_file(follow_symlinks=False)
                        and Path(entry.name).suffix.lower() in SUPPORTED_EXTENSIONS
                    ):
                        file_path = normalize_path(entry.path)
                        present_files.add(file_path)
                        self._observe_file(file_path)
            self.known_paths = {
                candidate: stat
                for candidate, stat in self.known_paths.items()
                if normalize_path(os.path.dirname(candidate)) != key
                or candidate in present_files
            }
        except OSError as exc:
            self.error.emit(f"Could not check watched folder {path}: {exc}")

    def _observe_file(self, path: str) -> None:
        key = normalize_path(path)
        try:
            stat = os.stat(key)
        except OSError:
            return
        if stat.st_size <= 0:
            return
        known = self.known_paths.get(key)
        if known == (stat.st_size, stat.st_mtime_ns) or key in self.candidates:
            return
        self.candidates[key] = (stat.st_size, stat.st_mtime_ns, 1)

    def _check_candidates(self) -> None:
        self._poll_count += 1
        if self._poll_count % 30 == 0:
            for root in tuple(self.root_paths):
                self._register_tree(root)

        for path, (last_size, last_modified, stable_count) in tuple(self.candidates.items()):
            try:
                stat = os.stat(path)
            except OSError:
                self.candidates.pop(path, None)
                continue
            if stat.st_size <= 0:
                self.candidates[path] = (stat.st_size, stat.st_mtime_ns, 1)
                continue
            if stat.st_size == last_size and stat.st_mtime_ns == last_modified:
                stable_count += 1
            else:
                stable_count = 1
            if stable_count < 3:
                self.candidates[path] = (stat.st_size, stat.st_mtime_ns, stable_count)
                continue

            self.candidates.pop(path, None)
            self.known_paths[path] = (stat.st_size, stat.st_mtime_ns)
            self.file_ready.emit(path)
