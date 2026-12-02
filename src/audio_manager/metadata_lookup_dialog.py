import json
from dataclasses import replace
from pathlib import Path
from time import monotonic
from uuid import UUID

from PySide6.QtCore import QByteArray, QProcess, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkReply,
    QNetworkRequest,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from audio_manager.models import AudioMetadata, AudioTrack
from audio_manager.table_styles import apply_audio_table_style
from audio_manager.musicbrainz import (
    MetadataCandidate,
    build_recording_search_url,
    parse_recording_results,
)
from audio_manager.fingerprint_lookup import (
    AudioFingerprint,
    build_acoustid_lookup_body,
    find_fpcalc,
    parse_acoustid_results,
    parse_fpcalc_output,
)


class _ScoreTableWidgetItem(QTableWidgetItem):
    def __init__(self, score: int, candidate_index: int) -> None:
        super().__init__(f"{score}%")
        self._score = score
        self.setData(Qt.ItemDataRole.UserRole, candidate_index)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _ScoreTableWidgetItem):
            return self._score < other._score
        return super().__lt__(other)


class MetadataLookupDialog(QDialog):
    _last_request_at = 0.0
    _last_acoustid_request_at = 0.0
    target_changed = Signal(object)
    apply_requested = Signal(str, object)

    def __init__(
        self,
        title: str,
        artist: str,
        tracks: list[AudioTrack],
        current_path: str,
        parent: QWidget | None = None,
        acoustid_client_key: str = "",
        acoustid_user_key: str = "",
        fpcalc_path: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Search Online Metadata")
        self.resize(900, 600)
        self._tracks = list(tracks)
        self._index = next(
            (index for index, track in enumerate(self._tracks) if track.path == current_path),
            -1,
        )
        if self._index < 0:
            raise ValueError("The active file was not found in the track list.")
        self._candidates: list[MetadataCandidate] = []
        self._selected_candidate: MetadataCandidate | None = None
        self._reply: QNetworkReply | None = None
        self._reply_kind: str | None = None
        self._fingerprint_process: QProcess | None = None
        self._cooldown_active = False
        self._candidate_applied = False
        self._has_applied = False
        self._acoustid_client_key = acoustid_client_key.strip()
        self._acoustid_user_key = acoustid_user_key.strip()
        self._fpcalc_path = fpcalc_path.strip()
        self._cover_reply: QNetworkReply | None = None
        self._cover_artwork_data: bytes | None = None
        self._network = QNetworkAccessManager(self)

        self.title_input = QLineEdit(title)
        self.artist_input = QLineEdit(artist)
        self.search_button = QPushButton("Search")
        self.search_button.clicked.connect(self._search)
        self.title_input.returnPressed.connect(self._search)
        self.artist_input.returnPressed.connect(self._search)
        self.fingerprint_button = QPushButton("Identify by Audio")
        self.fingerprint_button.setToolTip(
            "Create a local audio fingerprint and search AcoustID"
        )
        self.fingerprint_button.clicked.connect(self._identify_by_audio)

        self.previous_file_button = QPushButton("◀ Previous")
        self.previous_file_button.setToolTip("Previous file")
        self.previous_file_button.setFixedWidth(76)
        self.previous_file_button.clicked.connect(lambda: self._navigate_file(-1))
        self.next_file_button = QPushButton("Next ▶")
        self.next_file_button.setToolTip("Next file")
        self.next_file_button.setFixedWidth(76)
        self.next_file_button.clicked.connect(lambda: self._navigate_file(1))
        self.target_label = QLabel()
        self.target_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.target_label.setToolTip(self.current_path)
        navigation = QHBoxLayout()
        navigation.addWidget(self.previous_file_button)
        navigation.addWidget(self.target_label, 1)
        navigation.addWidget(self.next_file_button)

        inputs = QGridLayout()
        inputs.addWidget(QLabel("Title"), 0, 0)
        inputs.addWidget(self.title_input, 0, 1)
        inputs.addWidget(QLabel("Artist"), 1, 0)
        inputs.addWidget(self.artist_input, 1, 1)
        search_buttons = QVBoxLayout()
        search_buttons.addWidget(self.search_button)
        search_buttons.addWidget(self.fingerprint_button)
        inputs.addLayout(search_buttons, 0, 2, 2, 1)

        self.results = QTableWidget(0, 5)
        self.results.setHorizontalHeaderLabels(
            ("Score", "Title", "Artist", "Album", "Year")
        )
        self.results.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.results.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        apply_audio_table_style(self.results)
        self.results.verticalHeader().setVisible(False)
        self.results.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.results.horizontalHeader().setStretchLastSection(True)
        self.results.horizontalHeader().setSortIndicatorShown(True)
        self.results.setSortingEnabled(True)
        self.results.sortItems(0, Qt.SortOrder.DescendingOrder)
        self.results.itemSelectionChanged.connect(self._candidate_selected)

        preview = QGroupBox("Tag Preview")
        preview_form = QFormLayout(preview)
        self.preview_fields: dict[str, QLabel] = {}
        for field in ("Title", "Artist", "Album", "Year", "Genre"):
            label = QLabel("Select a result to preview its tags.")
            label.setWordWrap(True)
            self.preview_fields[field] = label
            preview_form.addRow(field, label)
        self.cover_artwork_preview = QLabel("No cover artwork available")
        self.cover_artwork_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_artwork_preview.setFixedSize(144, 144)
        self.cover_artwork_preview.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); }"
        )
        self.use_cover_artwork_checkbox = QCheckBox(
            "Apply this cover with the tags"
        )
        self.use_cover_artwork_checkbox.setEnabled(False)
        artwork_layout = QHBoxLayout()
        artwork_layout.addWidget(self.cover_artwork_preview)
        artwork_layout.addWidget(self.use_cover_artwork_checkbox)
        artwork_layout.addStretch(1)
        preview_form.addRow("Artwork", artwork_layout)

        self.status_label = QLabel(
            "A search is sent only when you click Search. "
            "MusicBrainz receives the title and artist, never the audio file. "
            "Identify by Audio creates the fingerprint locally and sends only "
            "the fingerprint and duration to AcoustID."
        )
        self.status_label.setWordWrap(True)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.apply_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Ok
        )
        self.apply_button.setText("Apply to File")
        self.apply_button.setEnabled(False)
        self.apply_button.setAutoDefault(False)
        self.button_box.accepted.connect(self._apply_candidate)
        self.button_box.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(navigation)
        layout.addLayout(inputs)
        layout.addWidget(self.results)
        layout.addWidget(preview)
        layout.addWidget(self.status_label)
        layout.addWidget(self.button_box)
        self._update_target_label()
        self._update_navigation_buttons()
        self._update_search_button()

    @property
    def current_path(self) -> str:
        return self._tracks[self._index].path

    @property
    def current_track(self) -> AudioTrack:
        return self._tracks[self._index]

    @property
    def has_applied(self) -> bool:
        return self._has_applied

    @property
    def cover_artwork_to_apply(self) -> bytes | None:
        if self.use_cover_artwork_checkbox.isChecked():
            return self._cover_artwork_data
        return None

    def reject(self) -> None:
        process = self._fingerprint_process
        self._fingerprint_process = None
        if process is not None:
            process.kill()
            process.waitForFinished(1000)
            process.deleteLater()
        reply = self._reply
        self._reply = None
        self._reply_kind = None
        if reply is not None:
            reply.abort()
            reply.deleteLater()
        self._clear_cover_artwork()
        super().reject()

    def _search(self) -> None:
        if self._lookup_busy():
            return
        if not self._target_is_available():
            self.status_label.setText("This file is unavailable for metadata search.")
            return
        self._clear_candidates()
        try:
            url = build_recording_search_url(
                self.title_input.text(),
                self.artist_input.text(),
            )
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return

        elapsed_ms = int((monotonic() - MetadataLookupDialog._last_request_at) * 1000)
        if MetadataLookupDialog._last_request_at and elapsed_ms < 1000:
            remaining_ms = 1000 - elapsed_ms
            self.status_label.setText(
                f"Wait {remaining_ms / 1000:.1f} seconds before searching again."
            )
            self._cooldown_active = True
            QTimer.singleShot(remaining_ms, self._enable_search)
            self._update_search_button()
            return

        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(
            b"User-Agent",
            b"AudioLibraryManager/0.1.0 (Windows desktop music tag editor)",
        )
        request.setTransferTimeout(15000)
        MetadataLookupDialog._last_request_at = monotonic()
        self._reply_kind = "musicbrainz"
        self._reply = self._network.get(request)
        self._reply.finished.connect(self._reply_finished)
        self._update_navigation_buttons()
        self._update_search_button()
        self.title_input.setEnabled(False)
        self.artist_input.setEnabled(False)
        self.status_label.setText("Searching MusicBrainz…")

    def _identify_by_audio(self) -> None:
        if self._lookup_busy():
            return
        if not self._target_is_available():
            self.status_label.setText(
                "This file is unavailable for fingerprint identification."
            )
            return
        if not self._acoustid_client_key:
            self.status_label.setText(
                "Set an AcoustID application key in Tools > Preferences first."
            )
            return
        try:
            fpcalc_path = find_fpcalc(self._fpcalc_path)
        except FileNotFoundError as exc:
            self.status_label.setText(str(exc))
            return

        self._clear_candidates()
        process = QProcess(self)
        process.setProgram(fpcalc_path)
        process.setArguments(["-json", "-length", "120", self.current_path])
        process.finished.connect(
            lambda exit_code, exit_status, running=process: self._fpcalc_finished(
                running,
                exit_code,
                exit_status,
            )
        )
        process.errorOccurred.connect(
            lambda error, running=process: self._fpcalc_error(running, error)
        )
        self._fingerprint_process = process
        process.start()
        self.title_input.setEnabled(False)
        self.artist_input.setEnabled(False)
        self.status_label.setText("Generating fingerprint locally with fpcalc…")
        self._update_navigation_buttons()
        self._update_search_button()

    def _fpcalc_finished(
        self,
        process: QProcess,
        exit_code: int,
        exit_status: QProcess.ExitStatus,
    ) -> None:
        if self._fingerprint_process is not process:
            return
        self._fingerprint_process = None
        output = bytes(process.readAllStandardOutput().data())
        error_output = bytes(process.readAllStandardError().data()).decode(
            "utf-8",
            errors="replace",
        ).strip()
        process.deleteLater()
        self.title_input.setEnabled(True)
        self.artist_input.setEnabled(True)
        if exit_status != QProcess.ExitStatus.NormalExit or exit_code != 0:
            detail = error_output or f"fpcalc exited with code {exit_code}."
            self.status_label.setText(f"Could not fingerprint this file: {detail}")
            self._update_navigation_buttons()
            self._update_search_button()
            return
        try:
            fingerprint = parse_fpcalc_output(output)
        except ValueError as exc:
            self.status_label.setText(f"Could not fingerprint this file: {exc}")
            self._update_navigation_buttons()
            self._update_search_button()
            return
        self._request_acoustid_lookup(fingerprint)
        self._update_navigation_buttons()
        self._update_search_button()

    def _fpcalc_error(
        self,
        process: QProcess,
        error: QProcess.ProcessError,
    ) -> None:
        if (
            self._fingerprint_process is not process
            or error != QProcess.ProcessError.FailedToStart
        ):
            return
        self._fingerprint_process = None
        process.deleteLater()
        self.title_input.setEnabled(True)
        self.artist_input.setEnabled(True)
        self.status_label.setText(
            "Could not start fpcalc.exe. Check its location in Tools > Preferences."
        )
        self._update_navigation_buttons()
        self._update_search_button()

    def _request_acoustid_lookup(self, fingerprint: AudioFingerprint) -> None:
        elapsed_ms = int(
            (monotonic() - MetadataLookupDialog._last_acoustid_request_at) * 1000
        )
        if (
            MetadataLookupDialog._last_acoustid_request_at
            and elapsed_ms < 334
        ):
            remaining_ms = 334 - elapsed_ms
            self.status_label.setText(
                f"Wait {remaining_ms / 1000:.1f} seconds before the next "
                "AcoustID lookup."
            )
            self._cooldown_active = True
            QTimer.singleShot(remaining_ms, self._enable_search)
            self._update_search_button()
            return

        request = QNetworkRequest(QUrl("https://api.acoustid.org/v2/lookup"))
        request.setRawHeader(b"Acoustid-App-Key", self._acoustid_client_key.encode())
        if self._acoustid_user_key:
            request.setRawHeader(
                b"Acoustid-User-Key",
                self._acoustid_user_key.encode(),
            )
        request.setRawHeader(
            b"User-Agent",
            b"SORETAG/0.1.0 (Windows desktop music tag editor)",
        )
        request.setRawHeader(
            b"Content-Type",
            b"application/x-www-form-urlencoded",
        )
        request.setTransferTimeout(20000)
        self._reply_kind = "acoustid"
        self._reply = self._network.post(
            request,
            QByteArray(build_acoustid_lookup_body(fingerprint)),
        )
        self._reply.finished.connect(self._reply_finished)
        MetadataLookupDialog._last_acoustid_request_at = monotonic()
        self.status_label.setText("Searching AcoustID by audio fingerprint…")
        self._update_navigation_buttons()
        self._update_search_button()

    def _reply_finished(self) -> None:
        reply = self._reply
        if reply is None:
            return
        reply_kind = self._reply_kind
        self._reply = None
        self._reply_kind = None
        try:
            response_body = bytes(reply.readAll().data())
            if reply.error() != QNetworkReply.NetworkError.NoError:
                if reply_kind == "acoustid":
                    try:
                        parse_acoustid_results(json.loads(response_body))
                    except (UnicodeDecodeError, ValueError) as exc:
                        self.status_label.setText(
                            f"AcoustID lookup failed: {exc}"
                        )
                        return
                self.status_label.setText(
                    f"{'AcoustID lookup' if reply_kind == 'acoustid' else 'Search'} "
                    f"failed: {reply.errorString()}"
                )
                return
            status_code = reply.attribute(
                QNetworkRequest.Attribute.HttpStatusCodeAttribute
            )
            if status_code != 200:
                self.status_label.setText(
                    f"{'AcoustID' if reply_kind == 'acoustid' else 'MusicBrainz'} "
                    f"returned HTTP status {status_code}."
                )
                return
            payload = json.loads(response_body)
            if reply_kind == "acoustid":
                self._show_candidates(
                    parse_acoustid_results(payload),
                    source="AcoustID fingerprint",
                )
            else:
                self._show_candidates(parse_recording_results(payload))
        except (UnicodeDecodeError, ValueError) as exc:
            if reply_kind == "acoustid":
                self.status_label.setText(f"AcoustID lookup failed: {exc}")
            else:
                self.status_label.setText(f"Invalid metadata response: {exc}")
        finally:
            reply.deleteLater()
            self.title_input.setEnabled(True)
            self.artist_input.setEnabled(True)
            last_request_at = (
                MetadataLookupDialog._last_acoustid_request_at
                if reply_kind == "acoustid"
                else MetadataLookupDialog._last_request_at
            )
            interval_ms = 334 if reply_kind == "acoustid" else 1000
            remaining_ms = interval_ms - int(
                (monotonic() - last_request_at) * 1000
            )
            if remaining_ms > 0:
                self._cooldown_active = True
                QTimer.singleShot(remaining_ms, self._enable_search)
            else:
                self._enable_search()
            self._update_navigation_buttons()

    def _show_candidates(
        self,
        candidates: list[MetadataCandidate],
        source: str = "MusicBrainz",
    ) -> None:
        self.results.setSortingEnabled(False)
        self._clear_candidates()
        self._candidates = candidates
        for row, candidate in enumerate(candidates):
            self.results.insertRow(row)
            metadata = candidate.metadata
            values = (
                metadata.title,
                metadata.artist,
                metadata.album,
                metadata.year,
            )
            self.results.setItem(
                row,
                0,
                _ScoreTableWidgetItem(candidate.score, row),
            )
            for column, value in enumerate(values, start=1):
                self.results.setItem(row, column, QTableWidgetItem(value))
        self.results.setSortingEnabled(True)
        if candidates:
            self.status_label.setText(
                f"Found {len(candidates)} candidate(s) via {source}. "
                "Select a result to review its tags."
            )
        elif source == "AcoustID fingerprint":
            self.status_label.setText(
                "No fingerprint matches found. Try searching by title and artist."
            )
        else:
            self.status_label.setText(
                "No candidates found. Try a shorter title or artist name."
            )

    def _candidate_selected(self) -> None:
        rows = self.results.selectionModel().selectedRows()
        if not rows:
            self._selected_candidate = None
            self.apply_button.setEnabled(False)
            self._clear_cover_artwork()
            return
        row = rows[0].row()
        score_item = self.results.item(row, 0)
        if score_item is None:
            return
        candidate_index = score_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(candidate_index, int) or not 0 <= candidate_index < len(
            self._candidates
        ):
            return
        candidate = self._candidates[candidate_index]
        self._selected_candidate = candidate
        self._candidate_applied = False
        self._clear_cover_artwork()
        metadata = candidate.metadata
        values = (
            metadata.title,
            metadata.artist,
            metadata.album,
            metadata.year,
            metadata.genre,
        )
        for field, value in zip(self.preview_fields.values(), values):
            field.setText(value or "(not available; existing tag will be kept)")
        self.apply_button.setEnabled(self._target_is_available())
        if candidate.release_id:
            self._fetch_cover_artwork(candidate)

    def _fetch_cover_artwork(self, candidate: MetadataCandidate) -> None:
        try:
            release_id = str(UUID(candidate.release_id))
        except ValueError:
            return
        request = QNetworkRequest(
            QUrl(
                f"https://coverartarchive.org/release/{release_id}/front-250"
            )
        )
        request.setRawHeader(
            b"User-Agent",
            b"SORETAG/0.1.0 (Windows desktop music tag editor)",
        )
        request.setTransferTimeout(15000)
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
        )
        reply = self._network.get(request)
        self._cover_reply = reply
        reply.finished.connect(
            lambda: self._cover_artwork_reply_finished(reply, candidate.recording_id)
        )

    def _cover_artwork_reply_finished(
        self,
        reply: QNetworkReply,
        recording_id: str,
    ) -> None:
        if self._cover_reply is not reply:
            reply.deleteLater()
            return
        self._cover_reply = None
        try:
            if (
                reply.error() != QNetworkReply.NetworkError.NoError
                or self._selected_candidate is None
                or self._selected_candidate.recording_id != recording_id
            ):
                return
            artwork_data = bytes(reply.readAll().data())
            pixmap = QPixmap()
            if not artwork_data or not pixmap.loadFromData(artwork_data):
                return
            self._cover_artwork_data = artwork_data
            self.cover_artwork_preview.setPixmap(
                pixmap.scaled(
                    self.cover_artwork_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.cover_artwork_preview.setText("")
            self.use_cover_artwork_checkbox.setEnabled(True)
            self.use_cover_artwork_checkbox.setChecked(True)
        finally:
            reply.deleteLater()

    def _clear_cover_artwork(self) -> None:
        reply = self._cover_reply
        self._cover_reply = None
        if reply is not None:
            reply.abort()
            reply.deleteLater()
        self._cover_artwork_data = None
        self.cover_artwork_preview.setPixmap(QPixmap())
        self.cover_artwork_preview.setText("No cover artwork available")
        self.use_cover_artwork_checkbox.setChecked(False)
        self.use_cover_artwork_checkbox.setEnabled(False)

    def _apply_candidate(self) -> None:
        if self._selected_candidate is not None and not self._candidate_applied:
            self.apply_requested.emit(self.current_path, self._selected_candidate)

    def _clear_candidates(self) -> None:
        self._clear_cover_artwork()
        self._candidates = []
        self._selected_candidate = None
        self._candidate_applied = False
        self.results.setRowCount(0)
        self.apply_button.setEnabled(False)
        for field in self.preview_fields.values():
            field.setText("Select a result to preview its tags.")

    def _enable_search(self) -> None:
        self._cooldown_active = False
        self._update_search_button()

    def _navigate_file(self, offset: int) -> None:
        if self._lookup_busy():
            return
        next_index = self._index + offset
        if not 0 <= next_index < len(self._tracks):
            return
        self._index = next_index
        track = self.current_track
        self._clear_candidates()
        self.title_input.setText(track.metadata.title)
        self.artist_input.setText(track.metadata.artist)
        self._update_target_label()
        self._update_navigation_buttons()
        self._update_search_button()
        if self._target_is_available():
            self.status_label.setText(
                "Click Search to find metadata for the active file."
            )
        else:
            self.status_label.setText(
                "This file is unavailable. Use Previous or Next to continue."
            )
        self.target_changed.emit(track)

    def _update_target_label(self) -> None:
        track = self.current_track
        title = track.metadata.title or Path(track.path).name
        self.target_label.setText(
            f"File {self._index + 1} of {len(self._tracks)}: {title}"
        )
        self.target_label.setToolTip(track.path)

    def _update_navigation_buttons(self) -> None:
        can_navigate = not self._lookup_busy()
        self.previous_file_button.setEnabled(can_navigate and self._index > 0)
        self.next_file_button.setEnabled(
            can_navigate and self._index < len(self._tracks) - 1
        )

    def _update_search_button(self) -> None:
        can_search = not self._lookup_busy() and not self._cooldown_active
        self.search_button.setEnabled(can_search and self._target_is_available())
        self.fingerprint_button.setEnabled(
            can_search and self._target_is_available()
        )

    def _lookup_busy(self) -> bool:
        return self._reply is not None or self._fingerprint_process is not None

    def _target_is_available(self) -> bool:
        track = self.current_track
        return not track.missing and Path(track.path).is_file()

    def update_current_path(self, path: str) -> None:
        self._tracks[self._index] = replace(self.current_track, path=path)
        self._update_target_label()

    def mark_applied(self, metadata: AudioMetadata, path: str | None = None) -> None:
        self._tracks[self._index] = replace(
            self.current_track,
            path=path or self.current_path,
            metadata=metadata,
        )
        self._has_applied = True
        self.title_input.setText(metadata.title)
        self.artist_input.setText(metadata.artist)
        self._candidate_applied = True
        self.apply_button.setEnabled(False)
        self._update_target_label()
        self.status_label.setText(
            f"Metadata applied to {Path(self.current_path).name}. "
            "Select the next file to continue."
        )

