import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cmp_to_key
from pathlib import Path
from urllib.parse import quote

from mutagen import MutagenError
from PySide6.QtCore import (
    QAbstractTableModel,
    QAbstractItemModel,
    QDir,
    QModelIndex,
    QPersistentModelIndex,
    QItemSelectionModel,
    QSize,
    QSettings,
    Qt,
    QThread,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QKeySequence,
    QMouseEvent,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFileSystemModel,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QInputDialog,
    QMenu,
    QPushButton,
    QProgressDialog,
    QSlider,
    QSplitter,
    QTableView,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QHeaderView,
    QAbstractItemView,
    QGroupBox,
    QStatusBar,
    QTreeView,
    QStyle,
    QToolBar,
    QToolButton,
    QSizePolicy,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)
from PySide6.QtCore import QStandardPaths

from audio_manager.catalog import Catalog, normalize_path
from audio_manager.about_dialog import AboutDialog
from audio_manager.batch_tags import (
    BatchTagPlanItem,
    BatchTagResult,
    build_batch_tag_plan,
)
from audio_manager.batch_tags_dialog import BatchTagWorker
from audio_manager.duplicate_dialog import DuplicateFinderDialog
from audio_manager.audio_conversion import (
    ConversionSummary,
    ConvertToMp3Worker,
)
from audio_manager.equalizer_dialog import (
    EqualizerDialog,
    load_custom_equalizer_presets,
    validate_equalizer_gains,
)
from audio_manager.ffmpeg_player import (
    EQUALIZER_PRESETS,
    FFmpegAudioPlayer,
    PlaybackState,
)
from audio_manager.interaction_preferences import (
    ADVANCE_AFTER_SAVE_KEY,
    SHOW_CONFIRMATIONS_KEY,
    SHOW_SUCCESS_DIALOGS_KEY,
    ask_question,
    ask_warning,
    show_success_dialog,
)
from audio_manager.text_case import DEFAULT_PROTECTED_TERMS, proper_text
from audio_manager.filename_tags_dialog import FilenameTagsDialog
from audio_manager.folder_monitor import FolderMonitor
from audio_manager.metadata_lookup_dialog import MetadataLookupDialog
from audio_manager.musicbrainz import MetadataCandidate
from audio_manager.mp3_cutter_dialog import MP3CutterDialog
from audio_manager.models import AudioMetadata, AudioTrack, SyncSummary
from audio_manager.organizer_dialog import OrganizerDialog
from audio_manager.rating_ui import format_rating, populate_rating_combo
from audio_manager.preferences_dialog import PreferencesDialog
from audio_manager.proper_case_dialog import ProperCasePreviewDialog
from audio_manager.table_styles import (
    apply_audio_table_style,
    audio_extension_text_color,
)
from audio_manager.tags import (
    detect_audio_extension,
    read_audio_artwork,
    write_audio_artwork,
    write_audio_tags,
)


APPLICATION_TITLE = "SORETAG [Sora Elong Tagging]"


class TrackTableModel(QAbstractTableModel):
    editRequested = Signal(str, int, object)

    HEADERS = (
        "Title",
        "Artist",
        "Album",
        "Year",
        "Genre",
        "Track",
        "Rating",
        "File Type",
        "File Name",
        "Location",
    )
    def __init__(self) -> None:
        super().__init__()
        self.tracks: list[AudioTrack] = []
        self.sort_keys: list[tuple[int, bool]] = []

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),
    ) -> int:
        return 0 if parent.isValid() else len(self.tracks)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),
    ) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self.tracks):
            return None
        track = self.tracks[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return track.path
        if role == Qt.ItemDataRole.ForegroundRole:
            if index.column() == 6:
                return QColor(Qt.GlobalColor.black)
            return audio_extension_text_color(track.path)
        if role == Qt.ItemDataRole.EditRole:
            values = (
                track.metadata.title,
                track.metadata.artist,
                track.metadata.album,
                track.metadata.year,
                track.metadata.genre,
                track.metadata.track_number,
                track.rating,
                None,
                Path(track.path).stem,
                str(Path(track.path).parent),
            )
            return values[index.column()]
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        values = (
            track.metadata.title,
            track.metadata.artist,
            track.metadata.album,
            track.metadata.year,
            track.metadata.genre,
            track.metadata.track_number,
            format_rating(track.rating),
            Path(track.path).suffix.lstrip(".").upper(),
            Path(track.path).name,
            str(Path(track.path).parent),
        )
        return values[index.column()]

    def flags(
        self,
        index: QModelIndex | QPersistentModelIndex,
    ) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.isValid() and index.column() in {0, 1, 2, 3, 4, 5, 6, 8}:
            return flags | Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if (
            role != Qt.ItemDataRole.EditRole
            or not index.isValid()
            or not 0 <= index.row() < len(self.tracks)
            or index.column() not in {0, 1, 2, 3, 4, 5, 6, 8}
        ):
            return False
        track = self.tracks[index.row()]
        self.editRequested.emit(track.path, index.column(), value)
        return True

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            if not 0 <= section < len(self.HEADERS):
                return None
            for priority, (column, ascending) in enumerate(self.sort_keys, start=1):
                if column == section:
                    arrow = "↑" if ascending else "↓"
                    return f"{self.HEADERS[section]} {arrow}{priority}"
            return self.HEADERS[section]
        return None

    def set_tracks(self, tracks: list[AudioTrack]) -> None:
        self.beginResetModel()
        self.tracks = list(tracks)
        self._apply_sort()
        self.endResetModel()

    def sort_by_column(self, column: int, control_pressed: bool) -> None:
        if not 0 <= column < len(self.HEADERS):
            return
        if control_pressed:
            existing = next(
                (index for index, (key, _) in enumerate(self.sort_keys) if key == column),
                None,
            )
            if existing is None:
                self.sort_keys.append((column, True))
            else:
                key, ascending = self.sort_keys[existing]
                self.sort_keys[existing] = (key, not ascending)
        elif len(self.sort_keys) == 1 and self.sort_keys[0][0] == column:
            key, ascending = self.sort_keys[0]
            self.sort_keys[0] = (key, not ascending)
        else:
            self.sort_keys = [(column, True)]

        self.beginResetModel()
        self._apply_sort()
        self.endResetModel()
        self.headerDataChanged.emit(
            Qt.Orientation.Horizontal,
            0,
            len(self.HEADERS) - 1,
        )

    @staticmethod
    def _sort_value(track: AudioTrack, column: int) -> str:
        values = (
            track.metadata.title.casefold(),
            track.metadata.artist.casefold(),
            track.metadata.album.casefold(),
            track.metadata.year.casefold(),
            track.metadata.genre.casefold(),
            track.metadata.track_number.casefold(),
            f"{track.rating:02d}",
            Path(track.path).suffix.casefold(),
            Path(track.path).name.casefold(),
            str(Path(track.path).parent).casefold(),
        )
        return values[column]

    def _apply_sort(self) -> None:
        if not self.sort_keys:
            return

        def compare(left: AudioTrack, right: AudioTrack) -> int:
            for column, ascending in self.sort_keys:
                left_value = self._sort_value(left, column)
                right_value = self._sort_value(right, column)
                result = (left_value > right_value) - (left_value < right_value)
                if result:
                    return result if ascending else -result
            left_path = left.path.casefold()
            right_path = right.path.casefold()
            return (left_path > right_path) - (left_path < right_path)

        self.tracks.sort(key=cmp_to_key(compare))


class MultiSortHeader(QHeaderView):
    sortRequested = Signal(int, bool)

    def __init__(
        self,
        orientation: Qt.Orientation,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(orientation, parent)
        self._control_pressed = False
        self.sectionClicked.connect(self._section_clicked)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._control_pressed = bool(
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        )
        super().mousePressEvent(event)

    def _section_clicked(self, section: int) -> None:
        self.sortRequested.emit(section, self._control_pressed)


class RatingDelegate(QStyledItemDelegate):
    def createEditor(
        self,
        parent: QWidget,
        _option: QStyleOptionViewItem,
        _index: QModelIndex | QPersistentModelIndex,
    ) -> QWidget:
        del _option, _index
        editor = QComboBox(parent)
        populate_rating_combo(editor)
        return editor

    def setEditorData(
        self,
        editor: QWidget,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findData(index.data(Qt.ItemDataRole.EditRole)))

    def setModelData(
        self,
        editor: QWidget,
        model: QAbstractItemModel,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentData(), Qt.ItemDataRole.EditRole)


class SyncWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(str, int, int)

    def __init__(self, catalog: Catalog, root_path: str) -> None:
        super().__init__()
        self.catalog = catalog
        self.root_path = root_path

    def run(self) -> None:
        try:
            summary = self.catalog.synchronize(
                root_paths=[self.root_path],
                progress=self.progress.emit,
            )
            self.completed.emit(summary)
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.failed.emit(str(exc))


@dataclass(frozen=True)
class WatchIndexResult:
    indexed: int
    errors: tuple[str, ...]


class WatchIndexWorker(QThread):
    completed = Signal(object)

    def __init__(self, catalog: Catalog, paths: list[str]) -> None:
        super().__init__()
        self.catalog = catalog
        self.paths = paths

    def run(self) -> None:
        indexed = 0
        errors: list[str] = []
        for path in self.paths:
            try:
                stat = Path(path).stat()
                existing = self.catalog.get_track(path)
                if (
                    existing is not None
                    and not existing.missing
                    and existing.file_size == stat.st_size
                    and existing.modified_ns == stat.st_mtime_ns
                ):
                    continue
                track = self.catalog.index_audio_file(path)
                if track is None:
                    raise ValueError("The file is outside the watched folders.")
                indexed += 1
            except (OSError, MutagenError, sqlite3.Error, ValueError) as exc:
                errors.append(f"{path}: {exc}")
        self.completed.emit(WatchIndexResult(indexed, tuple(errors)))


class MainWindow(QMainWindow):
    def __init__(self, catalog: Catalog) -> None:
        super().__init__()
        self.catalog = catalog
        self.settings = QSettings()
        self._worker: SyncWorker | None = None
        self._batch_tag_worker: BatchTagWorker | None = None
        self._batch_clear_tags = False
        self._conversion_worker: ConvertToMp3Worker | None = None
        self._conversion_summary: ConversionSummary | None = None
        self._watch_index_worker: WatchIndexWorker | None = None
        self._watch_index_queue: list[str] = []
        self._watch_index_active_paths: set[str] = set()
        self._selected_path: str | None = None
        self._search_query = ""
        self._selected_watch_root: str | None = None
        self._batch_mode = False
        self._equalizer_settings_warnings: list[str] = []
        try:
            self._custom_equalizer_presets = load_custom_equalizer_presets(
                self.settings
            )
        except ValueError as exc:
            self._custom_equalizer_presets = {}
            self._equalizer_settings_warnings.append(
                f"Custom equalizer presets could not be loaded: {exc}"
            )
        try:
            self._equalizer_gains = validate_equalizer_gains(
                self.settings.value("equalizer/gains", EQUALIZER_PRESETS["FLAT"])
            )
        except ValueError as exc:
            self._equalizer_gains = EQUALIZER_PRESETS["FLAT"]
            self._equalizer_settings_warnings.append(
                f"The saved equalizer settings are invalid: {exc}"
            )
        saved_equalizer_preset = self.settings.value(
            "equalizer/preset",
            "",
            str,
        )
        equalizer_presets = {
            **EQUALIZER_PRESETS,
            **self._custom_equalizer_presets,
        }
        if (
            isinstance(saved_equalizer_preset, str)
            and saved_equalizer_preset.casefold() == "custom"
        ):
            self._equalizer_preset_name = "CUSTOM"
        elif (
            isinstance(saved_equalizer_preset, str)
            and saved_equalizer_preset in equalizer_presets
            and equalizer_presets[saved_equalizer_preset] == self._equalizer_gains
        ):
            self._equalizer_preset_name = saved_equalizer_preset
        else:
            self._equalizer_preset_name = next(
                (
                    name
                    for name, preset in equalizer_presets.items()
                    if preset == self._equalizer_gains
                ),
                "CUSTOM",
            )
        configured_root = self.settings.value("library/root", "", str)
        self._library_root = configured_root if isinstance(configured_root, str) else ""
        self._selected_folder = self._library_root or None
        self.setWindowTitle(APPLICATION_TITLE)
        self.resize(1280, 760)

        self.model = TrackTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.sort_header = MultiSortHeader(Qt.Orientation.Horizontal, self.table)
        self.sort_header.setSectionsClickable(True)
        self.table.setHorizontalHeader(self.sort_header)
        self.sort_header.sortRequested.connect(self._sort_tracks)
        self.sort_header.setSectionsMovable(True)
        self.sort_header.sectionMoved.connect(
            lambda *_: self._save_header_state()
        )
        self.sort_header.sectionResized.connect(
            lambda *_: self._save_header_state()
        )
        saved_header = self.settings.value("library/table_header")
        if saved_header:
            self.sort_header.restoreState(saved_header)
        self._restore_visible_columns()
        self.model.editRequested.connect(self._apply_inline_edit)
        self.table.setItemDelegateForColumn(6, RatingDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        apply_audio_table_style(self.table)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setSortingEnabled(False)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)

        self.sync_button = self._toolbar_button(
            "Check / Sync",
            QStyle.StandardPixmap.SP_BrowserReload,
            self._start_sync,
        )
        self.reset_database_button = self._toolbar_button(
            "Reset Database…",
            QStyle.StandardPixmap.SP_DialogResetButton,
            self._reset_database,
        )
        self.organize_button = self._toolbar_button(
            "Organize Files…",
            QStyle.StandardPixmap.SP_DirOpenIcon,
            self._open_organizer,
        )
        self.filename_tags_button = self._toolbar_button(
            "Filename → Tags…",
            QStyle.StandardPixmap.SP_FileDialogInfoView,
            self._open_filename_tags,
        )
        self.convert_to_mp3_button = self._toolbar_button(
            "Convert to MP3…",
            QStyle.StandardPixmap.SP_ArrowDown,
            self._convert_selected_to_mp3,
        )
        self.delete_button = self._toolbar_button(
            "Delete",
            QStyle.StandardPixmap.SP_TrashIcon,
            self._delete_selected_tracks,
        )
        self.delete_button.setEnabled(False)
        self.clear_tags_button = self._toolbar_button(
            "Clear Tags",
            QStyle.StandardPixmap.SP_DialogResetButton,
            self._clear_tags,
        )
        self.clear_tags_button.setEnabled(False)
        self.check_case_button = self._toolbar_button(
            "Check Case",
            QStyle.StandardPixmap.SP_DialogApplyButton,
            self._check_selected_case,
        )
        self.swap_artist_title_button = self._toolbar_button(
            "Swap Artist ↔ Title",
            QStyle.StandardPixmap.SP_BrowserReload,
            self._swap_selected_artist_title,
        )
        self.mp3_cutter_button = self._toolbar_button(
            "MP3 Cutter…",
            QStyle.StandardPixmap.SP_MediaSeekForward,
            self._open_mp3_cutter,
        )
        self.find_duplicates_button = self._toolbar_button(
            "Find Duplicate Files…",
            QStyle.StandardPixmap.SP_FileDialogContentsView,
            self._open_duplicate_finder,
        )
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search title or artist in the current folder…"
        )
        self.search_input.returnPressed.connect(self._search_library)
        self.clear_search_button = QToolButton()
        self.clear_search_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogResetButton)
        )
        self.clear_search_button.setToolTip("Clear search")
        self.clear_search_button.setAccessibleName("Clear search")
        self.clear_search_button.setFixedSize(28, 28)
        self.clear_search_button.clicked.connect(self._clear_search)

        self.library_panel = QGroupBox("Library Folder")
        folder_panel = self.library_panel
        folder_layout = QVBoxLayout(folder_panel)
        self.library_root_label = QLabel()
        self.library_root_label.setWordWrap(True)
        self.library_root_label.setToolTip("Only files under the active root are listed.")
        self.library_toolbar = QToolBar("Library root", folder_panel)
        self.library_toolbar.setObjectName("libraryRootToolbar")
        self.library_toolbar.setMovable(False)
        self.library_toolbar.setFloatable(False)
        self.library_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.library_toolbar.setIconSize(QSize(16, 16))
        self.set_library_root_button = self._toolbar_button(
            "Set Library Root…",
            QStyle.StandardPixmap.SP_DirOpenIcon,
            self._choose_library_root,
        )
        self.show_library_root_button = self._toolbar_button(
            "Show Root",
            QStyle.StandardPixmap.SP_DirIcon,
            self._show_library_root,
        )
        for button in (
            self.set_library_root_button,
            self.show_library_root_button,
            self.sync_button,
            self.reset_database_button,
        ):
            self.library_toolbar.addWidget(button)
        folder_layout.addWidget(self.library_toolbar)
        self.include_subfolders_checkbox = QCheckBox("Include subfolders")
        self.include_subfolders_checkbox.toggled.connect(self._refresh_tracks)
        folder_layout.addWidget(self.include_subfolders_checkbox)
        self.folder_model = QFileSystemModel(self)
        self.folder_model.setFilter(QDir.Filter.Dirs | QDir.Filter.NoDotAndDotDot)
        self.folder_tree = QTreeView()
        self.folder_tree.setModel(self.folder_model)
        self.folder_tree.setHeaderHidden(True)
        for column in range(1, self.folder_model.columnCount()):
            self.folder_tree.hideColumn(column)
        self.folder_tree.selectionModel().selectionChanged.connect(
            self._folder_selection_changed
        )
        folder_layout.addWidget(self.folder_tree, 1)
        folder_layout.addWidget(self.library_root_label)

        self.watch_panel = QGroupBox("Watch Folder")
        watch_layout = QVBoxLayout(self.watch_panel)
        self.watch_folder_toolbar = QToolBar("Watch folders", self.watch_panel)
        self.watch_folder_toolbar.setObjectName("watchFoldersToolbar")
        self.watch_folder_toolbar.setMovable(False)
        self.watch_folder_toolbar.setFloatable(False)
        self.watch_folder_toolbar.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.watch_folder_toolbar.setIconSize(QSize(16, 16))
        self.add_watch_folder_button = self._toolbar_button(
            "Add Watch Folder…",
            QStyle.StandardPixmap.SP_DirOpenIcon,
            self._add_watch_folder,
        )
        self.remove_watch_folder_button = self._toolbar_button(
            "Remove Watch Folder",
            QStyle.StandardPixmap.SP_TrashIcon,
            self._remove_watch_folder,
        )
        self.sync_watch_folder_button = self._toolbar_button(
            "Sync Selected Watch Folder",
            QStyle.StandardPixmap.SP_BrowserReload,
            self._sync_selected_watch_folder,
        )
        self.remove_watch_folder_button.setEnabled(False)
        self.sync_watch_folder_button.setEnabled(False)
        for button in (
            self.add_watch_folder_button,
            self.remove_watch_folder_button,
            self.sync_watch_folder_button,
        ):
            self.watch_folder_toolbar.addWidget(button)
        watch_layout.addWidget(self.watch_folder_toolbar)
        self.include_watch_subfolders_checkbox = QCheckBox("Include subfolders")
        self.include_watch_subfolders_checkbox.toggled.connect(self._refresh_tracks)
        watch_layout.addWidget(self.include_watch_subfolders_checkbox)
        self.watch_folder_list = QListWidget()
        self.watch_folder_list.currentItemChanged.connect(
            self._watch_folder_selection_changed
        )
        watch_layout.addWidget(self.watch_folder_list, 1)

        self.folder_stack = QSplitter(Qt.Orientation.Vertical)
        self.folder_stack.addWidget(folder_panel)
        self.folder_stack.addWidget(self.watch_panel)
        self.folder_stack.setStretchFactor(0, 2)
        self.folder_stack.setStretchFactor(1, 1)
        self.folder_stack.setSizes([500, 220])

        self.song_list_panel = QGroupBox("Song List")
        left_panel = self.song_list_panel
        left_layout = QVBoxLayout(left_panel)
        self.actions_toolbar = QToolBar("Library actions", left_panel)
        self.actions_toolbar.setObjectName("libraryActionsToolbar")
        self.actions_toolbar.setMovable(False)
        self.actions_toolbar.setFloatable(False)
        self.actions_toolbar.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.actions_toolbar.setIconSize(QSize(16, 16))
        for button in (
            self.organize_button,
            self.filename_tags_button,
            self.convert_to_mp3_button,
            self.mp3_cutter_button,
            self.find_duplicates_button,
        ):
            self.actions_toolbar.addWidget(button)
        self.actions_toolbar.addSeparator()
        for button in (
            self.check_case_button,
            self.swap_artist_title_button,
            self.clear_tags_button,
        ):
            self.actions_toolbar.addWidget(button)
        self.actions_toolbar.addSeparator()
        self.actions_toolbar.addWidget(self.delete_button)
        left_layout.addWidget(self.actions_toolbar)
        search_row = QHBoxLayout()
        search_row.addWidget(self.search_input)
        search_row.addWidget(self.clear_search_button)
        left_layout.addLayout(search_row)
        left_layout.addWidget(self.table)

        self.path_label = QLabel("Select a track to view and edit its tags.")
        self.path_label.setWordWrap(True)
        self.title_input = QLineEdit()
        self.artist_input = QLineEdit()
        self.album_input = QLineEdit()
        self.year_input = QLineEdit()
        self.genre_input = QLineEdit()
        self.track_input = QLineEdit()
        self.rating_input = QComboBox()
        populate_rating_combo(self.rating_input)
        self.lyrics_input = QTextEdit()
        self.lyrics_input.setMinimumHeight(140)
        self.lyrics_input.setAcceptRichText(False)
        self.lyrics_input.setStyleSheet(
            "QTextEdit {"
            " color: #000000;"
            " background-color: #FFFFFF;"
            " font-family: Consolas;"
            " font-size: 9pt;"
            "}"
        )
        self.save_button = self._toolbar_button(
            "Save Tags",
            QStyle.StandardPixmap.SP_DialogSaveButton,
            self._save_tags,
        )
        self.save_button.setEnabled(False)
        self.metadata_lookup_button = self._toolbar_button(
            "Search Online Metadata…",
            QStyle.StandardPixmap.SP_FileDialogInfoView,
            self._lookup_metadata,
        )
        self.metadata_lookup_button.setEnabled(False)
        self.lyrics_lookup_button = self._toolbar_button(
            "Search Lyrics Online",
            QStyle.StandardPixmap.SP_FileDialogContentsView,
            self._search_lyrics_online,
        )
        self.lyrics_lookup_button.setEnabled(False)
        self.artwork_preview = QLabel("No cover artwork")
        self.artwork_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork_preview.setFixedSize(144, 144)
        self.artwork_preview.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); }"
        )
        self.set_artwork_button = QPushButton("Set Artwork…")
        self.set_artwork_button.setEnabled(False)
        self.set_artwork_button.clicked.connect(self._set_artwork_from_file)
        self.remove_artwork_button = QPushButton("Remove Artwork")
        self.remove_artwork_button.setEnabled(False)
        self.remove_artwork_button.clicked.connect(self._remove_artwork)

        tag_form = QFormLayout()
        self.tag_field_inputs: dict[str, QLineEdit | QTextEdit] = {
            "title": self.title_input,
            "artist": self.artist_input,
            "album": self.album_input,
            "year": self.year_input,
            "genre": self.genre_input,
            "track_number": self.track_input,
            "lyrics": self.lyrics_input,
        }
        self.tag_field_checkboxes: dict[str, QCheckBox] = {}
        for field, label in (
            ("title", "Title"),
            ("artist", "Artist"),
            ("album", "Album"),
            ("year", "Year"),
            ("genre", "Genre"),
            ("track_number", "Track Number"),
            ("lyrics", "Lyrics"),
        ):
            checkbox = QCheckBox()
            checkbox.setAccessibleName(f"Change {label.lower()} for selected files")
            checkbox.setToolTip(f"Apply {label.lower()} to all selected files")
            checkbox.setVisible(False)
            checkbox.toggled.connect(self.tag_field_inputs[field].setEnabled)
            self.tag_field_checkboxes[field] = checkbox
            row = QHBoxLayout()
            row.addWidget(checkbox)
            row.addWidget(self.tag_field_inputs[field], 1)
            tag_form.addRow(label, row)
        self.rating_apply_checkbox = QCheckBox()
        self.rating_apply_checkbox.setAccessibleName(
            "Change rating for selected files"
        )
        self.rating_apply_checkbox.setToolTip(
            "Apply this rating to all selected files"
        )
        self.rating_apply_checkbox.setVisible(False)
        self.rating_apply_checkbox.toggled.connect(self.rating_input.setEnabled)
        rating_row = QHBoxLayout()
        rating_row.addWidget(self.rating_apply_checkbox)
        rating_row.addWidget(self.rating_input, 1)
        tag_form.addRow("Rating", rating_row)

        self.tag_editor_group = QGroupBox("Tag Editor")
        self.tag_editor_toolbar = QToolBar(
            "Tag editor actions",
            self.tag_editor_group,
        )
        self.tag_editor_toolbar.setObjectName("tagEditorToolbar")
        self.tag_editor_toolbar.setMovable(False)
        self.tag_editor_toolbar.setFloatable(False)
        self.tag_editor_toolbar.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.tag_editor_toolbar.setIconSize(QSize(18, 18))
        self.tag_editor_toolbar.addWidget(self.save_button)
        self.tag_editor_toolbar.addWidget(self.metadata_lookup_button)
        self.tag_editor_toolbar.addWidget(self.lyrics_lookup_button)
        # self.tag_editor_group.setFixedWidth(400)
        editor_layout = QVBoxLayout(self.tag_editor_group)
        editor_layout.addWidget(self.tag_editor_toolbar)
        editor_layout.addWidget(self.path_label)
        editor_layout.addLayout(tag_form)
        artwork_layout = QHBoxLayout()
        artwork_layout.addWidget(self.artwork_preview)
        artwork_actions = QVBoxLayout()
        artwork_actions.addWidget(self.set_artwork_button)
        artwork_actions.addWidget(self.remove_artwork_button)
        artwork_actions.addStretch(1)
        artwork_layout.addLayout(artwork_actions)
        editor_layout.addLayout(artwork_layout)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.folder_stack)
        self.main_splitter.addWidget(left_panel)
        self.main_splitter.addWidget(self.tag_editor_group)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 4)
        self.main_splitter.setStretchFactor(2, 2)
        self.main_splitter.setSizes([220, 700, 400])

        self.setStatusBar(QStatusBar())
        if self._equalizer_settings_warnings:
            self.statusBar().showMessage(
                " ".join(self._equalizer_settings_warnings),
                15000,
            )
        self.folder_monitor = FolderMonitor(self.catalog, self)
        self.folder_monitor.file_ready.connect(self._queue_watch_file_index)
        self.folder_monitor.error.connect(
            lambda message: self.statusBar().showMessage(message, 10000)
        )
        self.folder_monitor.start()
        self._refresh_watch_folders()

        self.player = FFmpegAudioPlayer(self)
        self._playing_path: str | None = None
        self._slider_is_pressed = False
        self.player.positionChanged.connect(self._position_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.playbackStateChanged.connect(self._playback_state_changed)
        self.player.ended.connect(self._on_track_ended)
        self.player.errorOccurred.connect(self._player_error)

        self.previous_button = QPushButton("⏮")
        self.previous_button.setFixedSize(30, 30)
        self.previous_button.setToolTip("Previous track")
        self.previous_button.clicked.connect(lambda: self._navigate_track(-1))
        self.play_button = QPushButton("▶")
        play_font = self.play_button.font()
        play_font.setPointSize(max(play_font.pointSize() + 8, 20))
        self.play_button.setFont(play_font)
        self.play_button.setFixedSize(60, 60)
        self.play_button.setToolTip("Play / pause selected track")
        self.play_button.setAccessibleName("Play / pause selected track")
        self.play_button.clicked.connect(self._toggle_playback)
        self.stop_button = QPushButton("■")
        self.stop_button.setFixedSize(30, 30)
        self.stop_button.setToolTip("Stop playback")
        self.stop_button.clicked.connect(self.player.stop)
        self.next_button = QPushButton("⏭")
        self.next_button.setFixedSize(30, 30)
        self.next_button.setToolTip("Next track")
        self.next_button.setAccessibleName("Next track")
        self.next_button.clicked.connect(lambda: self._navigate_track(1))
        self.equalizer_button = QPushButton("EQ")
        self.equalizer_button.setFixedSize(32, 30)
        self.equalizer_button.setToolTip("Configure the 10-band equalizer")
        self.equalizer_button.clicked.connect(self._open_equalizer)
        self.equalizer_preset_combo = QComboBox()
        self.equalizer_preset_combo.addItems(
            (*EQUALIZER_PRESETS, *self._custom_equalizer_presets, "CUSTOM")
        )
        self.equalizer_preset_combo.setCurrentText(self._equalizer_preset_name)
        self.equalizer_preset_combo.setFixedWidth(140)
        self.equalizer_preset_combo.setToolTip("Select an equalizer preset")
        self.equalizer_preset_combo.currentTextChanged.connect(
            self._equalizer_preset_changed
        )
        self.player_label = QLabel("No track playing")
        self.player_label.setMinimumWidth(140)
        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.position_slider.setRange(0, 0)
        self.position_slider.sliderPressed.connect(self._slider_pressed)
        self.position_slider.sliderReleased.connect(self._slider_released)
        self.position_slider.sliderMoved.connect(self._seek_to)
        self.time_label = QLabel("00:00 / 00:00")
        self.volume_label = QLabel("Volume")
        self.volume_label.setFixedSize(self.volume_label.sizeHint())
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.valueChanged.connect(self._volume_changed)
        self.mute_button = QPushButton()
        self.mute_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaVolume)
        )
        self.mute_button.setIconSize(QSize(18, 18))
        self.mute_button.setCheckable(True)
        self.mute_button.setFixedSize(30, 30)
        self.mute_button.setToolTip("Mute audio")
        self.mute_button.setAccessibleName("Mute audio")
        self.mute_button.toggled.connect(self._mute_toggled)

        self.player_bar = QWidget()
        self.player_bar.setObjectName("playerControls")
        self.player_bar.setFixedHeight(72)
        player_layout = QHBoxLayout(self.player_bar)
        player_layout.setContentsMargins(8, 4, 8, 4)
        player_layout.setSpacing(6)
        transport_row = QHBoxLayout()
        for control in (
            self.previous_button,
            self.stop_button,
            self.next_button,
            self.equalizer_preset_combo,
            self.equalizer_button,
        ):
            transport_row.addWidget(control)
        transport_row.addStretch(1)
        transport_row.addWidget(self.player_label)
        seek_volume_row = QHBoxLayout()
        seek_volume_row.addWidget(self.position_slider, 1)
        for control in (
            self.time_label,
            self.volume_label,
            self.volume_slider,
            self.mute_button,
        ):
            seek_volume_row.addWidget(control)
        player_rows = QWidget()
        player_rows_layout = QVBoxLayout(player_rows)
        player_rows_layout.setContentsMargins(0, 0, 0, 0)
        player_rows_layout.setSpacing(2)
        player_rows_layout.addLayout(transport_row)
        player_rows_layout.addLayout(seek_volume_row)
        player_layout.addWidget(
            self.play_button,
            0,
            Qt.AlignmentFlag.AlignVCenter,
        )
        player_layout.addWidget(player_rows, 1)

        left_layout.addWidget(self.player_bar)
        self.setCentralWidget(self.main_splitter)
        self._configure_library_root(self._library_root)
        self.table.doubleClicked.connect(self._play_selected)
        self._refresh_tracks()
        self._clear_editor()
        self._create_menus()

    def _toolbar_button(
        self,
        label: str,
        icon: QStyle.StandardPixmap,
        callback: Callable[[], None],
    ) -> QToolButton:
        button = QToolButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setAutoRaise(True)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setFixedSize(30, 30)
        button.clicked.connect(callback)
        return button

    def _create_menus(self) -> None:
        def add_action(
            menu: QMenu,
            text: str,
            callback: Callable[[], object],
        ) -> QAction:
            action = QAction(text, self)
            menu.addAction(action)
            action.triggered.connect(callback)
            return action

        library_menu = self.menuBar().addMenu("&Library")
        self.set_root_action = add_action(
            library_menu,
            "Set Library Root…",
            self._choose_library_root,
        )
        self.show_root_action = add_action(
            library_menu,
            "Show Library Root",
            self._show_library_root,
        )
        library_menu.addSeparator()
        self.sync_action = add_action(
            library_menu,
            "Scan / Sync Active Root",
            self._start_sync,
        )
        library_menu.addSeparator()
        self.add_watch_folder_action = add_action(
            library_menu,
            "Add Watch Folder…",
            self._add_watch_folder,
        )
        self.remove_watch_folder_action = add_action(
            library_menu,
            "Remove Watch Folder",
            self._remove_watch_folder,
        )
        self.sync_watch_folder_action = add_action(
            library_menu,
            "Sync Selected Watch Folder",
            self._sync_selected_watch_folder,
        )
        library_menu.addSeparator()
        self.reset_database_action = add_action(
            library_menu,
            "Reset Database…",
            self._reset_database,
        )
        library_menu.addSeparator()
        self.exit_action = add_action(library_menu, "Exit", self.close)
        self.exit_action.setShortcut(QKeySequence.StandardKey.Quit)

        song_list_menu = self.menuBar().addMenu("Song &List")
        self.select_all_action = add_action(
            song_list_menu,
            "Select All Tracks",
            self.table.selectAll,
        )
        self.select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.select_all_action.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.table.addAction(self.select_all_action)
        self.edit_cell_action = add_action(
            song_list_menu,
            "Edit Selected Cell (F2)",
            self._edit_current_cell,
        )
        song_list_menu.addSeparator()
        self.focus_search_action = add_action(
            song_list_menu,
            "Focus Search",
            self._focus_search,
        )
        self.focus_search_action.setShortcut(QKeySequence.StandardKey.Find)
        self.focus_search_action.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.addAction(self.focus_search_action)
        self.clear_search_action = add_action(
            song_list_menu,
            "Clear Search",
            self._clear_search,
        )
        song_list_menu.addSeparator()
        self.organize_files_action = add_action(
            song_list_menu,
            "Organize Files…",
            self._open_organizer,
        )
        self.filename_tags_action = add_action(
            song_list_menu,
            "Filename → Tags…",
            self._open_filename_tags,
        )
        self.convert_to_mp3_action = add_action(
            song_list_menu,
            "Convert Selected to MP3…",
            self._convert_selected_to_mp3,
        )
        song_list_menu.addSeparator()
        self.check_case_action = add_action(
            song_list_menu,
            "Check Case…",
            self._check_selected_case,
        )
        self.swap_artist_title_action = add_action(
            song_list_menu,
            "Swap Artist ↔ Title",
            self._swap_selected_artist_title,
        )
        self.clear_tags_action = add_action(
            song_list_menu,
            "Clear Tags…",
            self._clear_tags,
        )
        song_list_menu.addSeparator()
        self.mp3_cutter_action = add_action(
            song_list_menu,
            "MP3 Cutter…",
            self._open_mp3_cutter,
        )
        self.find_duplicates_action = add_action(
            song_list_menu,
            "Find Duplicate Files…",
            self._open_duplicate_finder,
        )
        song_list_menu.addSeparator()
        self.delete_tracks_action = add_action(
            song_list_menu,
            "Delete Selected Tracks…",
            self._delete_selected_tracks,
        )
        song_list_menu.addSeparator()
        self.preferences_action = add_action(
            song_list_menu,
            "Preferences…",
            self._open_preferences,
        )

        tag_editor_menu = self.menuBar().addMenu("Tag &Editor")
        self.save_tags_action = add_action(
            tag_editor_menu,
            "Save Tags",
            self._save_tags,
        )
        self.save_tags_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_tags_action.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.addAction(self.save_tags_action)
        tag_editor_menu.addSeparator()
        self.metadata_lookup_action = add_action(
            tag_editor_menu,
            "Search Online Metadata…",
            self._lookup_metadata,
        )
        self.lyrics_lookup_action = add_action(
            tag_editor_menu,
            "Search Lyrics Online",
            self._search_lyrics_online,
        )
        tag_editor_menu.addSeparator()
        self.set_artwork_action = add_action(
            tag_editor_menu,
            "Set Artwork…",
            self._set_artwork_from_file,
        )
        self.remove_artwork_action = add_action(
            tag_editor_menu,
            "Remove Artwork",
            self._remove_artwork,
        )

        playback_menu = self.menuBar().addMenu("&Playback")
        self.previous_track_action = add_action(
            playback_menu,
            "Previous Track",
            lambda: self._navigate_track(-1),
        )
        self.play_pause_action = add_action(
            playback_menu,
            "Play / Pause",
            self._toggle_playback,
        )
        self.stop_action = add_action(playback_menu, "Stop", self.player.stop)
        self.next_track_action = add_action(
            playback_menu,
            "Next Track",
            lambda: self._navigate_track(1),
        )
        playback_menu.addSeparator()
        self.equalizer_action = add_action(
            playback_menu,
            "Equalizer…",
            self._open_equalizer,
        )

        help_menu = self.menuBar().addMenu("&Help")
        self.about_action = add_action(
            help_menu,
            "About SORETAG…",
            self._show_about,
        )
        self._update_menu_actions()

    def _save_header_state(self) -> None:
        self.settings.setValue(
            "library/table_header",
            self.sort_header.saveState(),
        )

    def _restore_visible_columns(self) -> None:
        stored_columns = self.settings.value("library/visible_columns")
        if not isinstance(stored_columns, (list, tuple)):
            visible_columns = set(range(self.model.columnCount()))
        else:
            visible_columns: set[int] = set()
            for value in stored_columns:
                if isinstance(value, int) and not isinstance(value, bool):
                    column = value
                elif isinstance(value, str) and value.isdecimal():
                    column = int(value)
                else:
                    continue
                if 0 <= column < self.model.columnCount():
                    visible_columns.add(column)
            if not visible_columns:
                visible_columns = set(range(self.model.columnCount()))
        for column in range(self.model.columnCount()):
            self.table.setColumnHidden(column, column not in visible_columns)

    def _open_preferences(self) -> None:
        visible_columns = {
            column
            for column in range(self.model.columnCount())
            if not self.table.isColumnHidden(column)
        }
        dialog = PreferencesDialog(
            self.model.HEADERS,
            visible_columns,
            self,
            acoustid_client_key=self._setting_string("acoustid/client_key"),
            acoustid_user_key=self._setting_string("acoustid/user_key"),
            fpcalc_path=self._setting_string("acoustid/fpcalc_path"),
            protected_terms=self._setting_string_list(
                "filenameTags/protected_terms",
                DEFAULT_PROTECTED_TERMS,
            ),
            advance_after_save=self._setting_bool(ADVANCE_AFTER_SAVE_KEY, True),
            show_confirmations=self._setting_bool(SHOW_CONFIRMATIONS_KEY, True),
            show_success_dialogs=self._setting_bool(
                SHOW_SUCCESS_DIALOGS_KEY,
                False,
            ),
        )
        if not dialog.exec():
            return
        visible_columns = dialog.visible_columns
        for column in range(self.model.columnCount()):
            self.table.setColumnHidden(column, column not in visible_columns)
        self.settings.setValue(
            "library/visible_columns",
            sorted(visible_columns),
        )
        self.settings.setValue(
            "acoustid/client_key",
            dialog.acoustid_client_key,
        )
        self.settings.setValue("acoustid/user_key", dialog.acoustid_user_key)
        self.settings.setValue("acoustid/fpcalc_path", dialog.fpcalc_path)
        self.settings.setValue(
            "filenameTags/protected_terms",
            dialog.protected_terms,
        )
        self.settings.setValue(
            ADVANCE_AFTER_SAVE_KEY,
            dialog.advance_after_save,
        )
        self.settings.setValue(
            SHOW_CONFIRMATIONS_KEY,
            dialog.show_confirmations,
        )
        self.settings.setValue(
            SHOW_SUCCESS_DIALOGS_KEY,
            dialog.show_success_dialogs,
        )
        self.settings.sync()
        self._save_header_state()
        if self.settings.status() != QSettings.Status.NoError:
            self.statusBar().showMessage(
                "Could not save preferences to Windows settings storage.",
                15000,
            )

    def _setting_string(self, key: str) -> str:
        value = self.settings.value(key, "", str)
        return value if isinstance(value, str) else ""

    def _setting_bool(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, default, bool)
        return value if isinstance(value, bool) else default

    def _setting_string_list(
        self,
        key: str,
        default: tuple[str, ...],
    ) -> list[str]:
        value = self.settings.value(key, list(default))
        if isinstance(value, str):
            values = value.splitlines()
        elif isinstance(value, (list, tuple)):
            values = [item for item in value if isinstance(item, str)]
        else:
            values = list(default)
        return [
            item.strip()
            for item in values
            if item.strip()
        ]

    def _update_menu_actions(self) -> None:
        if not hasattr(self, "show_root_action"):
            return
        syncing = self._worker is not None and self._worker.isRunning()
        batch_editing = self._batch_tag_worker is not None
        converting = self._conversion_worker is not None
        watch_indexing = self._watch_index_worker is not None
        busy = syncing or batch_editing or converting or watch_indexing
        has_root = bool(self._library_root and Path(self._library_root).is_dir())
        has_watch_selection = self.watch_folder_list.currentItem() is not None
        selected_paths = self._selected_track_paths()
        has_tag_selection = any(
            not track.missing for track in self._selected_tracks()
        )
        has_non_mp3_selection = any(
            Path(path).suffix.lower() != ".mp3"
            for path in selected_paths
        )
        current_index = self.table.currentIndex()

        self.set_root_action.setEnabled(not busy)
        self.show_root_action.setEnabled(has_root and not busy)
        self.sync_action.setEnabled(has_root and not busy)
        self.sync_button.setEnabled(has_root and not busy)
        self.add_watch_folder_button.setEnabled(not busy)
        self.add_watch_folder_action.setEnabled(not busy)
        self.remove_watch_folder_button.setEnabled(
            has_watch_selection and not busy
        )
        self.remove_watch_folder_action.setEnabled(
            has_watch_selection and not busy
        )
        self.sync_watch_folder_button.setEnabled(
            has_watch_selection and not busy
        )
        self.sync_watch_folder_action.setEnabled(
            has_watch_selection and not busy
        )
        self.reset_database_action.setEnabled(not busy)
        self.organize_button.setEnabled(
            bool(selected_paths) and has_root and not busy
        )
        self.filename_tags_button.setEnabled(bool(selected_paths) and not busy)
        self.check_case_button.setEnabled(has_tag_selection and not busy)
        self.check_case_action.setEnabled(has_tag_selection and not busy)
        self.swap_artist_title_button.setEnabled(has_tag_selection and not busy)
        self.swap_artist_title_action.setEnabled(
            has_tag_selection and not busy
        )
        self.clear_tags_button.setEnabled(has_tag_selection and not busy)
        self.clear_tags_action.setEnabled(has_tag_selection and not busy)
        self.convert_to_mp3_button.setEnabled(has_non_mp3_selection and not busy)
        self.find_duplicates_button.setEnabled(not busy)
        self.organize_files_action.setEnabled(
            bool(selected_paths) and has_root and not busy
        )
        self.filename_tags_action.setEnabled(bool(selected_paths) and not busy)
        self.convert_to_mp3_action.setEnabled(has_non_mp3_selection and not busy)
        self.find_duplicates_action.setEnabled(not busy)
        self.save_tags_action.setText(
            "Apply Tag Changes" if self._batch_mode else "Save Tags"
        )
        self.save_tags_action.setEnabled(self.save_button.isEnabled() and not busy)
        self.edit_cell_action.setEnabled(
            not busy
            and current_index.isValid()
            and bool(
                self.model.flags(current_index)
                & Qt.ItemFlag.ItemIsEditable
            )
        )
        self.select_all_action.setEnabled(bool(self.model.tracks) and not busy)
        self.delete_tracks_action.setEnabled(self.delete_button.isEnabled())
        self.metadata_lookup_action.setEnabled(
            self.metadata_lookup_button.isEnabled()
        )
        self.lyrics_lookup_action.setEnabled(
            self.lyrics_lookup_button.isEnabled()
        )
        self.set_artwork_action.setEnabled(
            self.set_artwork_button.isEnabled()
        )
        self.remove_artwork_action.setEnabled(
            self.remove_artwork_button.isEnabled()
        )
        self.mp3_cutter_action.setEnabled(
            not busy
            and 1
            <= sum(Path(path).suffix.lower() == ".mp3" for path in selected_paths)
            <= 2
        )
        has_tracks = bool(self.model.tracks)
        playback_state = self.player.playbackState()
        self.previous_track_action.setEnabled(has_tracks)
        self.previous_button.setEnabled(has_tracks)
        self.play_pause_action.setEnabled(
            has_tracks or self._playing_path is not None
        )
        self.stop_action.setEnabled(playback_state != PlaybackState.StoppedState)
        self.next_track_action.setEnabled(has_tracks)
        self.next_button.setEnabled(has_tracks)

    def _edit_current_cell(self) -> None:
        index = self.table.currentIndex()
        if not index.isValid():
            return
        if not self.model.flags(index) & Qt.ItemFlag.ItemIsEditable:
            self.statusBar().showMessage("This cell cannot be edited.", 4000)
            return
        self.table.edit(index)

    def _focus_search(self) -> None:
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _show_about(self) -> None:
        show_on_startup = self.settings.value(
            "about/show_on_startup",
            True,
            bool,
        )
        if not isinstance(show_on_startup, bool):
            show_on_startup = True
        dialog = AboutDialog(
            self,
            show_on_startup=show_on_startup,
        )
        dialog.exec()
        self.settings.setValue(
            "about/show_on_startup",
            dialog.show_on_startup_checkbox.isChecked(),
        )

    def _show_startup_about(self) -> None:
        show_on_startup = self.settings.value(
            "about/show_on_startup",
            True,
            bool,
        )
        if not isinstance(show_on_startup, bool):
            show_on_startup = True
        if show_on_startup:
            self._show_about()

    def _refresh_tracks(self) -> None:
        selected_paths = self._selected_track_paths()
        current_path = self._selected_path
        if self._selected_watch_root:
            tracks = self.catalog.list_tracks(
                self._search_query,
                folder_path=self._selected_watch_root,
                include_subfolders=self.include_watch_subfolders_checkbox.isChecked(),
            )
        elif not self._library_root:
            tracks = []
        elif self._search_query:
            tracks = self.catalog.list_tracks(
                self._search_query,
                folder_path=self._library_root,
                include_subfolders=True,
            )
        elif self._selected_folder:
            tracks = self.catalog.list_tracks(
                folder_path=self._selected_folder,
                include_subfolders=self.include_subfolders_checkbox.isChecked(),
            )
        else:
            tracks = self.catalog.list_tracks(
                folder_path=self._library_root,
                include_subfolders=True,
            )
        self.model.set_tracks(tracks)
        if self._search_query:
            scope = (
                f"under {self._selected_watch_root}"
                if self._selected_watch_root
                else "under the active root"
            )
            status = f"{len(tracks):,} matching track(s) {scope}."
        elif self._selected_watch_root:
            scope = (
                "including subfolders"
                if self.include_watch_subfolders_checkbox.isChecked()
                else "this folder only"
            )
            status = (
                f"{len(tracks):,} track(s) in watched folder "
                f"{self._selected_watch_root} ({scope})."
            )
        elif self._selected_folder:
            scope = (
                "including subfolders"
                if self.include_subfolders_checkbox.isChecked()
                else "this folder only"
            )
            status = f"{len(tracks):,} track(s) in {self._selected_folder} ({scope})."
        else:
            status = (
                f"{len(tracks):,} track(s) in the catalog. "
                "Set a library root to filter by folder."
            )
        self.statusBar().showMessage(status)
        self._restore_track_selection(selected_paths, current_path)
        self._update_menu_actions()

    def _sort_tracks(self, column: int, control_pressed: bool) -> None:
        selected_paths = self._selected_track_paths()
        current_path = self._selected_path
        self.model.sort_by_column(column, control_pressed)
        self._restore_track_selection(selected_paths, current_path)

    def _selected_track_paths(self) -> list[str]:
        rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()}
        )
        return [self.model.tracks[row].path for row in rows]

    def _selected_tracks(self) -> list[AudioTrack]:
        rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()}
        )
        return [self.model.tracks[row] for row in rows]

    def _next_track_path(self, current_path: str) -> str | None:
        current_row = next(
            (
                row
                for row, track in enumerate(self.model.tracks)
                if normalize_path(track.path) == normalize_path(current_path)
            ),
            -1,
        )
        next_row = current_row + 1
        if current_row < 0 or next_row >= len(self.model.tracks):
            return None
        return self.model.tracks[next_row].path

    def _delete_selected_tracks(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.statusBar().showMessage(
                "Wait for Check / Sync to finish before deleting files.",
                5000,
            )
            return
        paths = self._selected_track_paths()
        if not paths:
            return

        visible_paths = paths[:5]
        preview = "\n".join(visible_paths)
        if len(paths) > len(visible_paths):
            preview += f"\n…and {len(paths) - len(visible_paths)} more file(s)"
        answer = ask_warning(
            self,
            "Delete selected audio files?",
            f"Permanently delete {len(paths)} selected file(s) from disk and "
            f"remove their catalog entries?\n\n{preview}\n\n"
            "This action cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        deleted_count = 0
        failures: list[str] = []
        for path in paths:
            self._stop_player_for_file_change(path)
            try:
                Path(path).unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                failures.append(f"{path}: {exc}")
                continue
            deleted_count += 1
            try:
                if not self.catalog.remove_track(path):
                    failures.append(f"{path}: catalog entry was not found.")
            except sqlite3.Error as exc:
                failures.append(f"{path}: catalog update failed: {exc}")

        self._refresh_tracks()
        if failures:
            details = "\n".join(failures)
            QMessageBox.warning(
                self,
                "Some files could not be fully deleted",
                f"Deleted {deleted_count} file(s). Problems:\n\n{details}",
            )
        elif deleted_count:
            message = (
                f"Deleted {deleted_count} file(s) from disk and the catalog."
            )
            self.statusBar().showMessage(message, 8000)
            show_success_dialog(self, "Files Deleted", message)

    def _restore_track_selection(
        self,
        paths: list[str],
        current_path: str | None,
    ) -> None:
        rows_by_path = {
            track.path: row for row, track in enumerate(self.model.tracks)
        }
        selection_model = self.table.selectionModel()
        selection_model.clearSelection()
        available_paths = [path for path in paths if path in rows_by_path]
        for path in available_paths:
            index = self.model.index(rows_by_path[path], 0)
            selection_model.select(
                index,
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        active_path = current_path if current_path in rows_by_path else None
        if active_path is None and available_paths:
            active_path = available_paths[0]
        if active_path is None:
            self._selected_path = None
            self._clear_editor()
            return
        if active_path not in available_paths:
            selection_model.select(
                self.model.index(rows_by_path[active_path], 0),
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        selection_model.setCurrentIndex(
            self.model.index(rows_by_path[active_path], 0),
            QItemSelectionModel.SelectionFlag.NoUpdate,
        )
        self._selection_changed()

    def _search_library(self) -> None:
        self._search_query = self.search_input.text().strip()
        self._refresh_tracks()

    def _clear_search(self) -> None:
        self.search_input.clear()
        self._search_query = ""
        self._refresh_tracks()

    def _choose_library_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose Library Root",
            self._library_root,
        )
        if folder:
            self._set_library_root(folder)

    def _set_library_root(self, folder: str) -> None:
        if (
            (self._worker is not None and self._worker.isRunning())
            or self._batch_tag_worker is not None
            or self._conversion_worker is not None
            or self._watch_index_worker is not None
        ):
            self.statusBar().showMessage(
                "Wait for the current operation to finish before changing the library root.",
                5000,
            )
            return
        if not Path(folder).is_dir():
            QMessageBox.warning(
                self,
                "Invalid Library Root",
                "The selected folder could not be found.",
            )
            return
        try:
            self._library_root = self.catalog.add_root(folder)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(self, "Could Not Set Library Root", str(exc))
            return
        self._clear_watch_folder_selection()
        self._selected_folder = self._library_root
        self._search_query = ""
        self.search_input.clear()
        self.settings.setValue("library/root", self._library_root)
        self._configure_library_root(self._library_root)
        self._refresh_tracks()
        self._start_sync(self._library_root)

    def _configure_library_root(self, folder: str) -> None:
        self.folder_tree.clearSelection()
        if folder and Path(folder).is_dir():
            self._library_root = normalize_path(folder)
            self.library_root_label.setText(self._library_root)
            root_index = self.folder_model.setRootPath(self._library_root)
            self.folder_tree.setRootIndex(root_index)
            self.show_library_root_button.setEnabled(True)
        elif folder:
            self.library_root_label.setText(f"Root unavailable:\n{folder}")
            self.folder_tree.setRootIndex(QModelIndex())
            self.show_library_root_button.setEnabled(False)
        else:
            self.library_root_label.setText("Not set")
            self.folder_tree.setRootIndex(QModelIndex())
            self.show_library_root_button.setEnabled(False)
        self._update_menu_actions()

    def _refresh_watch_folders(self, select_path: str | None = None) -> None:
        folders = self.folder_monitor.watch_folders()
        desired_path = select_path or self._selected_watch_root
        self.watch_folder_list.blockSignals(True)
        self.watch_folder_list.clear()
        selected_row = -1
        for row, folder in enumerate(folders):
            item = QListWidgetItem(folder)
            item.setToolTip(folder)
            self.watch_folder_list.addItem(item)
            if desired_path and normalize_path(folder) == normalize_path(desired_path):
                selected_row = row
        self.watch_folder_list.setCurrentRow(selected_row)
        self.watch_folder_list.blockSignals(False)

        current = self.watch_folder_list.currentItem()
        self.remove_watch_folder_button.setEnabled(current is not None)
        self.sync_watch_folder_button.setEnabled(current is not None)
        if current is None:
            had_selection = self._selected_watch_root is not None
            self._selected_watch_root = None
            self.include_watch_subfolders_checkbox.setEnabled(True)
            if had_selection:
                self._refresh_tracks()
            return
        self._watch_folder_selection_changed(current)

    def _add_watch_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose a Folder to Watch",
        )
        if not folder:
            return
        try:
            watched_path = self.folder_monitor.add_folder(folder)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(self, "Could Not Watch Folder", str(exc))
            return
        self._refresh_watch_folders(watched_path)
        show_success_dialog(
            self,
            "Watch Folder Added",
            f"Added this folder to the watch list:\n{watched_path}",
        )

    def _remove_watch_folder(self) -> None:
        item = self.watch_folder_list.currentItem()
        if item is None:
            return
        path = item.text()
        try:
            self.folder_monitor.remove_folder(path)
        except sqlite3.Error as exc:
            QMessageBox.critical(self, "Could Not Remove Watch", str(exc))
            return
        self._refresh_watch_folders()
        self._refresh_tracks()
        show_success_dialog(
            self,
            "Watch Folder Removed",
            f"Removed this folder from the watch list:\n{path}",
        )

    def _sync_selected_watch_folder(self) -> None:
        path = self._selected_watch_root
        if path is None:
            return
        try:
            self.folder_monitor.scan_folder(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could Not Sync Watch Folder", str(exc))
            return
        self.statusBar().showMessage(
            f"Scanning {path}; stable audio files will be added to Song List.",
            8000,
        )

    def _watch_folder_selection_changed(
        self,
        current: QListWidgetItem | None,
    ) -> None:
        self.remove_watch_folder_button.setEnabled(current is not None)
        self.sync_watch_folder_button.setEnabled(current is not None)
        if current is None:
            if self._selected_watch_root is not None:
                self._selected_watch_root = None
                self.include_watch_subfolders_checkbox.setEnabled(True)
                self._refresh_tracks()
            return
        root = normalize_path(current.text())
        self._selected_watch_root = root
        self.include_watch_subfolders_checkbox.setEnabled(True)
        self._leave_search_mode()
        self._refresh_tracks()

    def _clear_watch_folder_selection(self) -> None:
        self._selected_watch_root = None
        self.watch_folder_list.blockSignals(True)
        self.watch_folder_list.clearSelection()
        self.watch_folder_list.setCurrentRow(-1)
        self.watch_folder_list.blockSignals(False)
        self.include_watch_subfolders_checkbox.setEnabled(True)
        self.remove_watch_folder_button.setEnabled(False)
        self.sync_watch_folder_button.setEnabled(False)

    def _show_library_root(self) -> None:
        if not self._library_root:
            return
        self._clear_watch_folder_selection()
        self.folder_tree.clearSelection()
        self._selected_folder = self._library_root
        self._leave_search_mode()
        self._refresh_tracks()

    def _folder_selection_changed(self) -> None:
        indexes = self.folder_tree.selectedIndexes()
        if not indexes:
            return
        folder = self.folder_model.filePath(indexes[0])
        if not Path(folder).is_dir():
            return
        self._clear_watch_folder_selection()
        self._selected_folder = normalize_path(folder)
        self._leave_search_mode()
        self._refresh_tracks()

    def _leave_search_mode(self) -> None:
        self._search_query = ""
        self.search_input.clear()

    def _selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        busy = (
            (self._worker is not None and self._worker.isRunning())
            or self._batch_tag_worker is not None
            or self._conversion_worker is not None
            or self._watch_index_worker is not None
        )
        self.delete_button.setEnabled(bool(rows) and not busy)
        if not rows:
            self._selected_path = None
            self._clear_editor()
            self._update_menu_actions()
            return
        if len(rows) > 1:
            self._selected_path = None
            self._show_batch_tag_editor(len(rows))
            self._update_menu_actions()
            return
        selected_row_numbers = {index.row() for index in rows}
        current_row = self.table.currentIndex().row()
        row = current_row if current_row in selected_row_numbers else rows[0].row()
        track = self.model.tracks[row]
        self._display_track(track)
        self._update_menu_actions()

    def _set_batch_editor_mode(self, enabled: bool, track_count: int = 0) -> None:
        self._batch_mode = enabled
        for field, checkbox in self.tag_field_checkboxes.items():
            widget = self.tag_field_inputs[field]
            checkbox.blockSignals(True)
            checkbox.setChecked(False)
            checkbox.setVisible(enabled)
            checkbox.blockSignals(False)
            widget.setEnabled(not enabled)
            if enabled:
                if isinstance(widget, QLineEdit):
                    widget.clear()
                else:
                    widget.clear()

        self.rating_apply_checkbox.blockSignals(True)
        self.rating_apply_checkbox.setChecked(False)
        self.rating_apply_checkbox.setVisible(enabled)
        self.rating_apply_checkbox.blockSignals(False)
        self.rating_input.setEnabled(not enabled)
        if enabled:
            self.rating_input.setCurrentIndex(0)
        save_label = (
            f"Apply tags to {track_count} selected tracks"
            if enabled
            else "Save Tags"
        )
        self.save_button.setToolTip(save_label)
        self.save_button.setAccessibleName(save_label)

    def _show_batch_tag_editor(self, track_count: int) -> None:
        self._set_batch_editor_mode(True, track_count)
        self.path_label.setText(
            f"Batch edit for {track_count} selected tracks. "
            "Check only the fields you want to change."
        )
        self.save_button.setEnabled(track_count > 0)
        self.clear_tags_button.setEnabled(
            any(not track.missing for track in self._selected_tracks())
        )
        self.metadata_lookup_button.setEnabled(False)
        self.lyrics_lookup_button.setEnabled(False)
        self.set_artwork_button.setEnabled(False)
        self.remove_artwork_button.setEnabled(False)
        self._set_artwork_preview(None)

    def _display_track(self, track: AudioTrack) -> None:
        self._set_batch_editor_mode(False)
        self._selected_path = track.path
        self.path_label.setText(track.path)
        self.title_input.setText(track.metadata.title)
        self.artist_input.setText(track.metadata.artist)
        self.album_input.setText(track.metadata.album)
        self.year_input.setText(track.metadata.year)
        self.genre_input.setText(track.metadata.genre)
        self.track_input.setText(track.metadata.track_number)
        self.lyrics_input.setPlainText(track.metadata.lyrics)
        self.rating_input.setCurrentIndex(track.rating)
        self.save_button.setEnabled(not track.missing)
        self.clear_tags_button.setEnabled(not track.missing)
        self.metadata_lookup_button.setEnabled(not track.missing)
        self.lyrics_lookup_button.setEnabled(not track.missing)
        self.set_artwork_button.setEnabled(not track.missing)
        self.remove_artwork_button.setEnabled(not track.missing)
        try:
            self._set_artwork_preview(read_audio_artwork(track.path))
        except (OSError, MutagenError, ValueError) as exc:
            self._set_artwork_preview(None)
            self.statusBar().showMessage(
                f"Artwork could not be read: {exc}",
                8000,
            )
        if track.scan_error:
            self.statusBar().showMessage(
                f"Tags could not be read for this file: {track.scan_error}"
            )

    def _set_artwork_preview(self, artwork_data: bytes | None) -> None:
        pixmap = QPixmap()
        if artwork_data and pixmap.loadFromData(artwork_data):
            self.artwork_preview.setPixmap(
                pixmap.scaled(
                    self.artwork_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.artwork_preview.setText("")
            self.remove_artwork_button.setEnabled(True)
        else:
            self.artwork_preview.setPixmap(QPixmap())
            self.artwork_preview.setText("No cover artwork")
            self.remove_artwork_button.setEnabled(False)

    def _set_artwork_from_file(self) -> None:
        if not self._selected_path:
            return
        image_path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Cover Artwork",
            "",
            "Images (*.jpg *.jpeg *.png)",
        )
        if not image_path:
            return
        try:
            artwork_data = Path(image_path).read_bytes()
        except OSError as exc:
            QMessageBox.critical(self, "Artwork Could Not Be Read", str(exc))
            return
        image = QPixmap()
        if not image.loadFromData(artwork_data):
            QMessageBox.warning(
                self,
                "Invalid Artwork",
                "Choose a valid JPEG or PNG image.",
            )
            return
        self._save_artwork(self._selected_path, artwork_data)

    def _remove_artwork(self) -> None:
        if not self._selected_path:
            return
        answer = ask_warning(
            self,
            "Remove Cover Artwork?",
            "Remove the embedded cover artwork from this file?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._save_artwork(self._selected_path, None)

    def _save_artwork(self, path: str, artwork_data: bytes | None) -> None:
        corrected = self._correct_track_extensions([path])
        if corrected is None:
            return
        path = corrected.get(normalize_path(path), path)
        track = self.catalog.get_track(path)
        if track is None:
            QMessageBox.warning(
                self,
                "Track Not Found",
                "This file is no longer present in the catalog. Run Check / Sync.",
            )
            self._refresh_tracks()
            return
        self._stop_player_for_file_change(path)
        try:
            write_audio_artwork(path, artwork_data)
        except (OSError, MutagenError, ValueError) as exc:
            QMessageBox.critical(self, "Artwork Not Saved", str(exc))
            return
        try:
            self.catalog.update_track(path, track.metadata, track.rating)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(
                self,
                "Catalog Not Updated",
                f"The artwork was changed, but the catalog could not be updated. "
                f"Run Check / Sync.\n\n{exc}",
            )
            return
        self._set_artwork_preview(artwork_data)
        message = "Artwork removed." if artwork_data is None else "Artwork saved."
        self.statusBar().showMessage(message, 5000)
        show_success_dialog(
            self,
            "Artwork Removed" if artwork_data is None else "Artwork Saved",
            message,
        )
        self._refresh_tracks()

    def _play_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(
                self,
                "No Track Selected",
                "Select a track to play.",
            )
            return
        current_row = self.table.currentIndex().row()
        selected_row_numbers = {index.row() for index in rows}
        row = current_row if current_row in selected_row_numbers else rows[0].row()
        track = self.model.tracks[row]
        if not Path(track.path).is_file():
            QMessageBox.warning(self, "File Not Found", track.path)
            return
        self._playing_path = track.path
        self.player_label.setText(
            " - ".join(part for part in (track.metadata.artist, track.metadata.title) if part)
            or Path(track.path).name
        )
        self.player.setEqualizer(self._equalizer_gains)
        self.player.play(track.path)

    def _toggle_playback(self) -> None:
        if self.player.playbackState() == PlaybackState.PlayingState:
            self.player.pause()
        elif self.player.playbackState() == PlaybackState.PausedState:
            self.player.resume()
        elif self._playing_path:
            self.player.play(self._playing_path)
        else:
            self._play_selected()

    def _navigate_track(self, offset: int) -> None:
        tracks = self.model.tracks
        if not tracks:
            return
        current_path = self._playing_path
        if current_path is None:
            current_index = next(
                (index for index, track in enumerate(tracks) if track.path == self._selected_path),
                -1 if offset > 0 else 0,
            )
        else:
            current_index = next(
                (index for index, track in enumerate(tracks) if track.path == current_path),
                -1,
            )
        next_index = current_index + offset
        if not 0 <= next_index < len(tracks):
            if offset > 0:
                self.player.stop()
            return
        next_track = tracks[next_index]
        self._restore_track_selection([next_track.path], next_track.path)
        self._play_selected()

    def _on_track_ended(self) -> None:
        self._navigate_track(1)

    def _position_changed(self, position: int) -> None:
        if not self._slider_is_pressed:
            self.position_slider.setValue(position)
        self._update_time_label(position, self.player.duration())

    def _duration_changed(self, duration: int) -> None:
        self.position_slider.setRange(0, duration)
        self._update_time_label(self.player.position(), duration)

    def _slider_pressed(self) -> None:
        self._slider_is_pressed = True

    def _slider_released(self) -> None:
        self._slider_is_pressed = False
        self.player.setPosition(self.position_slider.value())

    def _seek_to(self, position: int) -> None:
        self._update_time_label(position, self.player.duration())

    def _playback_state_changed(self, state: PlaybackState) -> None:
        if state == PlaybackState.PlayingState:
            self.play_button.setText("❚❚")
            self.play_button.setToolTip("Pause")
        else:
            self.play_button.setText("▶")
            self.play_button.setToolTip("Play")
        self._update_menu_actions()

    def _player_error(self, message: str) -> None:
        self.statusBar().showMessage(f"Playback failed: {message}", 10000)

    def _lookup_metadata(self) -> None:
        if not self._selected_path:
            return
        if not Path(self._selected_path).is_file():
            QMessageBox.warning(self, "File Not Found", self._selected_path)
            return
        dialog = MetadataLookupDialog(
            self.title_input.text(),
            self.artist_input.text(),
            self.model.tracks,
            self._selected_path,
            self,
            acoustid_client_key=self._setting_string("acoustid/client_key"),
            acoustid_user_key=self._setting_string("acoustid/user_key"),
            fpcalc_path=self._setting_string("acoustid/fpcalc_path"),
        )
        dialog.target_changed.connect(self._select_metadata_track)
        dialog.apply_requested.connect(
            lambda path, candidate: self._apply_metadata_candidate(
                candidate,
                path,
                dialog,
            )
        )
        dialog.exec()
        if dialog.has_applied:
            self._refresh_tracks()

    def _search_lyrics_online(self) -> None:
        if not self._selected_path:
            return
        search_terms = " ".join(
            value
            for value in (
                self.title_input.text().strip(),
                self.artist_input.text().strip(),
            )
            if value
        )
        if not search_terms:
            search_terms = Path(self._selected_path).stem
        url = QUrl(f"https://lrclib.net/search/{quote(search_terms, safe='')}")
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(
                self,
                "Could Not Open Browser",
                "Could not open the LRCLIB search in your browser.",
            )

    def _select_metadata_track(self, track: AudioTrack) -> None:
        row = next(
            (
                index
                for index, listed_track in enumerate(self.model.tracks)
                if listed_track.path == track.path
            ),
            -1,
        )
        if row >= 0:
            self._restore_track_selection([track.path], track.path)
        self._display_track(track)

    def _apply_metadata_candidate(
        self,
        candidate: MetadataCandidate,
        path: str,
        dialog: MetadataLookupDialog,
    ) -> None:
        target_track = dialog.current_track
        if target_track.path != path:
            return
        if self._selected_path != path:
            self._select_metadata_track(target_track)
        if self._selected_path != path:
            return
        selected_metadata = candidate.metadata
        metadata = AudioMetadata(
            title=selected_metadata.title or self.title_input.text().strip(),
            artist=selected_metadata.artist or self.artist_input.text().strip(),
            album=selected_metadata.album or self.album_input.text().strip(),
            year=selected_metadata.year or self.year_input.text().strip(),
            genre=selected_metadata.genre or self.genre_input.text().strip(),
            track_number=self.track_input.text().strip(),
            lyrics=self.lyrics_input.toPlainText().strip(),
        )
        rating = int(self.rating_input.currentData())
        artwork_data = dialog.cover_artwork_to_apply
        corrected = self._correct_track_extensions([path], dialog)
        if corrected is None:
            return
        path = corrected.get(normalize_path(path), path)
        if path != target_track.path:
            dialog.update_current_path(path)
        try:
            write_audio_tags(
                path,
                metadata,
                rating,
                artwork_data=artwork_data,
            )
        except (OSError, MutagenError, ValueError) as exc:
            QMessageBox.critical(dialog, "Tags Not Saved", str(exc))
            return
        try:
            self.catalog.update_track(path, metadata, rating)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(
                dialog,
                "Catalog Not Updated",
                f"The file tags were written, but the catalog could not be updated. "
                f"Run Check / Sync.\n\n{exc}",
            )
            return
        dialog.mark_applied(metadata, path)
        if artwork_data is not None:
            self._set_artwork_preview(artwork_data)
        self.statusBar().showMessage("Metadata applied.", 5000)
        show_success_dialog(
            self,
            "Metadata Applied",
            "The selected metadata was saved to the track.",
        )

    def _open_equalizer(self) -> None:
        dialog = EqualizerDialog(
            self._equalizer_gains,
            self,
            self._custom_equalizer_presets,
            self.settings,
        )
        dialog.presetApplied.connect(self._apply_equalizer)
        dialog.gainsChanged.connect(self._apply_equalizer)
        dialog.exec()
        self._custom_equalizer_presets = dialog.custom_presets
        self._equalizer_preset_name = dialog.selected_preset
        self._refresh_equalizer_preset_combo(self._equalizer_preset_name)
        self._save_equalizer_settings()

    def _apply_equalizer(self, gains: tuple[int, ...]) -> None:
        self._equalizer_gains = gains
        self.player.setEqualizer(gains)
        preset_name = next(
            (
                name
                for name, preset in (
                    *EQUALIZER_PRESETS.items(),
                    *self._custom_equalizer_presets.items(),
                )
                if preset == gains
            ),
            "CUSTOM",
        )
        self._equalizer_preset_name = preset_name
        self._refresh_equalizer_preset_combo(preset_name)
        self._save_equalizer_settings()
        self.statusBar().showMessage("Equalizer applied.", 5000)

    def _equalizer_preset_changed(self, name: str) -> None:
        gains = EQUALIZER_PRESETS.get(name, self._custom_equalizer_presets.get(name))
        if gains is not None:
            self._apply_equalizer(gains)

    def _refresh_equalizer_preset_combo(self, selected: str) -> None:
        self.equalizer_preset_combo.blockSignals(True)
        try:
            self.equalizer_preset_combo.clear()
            self.equalizer_preset_combo.addItems(
                (*EQUALIZER_PRESETS, *self._custom_equalizer_presets, "CUSTOM")
            )
            self.equalizer_preset_combo.setCurrentText(selected)
        finally:
            self.equalizer_preset_combo.blockSignals(False)

    def _save_equalizer_settings(self) -> None:
        self.settings.setValue("equalizer/gains", list(self._equalizer_gains))
        self.settings.setValue("equalizer/preset", self._equalizer_preset_name)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.statusBar().showMessage(
                "Could not save equalizer settings to Windows settings storage.",
                15000,
            )

    def _volume_changed(self, value: int) -> None:
        self.player.setVolume(
            0 if self.mute_button.isChecked() else value / 100
        )

    def _mute_toggled(self, muted: bool) -> None:
        label = "Restore audio" if muted else "Mute audio"
        icon = (
            QStyle.StandardPixmap.SP_MediaVolumeMuted
            if muted
            else QStyle.StandardPixmap.SP_MediaVolume
        )
        self.mute_button.setIcon(self.style().standardIcon(icon))
        self.mute_button.setToolTip(label)
        self.mute_button.setAccessibleName(label)
        self._volume_changed(self.volume_slider.value())

    def _update_time_label(self, position: int, duration: int) -> None:
        self.time_label.setText(
            f"{self._format_time(position)} / {self._format_time(duration)}"
        )

    @staticmethod
    def _format_time(milliseconds: int) -> str:
        total_seconds = max(0, milliseconds // 1000)
        minutes, seconds = divmod(total_seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    def _clear_editor(self) -> None:
        self._set_batch_editor_mode(False)
        self.path_label.setText("Select a track to view and edit its tags.")
        for field in (
            self.title_input,
            self.artist_input,
            self.album_input,
            self.year_input,
            self.genre_input,
            self.track_input,
        ):
            field.clear()
        self.lyrics_input.clear()
        self.rating_input.setCurrentIndex(0)
        self.save_button.setEnabled(False)
        self.clear_tags_button.setEnabled(False)
        self.metadata_lookup_button.setEnabled(False)
        self.lyrics_lookup_button.setEnabled(False)
        self.set_artwork_button.setEnabled(False)
        self.remove_artwork_button.setEnabled(False)
        self._set_artwork_preview(None)
        self.delete_button.setEnabled(False)

    def _open_organizer(self) -> None:
        tracks = self._selected_tracks()
        if not tracks:
            QMessageBox.information(
                self,
                "No Tracks Selected",
                "Select one or more tracks in Song List before organizing files.",
            )
            return
        if not self._library_root or not Path(self._library_root).is_dir():
            QMessageBox.information(
                self,
                "Library Root Required",
                "Set an existing Library Root before organizing files.",
            )
            return
        dialog = OrganizerDialog(
            self.catalog,
            tracks,
            self._library_root,
            self,
            protected_terms=self._setting_string_list(
                "filenameTags/protected_terms",
                DEFAULT_PROTECTED_TERMS,
            ),
        )
        dialog._build_preview()
        dialog.exec()
        self._refresh_tracks()

    def _open_filename_tags(self) -> None:
        tracks = self._selected_tracks()
        if not tracks:
            QMessageBox.information(
                self,
                "No Tracks Selected",
                "Select one or more tracks in Song List before filling tags.",
            )
            return
        dialog = FilenameTagsDialog(
            self.catalog,
            tracks,
            self,
            protected_terms=self._setting_string_list(
                "filenameTags/protected_terms",
                DEFAULT_PROTECTED_TERMS,
            ),
        )
        dialog.prepare_paths = lambda paths: self._correct_track_extensions(
            paths,
            dialog,
        )
        dialog.exec()
        self._refresh_tracks()

    def _open_mp3_cutter(self) -> None:
        selected_paths = self._selected_track_paths()
        if not selected_paths:
            QMessageBox.information(
                self,
                "No MP3 Tracks Selected",
                "Select one or two MP3 tracks in the library list first.",
            )
            return
        mp3_paths = [
            path for path in selected_paths if Path(path).suffix.lower() == ".mp3"
        ]
        if not mp3_paths:
            QMessageBox.information(
                self,
                "No MP3 Tracks Selected",
                "The MP3 Cutter can only edit MP3 files. Select one or two MP3 tracks.",
            )
            return
        if len(mp3_paths) > 2:
            QMessageBox.warning(
                self,
                "Too Many MP3 Tracks",
                "The MP3 Cutter can edit at most two files at a time. "
                "Select one or two MP3 tracks and try again.",
            )
            return
        if len(mp3_paths) != len(selected_paths):
            self.statusBar().showMessage(
                "Non-MP3 selections were ignored by the MP3 Cutter.",
                5000,
            )
        dialog = MP3CutterDialog(self.catalog, mp3_paths, self)
        dialog.sourceWillBeModified.connect(self._stop_player_for_file_change)
        dialog.sourceDeleted.connect(self._refresh_tracks_for_cutter_file)
        dialog.trackChanged.connect(self._refresh_tracks_for_cutter_file)
        dialog.exec()

    def _open_duplicate_finder(self) -> None:
        dialog = DuplicateFinderDialog(self.catalog, self)
        dialog.sourceWillBeModified.connect(self._stop_player_for_file_change)
        dialog.sourceDeleted.connect(self._refresh_tracks_for_cutter_file)
        dialog.trackChanged.connect(self._refresh_tracks_for_cutter_file)
        dialog.exec()
        self._refresh_tracks()

    def _convert_selected_to_mp3(self) -> None:
        if self._conversion_worker is not None:
            return
        tracks = [
            track
            for track in self._selected_tracks()
            if Path(track.path).suffix.lower() != ".mp3"
        ]
        if not tracks:
            QMessageBox.information(
                self,
                "No Non-MP3 Tracks Selected",
                "Select one or more M4A or WMA files to convert.",
            )
            return

        supported: list[AudioTrack] = []
        unsupported: list[str] = []
        for track in tracks:
            try:
                audio_extension = detect_audio_extension(track.path)
            except (OSError, MutagenError, ValueError) as exc:
                unsupported.append(f"{track.path}: {exc}")
                continue
            if audio_extension in {".m4a", ".wma"}:
                supported.append(track)
            else:
                unsupported.append(
                    f"{track.path}: expected M4A or WMA audio, found "
                    f"{audio_extension or 'unknown format'}."
                )
        if unsupported:
            details = "\n".join(unsupported[:5])
            if len(unsupported) > 5:
                details += f"\n…and {len(unsupported) - 5} more file(s)"
            QMessageBox.warning(
                self,
                "Some Files Cannot Be Converted",
                details,
            )
        if not supported:
            return

        preview = "\n".join(
            f"{Path(track.path).name} → {Path(track.path).with_suffix('.mp3').name}"
            for track in supported[:5]
        )
        if len(supported) > 5:
            preview += f"\n…and {len(supported) - 5} more file(s)"
        answer = ask_question(
            self,
            "Convert Selected Files to MP3?",
            f"Convert {len(supported)} selected file(s) to MP3?\n\n"
            "New MP3 files will be created beside the originals. "
            "The original files will not be changed. "
            "Existing output files will not be overwritten.\n\n"
            f"{preview}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        for track in supported:
            self._stop_player_for_file_change(track.path)
        self.main_splitter.setEnabled(False)
        self._conversion_summary = None
        self._progress_dialog = QProgressDialog(
            f"Converting 0 of {len(supported)} files…",
            "",
            0,
            len(supported),
            self,
        )
        self._progress_dialog.setWindowTitle("Convert to MP3")
        self._progress_dialog.setCancelButton(None)
        self._progress_dialog.setMinimumDuration(0)
        self._progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._progress_dialog.show()
        self._conversion_worker = ConvertToMp3Worker(self.catalog, supported)
        self._conversion_worker.progress.connect(self._conversion_progress)
        self._conversion_worker.completed.connect(self._conversion_completed)
        self._conversion_worker.finished.connect(self._conversion_finished)
        self.statusBar().showMessage(f"Converting {len(supported)} file(s) to MP3…")
        self._update_menu_actions()
        self._conversion_worker.start()

    def _conversion_progress(self, current: int, total: int, name: str) -> None:
        if self._conversion_worker is None:
            return
        self._progress_dialog.setValue(current)
        self._progress_dialog.setLabelText(
            f"Converting {current} of {total}: {name}"
        )

    def _conversion_completed(self, summary: ConversionSummary) -> None:
        self._conversion_summary = summary

    def _conversion_finished(self) -> None:
        progress_dialog = getattr(self, "_progress_dialog", None)
        if progress_dialog is not None:
            progress_dialog.close()
            progress_dialog.deleteLater()
            del self._progress_dialog
        self._conversion_worker = None
        self.main_splitter.setEnabled(True)
        self._refresh_tracks()
        summary = self._conversion_summary
        if summary is None:
            QMessageBox.critical(
                self,
                "MP3 Conversion Failed",
                "The conversion worker did not return a result.",
            )
        elif summary.failed:
            QMessageBox.warning(
                self,
                "MP3 Conversion Completed with Errors",
                f"Converted: {len(summary.converted)}\n"
                f"Failed: {len(summary.failed)}\n\n"
                + "\n".join(summary.failed[:8]),
            )
        else:
            show_success_dialog(
                self,
                "MP3 Conversion Completed",
                f"Successfully converted {len(summary.converted)} file(s). "
                "Original files were kept.",
            )
        self._update_menu_actions()

    def _refresh_tracks_for_cutter_file(self, path: str) -> None:
        if path:
            self._refresh_tracks()

    def _stop_player_for_file_change(self, path: str) -> None:
        if self._playing_path and normalize_path(self._playing_path) == normalize_path(path):
            self.player.stop()
            self._playing_path = None
            self.player_label.setText("No track playing")

    def _correct_track_extensions(
        self,
        paths: list[str],
        parent: QWidget | None = None,
    ) -> dict[str, str] | None:
        mismatches: list[tuple[Path, Path]] = []
        try:
            for value in dict.fromkeys(paths):
                source = Path(value)
                expected_suffix = detect_audio_extension(str(source))
                if expected_suffix is None:
                    raise ValueError(f"Could not identify the audio format: {source}")
                if source.suffix.lower() == expected_suffix:
                    continue
                destination = source.with_suffix(expected_suffix)
                if destination.exists():
                    raise FileExistsError(
                        f"Cannot correct the extension because this file already exists:\n"
                        f"{destination}"
                    )
                mismatches.append((source, destination))
        except (OSError, MutagenError, ValueError) as exc:
            QMessageBox.warning(
                parent if parent is not None else self,
                "Format Check Failed",
                str(exc),
            )
            return None

        if not mismatches:
            return {}

        preview = "\n".join(
            f"{source.name} → {destination.name}"
            for source, destination in mismatches[:5]
        )
        if len(mismatches) > 5:
            preview += f"\n…and {len(mismatches) - 5} more file(s)"
        answer = ask_question(
            parent if parent is not None else self,
            "Correct File Extension?",
            f"The audio format does not match the filename extension for "
            f"{len(mismatches)} file(s).\n\n"
            f"Correct the extension(s) without re-encoding the audio?\n\n{preview}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None

        renamed: list[tuple[Path, Path]] = []
        current_move: tuple[Path, Path] | None = None
        try:
            for source, destination in mismatches:
                self._stop_player_for_file_change(str(source))
                source.rename(destination)
                current_move = (source, destination)
                self.catalog.rename_track(str(source), str(destination))
                renamed.append(current_move)
                current_move = None
        except (OSError, sqlite3.Error, ValueError) as exc:
            rollback_errors: list[str] = []
            to_rollback = renamed + ([current_move] if current_move else [])
            for source, destination in reversed(to_rollback):
                try:
                    destination.rename(source)
                    self.catalog.rename_track(str(destination), str(source))
                except (OSError, sqlite3.Error, ValueError) as rollback_error:
                    rollback_errors.append(
                        f"{destination} → {source}: {rollback_error}"
                    )
            detail = (
                "The extension correction was rolled back."
                if not rollback_errors
                else "Some file/catalog changes could not be rolled back:\n"
                + "\n".join(rollback_errors)
            )
            QMessageBox.critical(
                parent if parent is not None else self,
                "Extension Correction Failed",
                f"{exc}\n\n{detail}",
            )
            self._refresh_tracks()
            return None

        corrected = {
            normalize_path(str(source)): normalize_path(str(destination))
            for source, destination in renamed
        }
        if self._selected_path in corrected:
            self._selected_path = corrected[self._selected_path]
        return corrected

    def _queue_watch_file_index(self, path: str) -> None:
        normalized_path = normalize_path(path)
        if (
            normalized_path in self._watch_index_active_paths
            or normalized_path in self._watch_index_queue
        ):
            return
        self._watch_index_queue.append(normalized_path)
        self._start_watch_file_index()

    def _start_watch_file_index(self) -> None:
        if self._watch_index_worker is not None or not self._watch_index_queue:
            return
        paths = self._watch_index_queue
        self._watch_index_queue = []
        self._watch_index_active_paths = set(paths)
        self._watch_index_worker = WatchIndexWorker(self.catalog, paths)
        self._watch_index_worker.completed.connect(self._watch_index_completed)
        self._watch_index_worker.finished.connect(self._watch_index_finished)
        self.statusBar().showMessage(
            f"Adding {len(paths)} stable watched file(s) to Song List…"
        )
        self._update_menu_actions()
        self._watch_index_worker.start()

    def _watch_index_completed(self, result: WatchIndexResult) -> None:
        if result.indexed:
            self._refresh_tracks()
        if result.errors:
            QMessageBox.warning(
                self,
                "Some Watched Files Could Not Be Added",
                f"Indexed: {result.indexed}\nFailed: {len(result.errors)}\n\n"
                + "\n".join(result.errors[:10]),
            )
        elif result.indexed:
            self.statusBar().showMessage(
                f"Indexed {result.indexed} watched file(s) in Song List.",
                8000,
            )

    def _watch_index_finished(self) -> None:
        self._watch_index_worker = None
        self._watch_index_active_paths.clear()
        self._start_watch_file_index()
        self._update_menu_actions()

    def _reset_database(self) -> None:
        if (
            (self._worker is not None and self._worker.isRunning())
            or self._batch_tag_worker is not None
            or self._conversion_worker is not None
            or self._watch_index_worker is not None
        ):
            self.statusBar().showMessage(
                "Wait for the current operation to finish before resetting the database.",
                5000,
            )
            return
        confirmation, accepted = QInputDialog.getText(
            self,
            "Reset Database",
            "This clears indexed tracks. Type CLEAR to continue:",
        )
        if not accepted:
            return
        if confirmation != "CLEAR":
            QMessageBox.information(
                self,
                "Database Not Reset",
                "The confirmation text did not match CLEAR.",
            )
            return
        try:
            self.catalog.reset_database()
        except sqlite3.Error as exc:
            QMessageBox.critical(self, "Database Reset Failed", str(exc))
            return
        self._refresh_tracks()
        if self._library_root:
            self._start_sync(self._library_root)
        else:
            message = "Database reset. Choose a library root to rebuild the catalog."
            self.statusBar().showMessage(message, 8000)
            show_success_dialog(
                self,
                "Database Reset",
                message,
            )

    def _start_sync(self, root_path: str | None = None) -> None:
        if (
            (self._worker is not None and self._worker.isRunning())
            or self._batch_tag_worker is not None
            or self._conversion_worker is not None
            or self._watch_index_worker is not None
        ):
            return
        root = root_path or self._library_root
        if not root:
            QMessageBox.information(
                self,
                "No Library Root",
                "Set a library root before scanning audio files.",
            )
            return
        if not Path(root).is_dir():
            QMessageBox.warning(
                self,
                "Library Root Unavailable",
                "The active library root could not be found.",
            )
            return
        try:
            root = self.catalog.add_root(root)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(self, "Could Not Start Scan", str(exc))
            return
        self.sync_button.setEnabled(False)
        self.set_library_root_button.setEnabled(False)
        self.reset_database_button.setEnabled(False)
        self.delete_button.setEnabled(False)
        self._update_menu_actions()
        self._progress_dialog = QProgressDialog(
            "Discovering audio files: 0 found…",
            "",
            0,
            0,
            self,
        )
        self._progress_dialog.setWindowTitle("Scanning Library")
        self._progress_dialog.setCancelButton(None)
        self._progress_dialog.setMinimumDuration(0)
        self._progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._progress_dialog.show()
        self.statusBar().showMessage("Scanning the active library root…")
        self._worker = SyncWorker(self.catalog, root)
        self._worker.completed.connect(self._sync_completed)
        self._worker.failed.connect(self._sync_failed)
        self._worker.progress.connect(self._sync_progress)
        self._worker.finished.connect(self._sync_thread_finished)
        self._worker.start()
        self._update_menu_actions()

    def _sync_progress(self, stage: str, current: int, total: int) -> None:
        if not hasattr(self, "_progress_dialog"):
            return
        if stage == "discovering":
            self._progress_dialog.setRange(0, 0)
            self._progress_dialog.setLabelText(
                f"Discovering audio files: {current:,} found…"
            )
            return
        self._progress_dialog.setRange(0, max(1, total))
        self._progress_dialog.setValue(current)
        self._progress_dialog.setLabelText(
            f"Indexing audio files: {current:,} of {total:,}"
        )

    def _sync_completed(self, summary: SyncSummary) -> None:
        self._refresh_tracks()
        message = (
            f"Added: {summary.added}   Updated: {summary.updated}   "
            f"Unchanged: {summary.unchanged}   Missing: {summary.missing}"
        )
        if summary.errors:
            message += "\n\nSome files or folders had errors:\n" + "\n".join(summary.errors[:8])
            if len(summary.errors) > 8:
                message += f"\n... and {len(summary.errors) - 8} more."
            QMessageBox.warning(self, "Check / Sync Completed with Warnings", message)
        else:
            completed_message = f"Scan completed. {message.replace('   ', ' | ')}"
            self.statusBar().showMessage(completed_message, 10000)
            show_success_dialog(
                self,
                "Check / Sync Completed",
                completed_message,
            )

    def _sync_failed(self, error: str) -> None:
        QMessageBox.critical(self, "Check / Sync Failed", error)

    def _sync_thread_finished(self) -> None:
        progress_dialog = getattr(self, "_progress_dialog", None)
        if progress_dialog is not None:
            progress_dialog.close()
            progress_dialog.deleteLater()
            del self._progress_dialog
        self.sync_button.setEnabled(True)
        self.set_library_root_button.setEnabled(True)
        self.reset_database_button.setEnabled(True)
        self.delete_button.setEnabled(
            bool(self.table.selectionModel().selectedRows())
        )
        self._update_menu_actions()

    def _apply_inline_edit(self, path: str, column: int, value: object) -> None:
        track = self.catalog.get_track(path)
        if track is None:
            QMessageBox.warning(
                self,
                "Track Not Found",
                "This file is no longer present in the catalog. Run Check / Sync.",
            )
            self._refresh_tracks()
            return

        if column == 8:
            new_stem = str(value).strip()
            if (
                not new_stem
                or new_stem in {".", ".."}
                or "/" in new_stem
                or "\\" in new_stem
            ):
                QMessageBox.warning(
                    self,
                    "Invalid File Name",
                    "Enter a file name without a folder path.",
                )
                return
            source = Path(track.path)
            destination = source.with_name(new_stem + source.suffix)
            if normalize_path(str(source)) == normalize_path(str(destination)):
                return
            if destination.exists():
                QMessageBox.warning(
                    self,
                    "File Name Already Exists",
                    f"A file already exists at:\n{destination}",
                )
                return
            self._stop_player_for_file_change(track.path)
            try:
                source.rename(destination)
            except OSError as exc:
                QMessageBox.critical(self, "File Rename Failed", str(exc))
                return
            try:
                self.catalog.rename_track(track.path, str(destination))
            except (OSError, sqlite3.Error, ValueError) as exc:
                try:
                    destination.rename(source)
                except OSError as rollback_error:
                    QMessageBox.critical(
                        self,
                        "Catalog Update Failed",
                        f"The file was renamed, but the catalog update failed "
                        f"({exc}) and the file could not be restored "
                        f"({rollback_error}).",
                    )
                else:
                    QMessageBox.critical(
                        self,
                        "Catalog Update Failed",
                        f"The rename was reverted because the catalog could not "
                        f"be updated:\n{exc}",
                    )
                self._refresh_tracks()
                return
            self._selected_path = normalize_path(str(destination))
            self._refresh_tracks()
            self.statusBar().showMessage("File renamed.", 5000)
            show_success_dialog(
                self,
                "File Renamed",
                f"Renamed the file to:\n{destination}",
            )
            return

        if column == 6:
            try:
                rating = value if isinstance(value, int) else int(str(value))
            except (TypeError, ValueError):
                QMessageBox.warning(self, "Invalid Rating", "Choose a rating from 0 to 5.")
                return
            if not 0 <= rating <= 5:
                QMessageBox.warning(self, "Invalid Rating", "Choose a rating from 0 to 5.")
                return
            metadata = track.metadata
        else:
            metadata_fields = {
                0: "title",
                1: "artist",
                2: "album",
                3: "year",
                4: "genre",
                5: "track_number",
            }
            field = metadata_fields.get(column)
            if field is None:
                return
            metadata = replace(track.metadata, **{field: str(value).strip()})
            rating = track.rating

        corrected = self._correct_track_extensions([track.path])
        if corrected is None:
            return
        path = corrected.get(normalize_path(track.path), track.path)
        self._selected_path = path
        try:
            write_audio_tags(path, metadata, rating)
        except (OSError, MutagenError, ValueError) as exc:
            QMessageBox.critical(self, "Tags Not Saved", str(exc))
            self._refresh_tracks()
            return
        try:
            self.catalog.update_track(path, metadata, rating)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(
                self,
                "Catalog Not Updated",
                f"The file was updated, but the catalog could not be updated. "
                f"Run Check / Sync.\n\n{exc}",
            )
            self._refresh_tracks()
            return
        self._refresh_tracks()
        show_success_dialog(
            self,
            "Track Updated",
            f"Saved the {self.model.HEADERS[column]} value.",
        )

    def _clear_tags(self) -> None:
        if self._batch_mode:
            self._clear_selected_tags()
            return
        if not self._selected_path:
            return
        answer = ask_warning(
            self,
            "Clear All Tags?",
            "Remove all text tags, rating, and embedded cover artwork from this file?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._save_tags(clear_artwork=True)

    def _check_selected_case(self) -> None:
        tracks = [
            track for track in self._selected_tracks() if not track.missing
        ]
        if not tracks:
            QMessageBox.information(
                self,
                "No Tracks to Check",
                "Select one or more available tracks in Song List first.",
            )
            return

        protected_terms = self._setting_string_list(
            "filenameTags/protected_terms",
            DEFAULT_PROTECTED_TERMS,
        )
        changes: list[tuple[AudioTrack, dict[str, str]]] = []
        for track in tracks:
            fields = {
                field: proper_text(getattr(track.metadata, field), protected_terms)
                for field in ("artist", "title", "album", "genre")
            }
            fields = {
                field: value
                for field, value in fields.items()
                if value != getattr(track.metadata, field)
            }
            if fields:
                changes.append((track, fields))

        if not changes:
            QMessageBox.information(
                self,
                "Case Already Checked",
                "The selected text tags already use proper text casing.",
            )
            return

        dialog = ProperCasePreviewDialog(changes, self)
        if not dialog.exec():
            return
        plan = [
            BatchTagPlanItem(path=path, fields=fields, rating=None)
            for path, fields in dialog.changes.items()
        ]
        if not plan:
            QMessageBox.information(
                self,
                "No Case Changes",
                "The preview contains no changes to apply.",
            )
            return
        plan = self._correct_batch_plan_paths(plan)
        if plan is None:
            return
        self._start_batch_tag_worker(
            plan,
            f"Applying proper text to tags on {len(plan)} selected file(s)…",
        )

    def _swap_selected_artist_title(self) -> None:
        tracks = [
            track for track in self._selected_tracks() if not track.missing
        ]
        if not tracks:
            QMessageBox.information(
                self,
                "No Tracks to Swap",
                "Select one or more available tracks in Song List first.",
            )
            return

        plan = [
            BatchTagPlanItem(
                path=track.path,
                fields={
                    "artist": track.metadata.title,
                    "title": track.metadata.artist,
                },
                rating=None,
            )
            for track in tracks
            if track.metadata.artist != track.metadata.title
        ]
        if not plan:
            QMessageBox.information(
                self,
                "Nothing to Swap",
                "Artist and Title are already the same for the selected tracks.",
            )
            return

        filenames = "\n".join(Path(item.path).name for item in plan[:5])
        if len(plan) > 5:
            filenames += f"\n…and {len(plan) - 5} more file(s)"
        answer = ask_question(
            self,
            "Swap Artist and Title?",
            f"Swap the Artist and Title tags for {len(plan)} selected file(s)?\n\n"
            f"{filenames}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        plan = self._correct_batch_plan_paths(plan)
        if plan is None:
            return
        self._start_batch_tag_worker(
            plan,
            f"Swapping Artist and Title on {len(plan)} selected file(s)…",
        )

    def _correct_batch_plan_paths(
        self,
        plan: list[BatchTagPlanItem],
    ) -> list[BatchTagPlanItem] | None:
        selected_paths = self._selected_track_paths()
        corrected = self._correct_track_extensions(
            [item.path for item in plan]
        )
        if corrected is None:
            return None
        updated_plan = [
            replace(
                item,
                path=corrected.get(normalize_path(item.path), item.path),
            )
            for item in plan
        ]
        if corrected:
            updated_selection = [
                corrected.get(normalize_path(path), path)
                for path in selected_paths
            ]
            self._refresh_tracks()
            self._restore_track_selection(
                updated_selection,
                updated_selection[0] if updated_selection else None,
            )
        return updated_plan

    def _clear_selected_tags(self) -> None:
        tracks = self._selected_tracks()
        fields = {
            "title": "",
            "artist": "",
            "album": "",
            "year": "",
            "genre": "",
            "track_number": "",
            "lyrics": "",
        }
        try:
            plan = build_batch_tag_plan(
                tracks,
                fields,
                0,
                clear_artwork=True,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Could Not Clear Tags", str(exc))
            return
        if not plan:
            QMessageBox.information(
                self,
                "No Tracks to Clear",
                "The selected files are no longer available in the catalog.",
            )
            return

        visible_paths = [Path(item.path).name for item in plan[:5]]
        preview = "\n".join(visible_paths)
        if len(plan) > len(visible_paths):
            preview += f"\n…and {len(plan) - len(visible_paths)} more file(s)"
        answer = ask_warning(
            self,
            "Clear All Tags?",
            f"Remove all text tags, rating, and embedded cover artwork from "
            f"{len(plan)} selected file(s)?\n\n{preview}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        selected_paths = self._selected_track_paths()
        corrected = self._correct_track_extensions([item.path for item in plan])
        if corrected is None:
            return
        plan = [
            replace(
                item,
                path=corrected.get(normalize_path(item.path), item.path),
            )
            for item in plan
        ]
        if corrected:
            updated_selection = [
                corrected.get(normalize_path(path), path)
                for path in selected_paths
            ]
            self._refresh_tracks()
            self._restore_track_selection(
                updated_selection,
                updated_selection[0] if updated_selection else None,
            )
        self._start_batch_tag_worker(
            plan,
            f"Clearing tags and artwork from {len(plan)} selected file(s)…",
            clear_tags=True,
        )

    def _save_tags(self, clear_artwork: bool = False) -> None:
        if self._batch_mode:
            self._save_batch_tags()
            return
        if not self._selected_path:
            return
        current_path = self._selected_path
        next_track_path = (
            self._next_track_path(current_path)
            if not clear_artwork
            and self._setting_bool(ADVANCE_AFTER_SAVE_KEY, True)
            else None
        )
        corrected = self._correct_track_extensions([self._selected_path])
        if corrected is None:
            return
        self._selected_path = corrected.get(
            normalize_path(self._selected_path),
            self._selected_path,
        )
        protected_terms = self._setting_string_list(
            "filenameTags/protected_terms",
            DEFAULT_PROTECTED_TERMS,
        )
        metadata = (
            AudioMetadata()
            if clear_artwork
            else AudioMetadata(
                title=proper_text(
                    self.title_input.text().strip(),
                    protected_terms,
                ),
                artist=proper_text(
                    self.artist_input.text().strip(),
                    protected_terms,
                ),
                album=self.album_input.text().strip(),
                year=self.year_input.text().strip(),
                genre=self.genre_input.text().strip(),
                track_number=self.track_input.text().strip(),
                lyrics=self.lyrics_input.toPlainText().strip(),
            )
        )
        rating = 0 if clear_artwork else int(self.rating_input.currentData())
        try:
            write_audio_tags(
                self._selected_path,
                metadata,
                rating,
                clear_artwork=clear_artwork,
            )
        except (OSError, MutagenError, ValueError) as exc:
            QMessageBox.critical(self, "Tags Not Saved", str(exc))
            return
        try:
            self.catalog.update_track(self._selected_path, metadata, rating)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(
                self,
                "Catalog Not Updated",
                f"The file tags were written, but the catalog could not be updated. "
                f"Run Check / Sync.\n\n{exc}",
            )
            return
        self._refresh_tracks()
        if next_track_path is not None and any(
            normalize_path(track.path) == normalize_path(next_track_path)
            for track in self.model.tracks
        ):
            self._restore_track_selection([next_track_path], next_track_path)
        if clear_artwork:
            self._set_artwork_preview(None)
        message = "Tags and artwork cleared." if clear_artwork else "Tags saved."
        self.statusBar().showMessage(message, 5000)
        show_success_dialog(
            self,
            "Tags Cleared" if clear_artwork else "Tags Saved",
            message,
        )

    def _save_batch_tags(self) -> None:
        tracks = self._selected_tracks()
        fields: dict[str, str] = {}
        protected_terms = self._setting_string_list(
            "filenameTags/protected_terms",
            DEFAULT_PROTECTED_TERMS,
        )
        for name, checkbox in self.tag_field_checkboxes.items():
            if not checkbox.isChecked():
                continue
            widget = self.tag_field_inputs[name]
            value = (
                widget.text().strip()
                if isinstance(widget, QLineEdit)
                else widget.toPlainText().strip()
            )
            if name in {"title", "artist"}:
                value = proper_text(value, protected_terms)
                if isinstance(widget, QLineEdit):
                    widget.setText(value)
            fields[name] = value
        rating = (
            int(self.rating_input.currentData())
            if self.rating_apply_checkbox.isChecked()
            else None
        )
        try:
            plan = build_batch_tag_plan(tracks, fields, rating)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Tag Changes", str(exc))
            return
        if not plan:
            QMessageBox.information(
                self,
                "No Tracks to Update",
                "The selected files are no longer available in the catalog.",
            )
            return

        labels = {
            "title": "Title",
            "artist": "Artist",
            "album": "Album",
            "year": "Year",
            "genre": "Genre",
            "track_number": "Track Number",
            "lyrics": "Lyrics",
        }
        changes = [
            f"{labels[name]}: {value if value else '[clear tag value]'}"
            for name, value in fields.items()
        ]
        if rating is not None:
            changes.append(
                "Rating: " + (format_rating(rating) or "No rating")
            )
        file_list = "\n".join(Path(item.path).name for item in plan[:5])
        if len(plan) > 5:
            file_list += f"\n…and {len(plan) - 5} more file(s)"
        clears_existing_values = any(
            not value
            for item in plan
            for value in item.fields.values()
        ) or any(item.rating == 0 for item in plan)
        answer = ask_question(
            self,
            "Confirm Batch Tag Changes",
            f"Apply these changes to {len(plan)} selected file(s)?\n\n"
            f"{'; '.join(changes)}\n\n{file_list}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=clears_existing_values,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        selected_paths = self._selected_track_paths()
        corrected = self._correct_track_extensions([item.path for item in plan])
        if corrected is None:
            return
        plan = [
            replace(
                item,
                path=corrected.get(normalize_path(item.path), item.path),
            )
            for item in plan
        ]
        if corrected:
            updated_selection = [
                corrected.get(normalize_path(path), path)
                for path in selected_paths
            ]
            self._refresh_tracks()
            self._restore_track_selection(
                updated_selection,
                updated_selection[0] if updated_selection else None,
            )
        self._start_batch_tag_worker(
            plan,
            f"Updating tags on {len(plan)} selected file(s)…",
        )

    def _start_batch_tag_worker(
        self,
        plan: list[BatchTagPlanItem],
        status_message: str,
        clear_tags: bool = False,
    ) -> None:
        self._batch_clear_tags = clear_tags
        self.main_splitter.setEnabled(False)
        self._batch_tag_worker = BatchTagWorker(self.catalog, plan)
        self._batch_tag_worker.completed.connect(self._batch_tags_completed)
        self._batch_tag_worker.failed.connect(self._batch_tags_failed)
        self._batch_tag_worker.finished.connect(self._batch_tags_finished)
        self.statusBar().showMessage(status_message)
        self._update_menu_actions()
        self._batch_tag_worker.start()

    def _batch_tags_completed(self, result: BatchTagResult) -> None:
        if result.failed:
            title = (
                "Clear Tags Completed with Errors"
                if self._batch_clear_tags
                else "Batch Tag Edit Completed with Errors"
            )
            QMessageBox.warning(
                self,
                title,
                f"Updated: {result.updated}\nFailed: {len(result.failed)}\n\n"
                + "\n".join(result.failed[:10]),
            )
        elif self._batch_clear_tags:
            show_success_dialog(
                self,
                "Clear Tags Completed",
                f"Cleared tags and artwork from {result.updated} file(s).",
            )
        else:
            show_success_dialog(
                self,
                "Batch Tag Edit Completed",
                f"Successfully updated {result.updated} file(s).",
            )

    def _batch_tags_failed(self, error: str) -> None:
        title = (
            "Clear Tags Failed"
            if self._batch_clear_tags
            else "Batch Tag Edit Failed"
        )
        QMessageBox.critical(self, title, error)

    def _batch_tags_finished(self) -> None:
        self._batch_tag_worker = None
        self._batch_clear_tags = False
        self.main_splitter.setEnabled(True)
        self._refresh_tracks()

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            (self._worker and self._worker.isRunning())
            or (self._batch_tag_worker and self._batch_tag_worker.isRunning())
            or (
                self._conversion_worker
                and self._conversion_worker.isRunning()
            )
            or (
                self._watch_index_worker
                and self._watch_index_worker.isRunning()
            )
        ):
            self.statusBar().showMessage(
                "Wait for the current operation to finish before closing."
            )
            event.ignore()
            return
        self.player.stop()
        event.accept()


def _portable_data_directory() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent / "data"


def _configure_portable_settings() -> None:
    data_directory = _portable_data_directory()
    if data_directory is None:
        return
    data_directory.mkdir(parents=True, exist_ok=True)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat,
        QSettings.Scope.UserScope,
        str(data_directory),
    )


def _database_path() -> Path:
    portable_data_directory = _portable_data_directory()
    if portable_data_directory is not None:
        return portable_data_directory / "library.sqlite3"
    location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not location:
        location = str(Path.home() / "AppData" / "Local" / "AudioLibraryManager")
    return Path(location) / "library.sqlite3"


def run() -> int:
    app = QApplication([])
    app.setOrganizationName("AudioLibraryManager")
    # Keep the internal app name stable so existing settings and catalog paths persist.
    app.setApplicationName("Audio Library Manager")
    app.setApplicationDisplayName(APPLICATION_TITLE)
    _configure_portable_settings()
    window = MainWindow(Catalog(_database_path()))
    window.show()
    window._show_startup_about()
    return app.exec()
