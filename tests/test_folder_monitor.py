import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.folder_monitor import FolderMonitor


class FolderMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QCoreApplication.instance() or QCoreApplication([])

    def test_existing_and_new_stable_audio_files_are_emitted_for_indexing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            watched = base / "watched"
            watched.mkdir()
            existing = watched / "already-there.mp3"
            existing.write_bytes(b"existing")
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_watch_folder(str(watched))
            monitor = FolderMonitor(catalog)
            ready_files: list[str] = []
            monitor.file_ready.connect(ready_files.append)
            monitor.start()

            monitor._check_candidates()
            monitor._check_candidates()
            self.assertEqual(ready_files, [normalize_path(str(existing))])

            new_file = watched / "new-song.mp3"
            new_file.write_bytes(b"new audio")
            monitor._directory_changed(str(watched))
            monitor._check_candidates()
            monitor._check_candidates()

            self.assertEqual(
                ready_files,
                [normalize_path(str(existing)), normalize_path(str(new_file))],
            )
            monitor.timer.stop()
            monitor.watcher.removePaths(monitor.watcher.directories())

    def test_manual_folder_scan_finds_new_files_without_a_watcher_event(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            watched = base / "watched"
            watched.mkdir()
            catalog = Catalog(base / "catalog.sqlite3")
            catalog.add_watch_folder(str(watched))
            monitor = FolderMonitor(catalog)
            monitor.start()

            new_file = watched / "manual-sync.mp3"
            new_file.write_bytes(b"new audio")
            ready_files: list[str] = []
            monitor.file_ready.connect(ready_files.append)
            monitor.scan_folder(str(watched))
            monitor._check_candidates()
            monitor._check_candidates()

            self.assertEqual(ready_files, [normalize_path(str(new_file))])
            monitor.timer.stop()
            monitor.watcher.removePaths(monitor.watcher.directories())


if __name__ == "__main__":
    unittest.main()
