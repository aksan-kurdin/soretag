from __future__ import annotations

import os
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from mutagen import File as MutagenFile
from mutagen import MutagenError
from PySide6.QtCore import QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent, QColor, QImage, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollBar,
    QSizePolicy,
    QSplitter,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from audio_manager.catalog import Catalog
from audio_manager.ffmpeg_player import (
    AudioSegment,
    FFmpegAudioPlayer,
    PlaybackState,
    build_segment_filter,
)


@dataclass(frozen=True)
class EditSnapshot:
    segments: tuple[AudioSegment, ...]
    selection_start_ms: int
    selection_end_ms: int


def cut_timeline_segments(
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
    start_ms: int,
    end_ms: int,
) -> tuple[AudioSegment, ...]:
    duration_ms = sum(
        segment_end - segment_start
        for segment_start, segment_end in segments
    )
    if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
        raise ValueError("Select a valid range within the edited audio.")
    if end_ms - start_ms >= duration_ms:
        raise ValueError("A cut cannot remove the entire audio file.")

    kept_segments: list[AudioSegment] = []
    timeline_position = 0
    for segment_start, segment_end in segments:
        segment_duration = segment_end - segment_start
        timeline_end = timeline_position + segment_duration
        left_end = min(timeline_end, start_ms)
        if left_end > timeline_position:
            kept_segments.append(
                (segment_start, segment_start + left_end - timeline_position)
            )
        right_start = max(timeline_position, end_ms)
        if timeline_end > right_start:
            kept_segments.append(
                (segment_start + right_start - timeline_position, segment_end)
            )
        timeline_position = timeline_end

    return tuple(
        (segment_start, segment_end)
        for segment_start, segment_end in kept_segments
        if segment_end > segment_start
    )


def keep_timeline_segments(
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
    start_ms: int,
    end_ms: int,
) -> tuple[AudioSegment, ...]:
    duration_ms = sum(segment_end - segment_start for segment_start, segment_end in segments)
    if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
        raise ValueError("Select a valid range within the edited audio.")

    kept_segments: list[AudioSegment] = []
    timeline_position = 0
    for segment_start, segment_end in segments:
        timeline_end = timeline_position + segment_end - segment_start
        overlap_start = max(timeline_position, start_ms)
        overlap_end = min(timeline_end, end_ms)
        if overlap_end > overlap_start:
            kept_segments.append(
                (
                    segment_start + overlap_start - timeline_position,
                    segment_start + overlap_end - timeline_position,
                )
            )
        timeline_position = timeline_end

    if not kept_segments:
        raise ValueError("The selection does not contain any audio.")
    return tuple(kept_segments)


def compose_waveform(
    source_image: QImage,
    source_duration_ms: int,
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
) -> QImage:
    edited_duration_ms = sum(
        segment_end - segment_start for segment_start, segment_end in segments
    )
    if source_image.isNull() or source_duration_ms <= 0 or edited_duration_ms <= 0:
        raise ValueError("A waveform and non-empty audio segments are required.")

    edited_image = QImage(source_image.size(), QImage.Format.Format_ARGB32_Premultiplied)
    edited_image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(edited_image)
    output_position = 0
    for segment_start, segment_end in segments:
        segment_duration = segment_end - segment_start
        source_left = source_image.width() * segment_start / source_duration_ms
        source_width = source_image.width() * segment_duration / source_duration_ms
        output_left = edited_image.width() * output_position / edited_duration_ms
        output_width = edited_image.width() * segment_duration / edited_duration_ms
        painter.drawImage(
            QRectF(output_left, 0, output_width, edited_image.height()),
            source_image,
            QRectF(source_left, 0, source_width, source_image.height()),
        )
        output_position += segment_duration
    painter.end()
    return edited_image


def build_waveform_arguments(source: str) -> list[str]:
    return [
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        source,
        "-vn",
        "-filter_complex",
        "showwavespic=s=1600x180:colors=0x58a6ff",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
    ]


def render_waveform(source: str) -> QImage:
    result = subprocess.run(
        [get_ffmpeg_executable(), *build_waveform_arguments(source)],
        capture_output=True,
        creationflags=_no_console_window(),
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(detail or "FFmpeg could not generate the waveform.")
    image = QImage()
    if not image.loadFromData(result.stdout, "PNG"):
        raise RuntimeError("FFmpeg returned an invalid waveform image.")
    return image


def get_ffmpeg_executable() -> str:
    from imageio_ffmpeg import get_ffmpeg_exe

    return get_ffmpeg_exe()


def _no_console_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def timestamped_copy_path(
    source: str | Path,
    output_folder: str | Path,
    timestamp: str | None = None,
) -> Path:
    source_path = Path(source)
    folder = Path(output_folder)
    timestamp = timestamp or datetime.now().strftime("%Y%m%d%H%M%S")
    base_name = f"{source_path.stem}_{timestamp}"
    candidate = folder / f"{base_name}.mp3"
    counter = 2
    while candidate.exists():
        candidate = folder / f"{base_name}_{counter}.mp3"
        counter += 1
    return candidate


def export_mp3_segment(
    source: str | Path,
    start_ms: int,
    end_ms: int,
    destination: str | Path,
    replace_original: bool,
) -> Path:
    if end_ms <= start_ms:
        raise ValueError("selection end must be later than its start.")
    return export_mp3_segments(
        source,
        ((start_ms, end_ms),),
        destination,
        replace_original,
    )


def export_mp3_segments(
    source: str | Path,
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
    destination: str | Path,
    replace_original: bool,
) -> Path:
    source_path = Path(source)
    destination_path = Path(destination)
    if source_path.suffix.lower() != ".mp3":
        raise ValueError("Only MP3 files can be edited.")
    if not segments:
        raise ValueError("At least one audio segment is required.")
    build_segment_filter(segments)
    if not source_path.is_file():
        raise FileNotFoundError(f"Source file not found: {source_path}")
    if not destination_path.parent.is_dir():
        raise FileNotFoundError(
            f"Output folder does not exist: {destination_path.parent}"
        )
    if not replace_original and destination_path.exists():
        raise FileExistsError(f"Output file already exists: {destination_path}")

    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{source_path.stem}_",
        suffix=".mp3",
        dir=str(destination_path.parent),
    )
    os.close(handle)
    temporary_path = Path(temporary_name)
    try:
        arguments = [
            get_ffmpeg_executable(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(source_path),
            "-filter_complex",
            build_segment_filter(segments),
            "-map",
            "[output]",
            "-map_metadata",
            "0",
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "2",
            "-id3v2_version",
            "3",
            str(temporary_path),
        ]
        result = subprocess.run(
            arguments,
            capture_output=True,
            text=True,
            creationflags=_no_console_window(),
            check=False,
        )
        if result.returncode:
            detail = result.stderr.strip()
            raise RuntimeError(detail or "FFmpeg could not export the MP3 segment.")
        if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty output file.")
        output_audio = MutagenFile(str(temporary_path))
        if output_audio is None or output_audio.info is None:
            raise RuntimeError("The exported file is not a readable MP3.")

        if replace_original:
            os.replace(temporary_path, destination_path)
        else:
            os.rename(temporary_path, destination_path)
        return destination_path
    finally:
        temporary_path.unlink(missing_ok=True)


class WaveformWorker(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, source: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.source = source

    def run(self) -> None:
        try:
            self.loaded.emit(render_waveform(self.source))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.failed.emit(str(exc))


class MP3ExportWorker(QThread):
    completed = Signal(str, int)
    failed = Signal(str)

    def __init__(
        self,
        source: str,
        segments: tuple[AudioSegment, ...],
        destination: str,
        replace_original: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.source = source
        self.segments = segments
        self.destination = destination
        self.replace_original = replace_original

    def run(self) -> None:
        try:
            output = export_mp3_segments(
                self.source,
                self.segments,
                self.destination,
                self.replace_original,
            )
            audio = MutagenFile(str(output))
            if audio is None or audio.info is None:
                raise RuntimeError("The exported MP3 is not readable.")
            duration_ms = round(audio.info.length * 1000)
            if duration_ms <= 0:
                raise RuntimeError("The exported MP3 has no playable duration.")
        except (
            FileExistsError,
            FileNotFoundError,
            MutagenError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            self.failed.emit(str(exc))
        else:
            self.completed.emit(str(output), duration_ms)


class WaveformWidget(QWidget):
    selectionChanged = Signal(int, int)
    seekRequested = Signal(int)
    viewChanged = Signal(int, int, float)
    MAX_ZOOM = 32.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self._duration_ms = 0
        self._start_ms = 0
        self._end_ms = 0
        self._has_selection = False
        self._playhead_ms: int | None = None
        self._drag_start: int | None = None
        self._drag_start_x: float | None = None
        self._drag_moved = False
        self._zoom_factor = 1.0
        self._view_start_ms = 0
        self.setMinimumHeight(130)
        self.setMouseTracking(True)
        self.setToolTip("Drag across the waveform to select a segment.")

    @property
    def zoom_factor(self) -> float:
        return self._zoom_factor

    @property
    def has_waveform(self) -> bool:
        return self._duration_ms > 0 and not self._image.isNull()

    @property
    def has_selection(self) -> bool:
        return self._has_selection

    @property
    def playhead_ms(self) -> int | None:
        return self._playhead_ms

    @property
    def view_range(self) -> tuple[int, int]:
        if not self._duration_ms:
            return 0, 0
        visible_duration = min(
            self._duration_ms,
            max(1, round(self._duration_ms / self._zoom_factor)),
        )
        maximum_start = self._duration_ms - visible_duration
        start_ms = max(0, min(self._view_start_ms, maximum_start))
        return start_ms, start_ms + visible_duration

    def set_waveform(self, image: QImage, duration_ms: int) -> None:
        self._image = image
        self._duration_ms = max(0, duration_ms)
        self._zoom_factor = 1.0
        self._view_start_ms = 0
        self._start_ms = 0
        self._end_ms = 0
        self._has_selection = False
        self._playhead_ms = None
        self._emit_view_changed()
        self.update()

    def set_playhead(self, position_ms: int | None) -> None:
        if position_ms is None or not self._duration_ms:
            self._playhead_ms = None
        else:
            self._playhead_ms = max(0, min(position_ms, self._duration_ms))
        self.update()

    def zoom_in(self) -> None:
        self._set_zoom_factor(min(self.MAX_ZOOM, self._zoom_factor * 2))

    def zoom_out(self) -> None:
        self._set_zoom_factor(max(1.0, self._zoom_factor / 2))

    def fit_all(self) -> None:
        self._zoom_factor = 1.0
        self._view_start_ms = 0
        self._emit_view_changed()
        self.update()

    def set_view_position(self, position: float) -> None:
        if not self._duration_ms:
            return
        start_ms, end_ms = self.view_range
        maximum_start = self._duration_ms - (end_ms - start_ms)
        position = max(0.0, min(1.0, position))
        self._view_start_ms = round(maximum_start * position)
        self._emit_view_changed()
        self.update()

    def ensure_selection_visible(self) -> None:
        start_ms, end_ms = self.view_range
        if self._start_ms < start_ms:
            self._view_start_ms = self._start_ms
        elif self._end_ms > end_ms:
            visible_duration = end_ms - start_ms
            self._view_start_ms = self._end_ms - visible_duration
        else:
            return
        self._clamp_view_start()
        self._emit_view_changed()
        self.update()

    def _set_zoom_factor(self, factor: float) -> None:
        if not self._duration_ms or factor == self._zoom_factor:
            return
        if self._has_selection:
            anchor_ms = (self._start_ms + self._end_ms) // 2
        elif self._playhead_ms is not None:
            anchor_ms = self._playhead_ms
        else:
            anchor_ms = self._duration_ms // 2
        self._zoom_factor = factor
        visible_duration = max(1, round(self._duration_ms / factor))
        self._view_start_ms = anchor_ms - visible_duration // 2
        self._clamp_view_start()
        self._emit_view_changed()
        self.update()

    def _clamp_view_start(self) -> None:
        if not self._duration_ms:
            self._view_start_ms = 0
            return
        visible_duration = min(
            self._duration_ms,
            max(1, round(self._duration_ms / self._zoom_factor)),
        )
        self._view_start_ms = max(
            0,
            min(self._view_start_ms, self._duration_ms - visible_duration),
        )

    def _emit_view_changed(self) -> None:
        start_ms, end_ms = self.view_range
        self.viewChanged.emit(start_ms, end_ms - start_ms, self._zoom_factor)

    def set_selection(self, start_ms: int, end_ms: int, emit: bool = False) -> None:
        if not self._duration_ms:
            self._start_ms = 0
            self._end_ms = 0
            self._has_selection = False
            self.update()
            return
        start_ms = max(0, min(start_ms, self._duration_ms - 1))
        end_ms = max(start_ms + 1, min(end_ms, self._duration_ms))
        self._start_ms = start_ms
        self._end_ms = end_ms
        self._has_selection = True
        self._playhead_ms = start_ms
        self.update()
        if emit:
            self.selectionChanged.emit(start_ms, end_ms)

    def clear_selection(self, playhead_ms: int | None = None) -> None:
        self._has_selection = False
        if playhead_ms is not None:
            self.set_playhead(playhead_ms)
        else:
            self.update()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#20242c"))
        if self._image.isNull():
            painter.setPen(QColor("#c9d1d9"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Select an MP3 track in the library list to load its waveform.",
            )
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if not self._duration_ms:
            painter.drawImage(self.rect(), self._image)
            return
        view_start_ms, view_end_ms = self.view_range
        view_duration = view_end_ms - view_start_ms
        image_left = self._image.width() * view_start_ms / self._duration_ms
        image_width = self._image.width() * view_duration / self._duration_ms
        painter.drawImage(
            QRectF(self.rect()),
            self._image,
            QRectF(image_left, 0, image_width, self._image.height()),
        )
        if self._has_selection:
            left = self.width() * (self._start_ms - view_start_ms) / view_duration
            right = self.width() * (self._end_ms - view_start_ms) / view_duration
            clipped_left = max(0, min(self.width(), int(left)))
            clipped_right = max(0, min(self.width(), int(right)))
            if clipped_right > clipped_left:
                painter.fillRect(
                    clipped_left,
                    0,
                    clipped_right - clipped_left,
                    self.height(),
                    QColor(55, 125, 220, 75),
                )
            painter.setPen(QPen(QColor("#8cc8ff"), 2))
            if view_start_ms <= self._start_ms <= view_end_ms:
                painter.drawLine(clipped_left, 0, clipped_left, self.height())
            if view_start_ms <= self._end_ms <= view_end_ms:
                painter.drawLine(clipped_right, 0, clipped_right, self.height())
        if (
            self._playhead_ms is not None
            and view_start_ms <= self._playhead_ms <= view_end_ms
        ):
            playhead_x = round(
                self.width()
                * (self._playhead_ms - view_start_ms)
                / view_duration
            )
            painter.setPen(QPen(QColor("#ff6b6b"), 2))
            painter.drawLine(playhead_x, 0, playhead_x, self.height())

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration_ms:
            self._drag_start = self._position_from_x(event.position().x())
            self._drag_start_x = event.position().x()
            self._drag_moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_start is not None:
            if (
                self._drag_start_x is not None
                and abs(event.position().x() - self._drag_start_x) >= 3
            ):
                self._drag_moved = True
            if self._drag_moved:
                self._update_drag_selection(
                    self._position_from_x(event.position().x())
                )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            position_ms = self._position_from_x(event.position().x())
            if self._drag_moved:
                self._update_drag_selection(position_ms)
            else:
                self.clear_selection(position_ms)
                self.seekRequested.emit(position_ms)
            self._drag_start = None
            self._drag_start_x = None
            self._drag_moved = False
        super().mouseReleaseEvent(event)

    def _position_from_x(self, x: float) -> int:
        if self.width() <= 0:
            return 0
        ratio = max(0.0, min(1.0, x / self.width()))
        view_start_ms, view_end_ms = self.view_range
        return round(view_start_ms + ratio * (view_end_ms - view_start_ms))

    def _update_drag_selection(self, position_ms: int) -> None:
        if self._drag_start is None:
            return
        start_ms = min(self._drag_start, position_ms)
        end_ms = max(self._drag_start, position_ms)
        if end_ms == start_ms:
            if end_ms < self._duration_ms:
                end_ms += 1
            else:
                start_ms -= 1
        self.set_selection(start_ms, end_ms, emit=True)


class MP3TrackEditor(QGroupBox):
    sourceDeleted = Signal(str)
    sourceWillBeModified = Signal(str)
    trackChanged = Signal(str)
    busyChanged = Signal()

    def __init__(self, catalog: Catalog, parent: QWidget | None = None) -> None:
        super().__init__("No MP3 selected", parent)
        self.catalog = catalog
        self.source: Path | None = None
        self.duration_ms = 0
        self._source_duration_ms = 0
        self._segments: tuple[AudioSegment, ...] = ()
        self._saved_segments: tuple[AudioSegment, ...] = ()
        self._undo_stack: list[EditSnapshot] = []
        self._original_waveform = QImage()
        self._current_waveform = QImage()
        self._has_unsaved_edits = False
        self._pending_replace_original = False
        self._waveform_worker: WaveformWorker | None = None
        self._export_worker: MP3ExportWorker | None = None
        self._play_end_ms: int | None = None
        self._updating_range = False

        self.source_label = QLabel("No MP3 file loaded.")
        self.source_label.setWordWrap(True)
        self.source_label.setToolTip("")
        self.play_button = self._standard_icon_button(
            QStyle.StandardPixmap.SP_MediaPlay,
            "Play selected audio",
        )
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self._play)
        self.clear_selection_button = self._icon_button(
            "×",
            "Clear selection",
        )
        self.clear_selection_button.setEnabled(False)
        self.clear_selection_button.clicked.connect(self._clear_selection)
        self.stop_button = self._standard_icon_button(
            QStyle.StandardPixmap.SP_MediaStop,
            "Stop playback",
        )
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_and_reset_cursor)
        self.mute_button = self._standard_icon_button(
            QStyle.StandardPixmap.SP_MediaVolume,
            "Mute",
        )
        self.mute_button.setCheckable(True)
        self.mute_button.setEnabled(False)
        self.mute_button.toggled.connect(self._set_muted)
        self.delete_button = self._standard_icon_button(
            QStyle.StandardPixmap.SP_TrashIcon,
            "Delete source",
        )
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self._delete_source)

        self.waveform = WaveformWidget()
        self.waveform.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.waveform.seekRequested.connect(self._waveform_seek_requested)
        self.zoom_in_button = self._icon_button("+", "Zoom In")
        self.zoom_in_button.clicked.connect(self.waveform.zoom_in)
        self.zoom_out_button = self._icon_button("−", "Zoom Out")
        self.zoom_out_button.clicked.connect(self.waveform.zoom_out)
        self.fit_all_button = self._icon_button("↔", "Fit All")
        self.fit_all_button.clicked.connect(self.waveform.fit_all)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setFixedWidth(
            self.zoom_label.fontMetrics().horizontalAdvance("3200%") + 4
        )
        self.waveform_scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.waveform_scroll.setRange(0, 1000)
        self.waveform_scroll.setEnabled(False)
        self.waveform_scroll.setMinimumWidth(0)
        self.waveform_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.waveform_scroll.valueChanged.connect(
            lambda value: self.waveform.set_view_position(value / 1000)
        )
        self.waveform.viewChanged.connect(self._update_zoom_controls)
        self.start_input = QDoubleSpinBox()
        self.end_input = QDoubleSpinBox()
        for field in (self.start_input, self.end_input):
            field.setDecimals(3)
            field.setSingleStep(0.1)
            field.setSuffix(" s")
            field.setEnabled(False)
            field.setFixedWidth(105)
        self.start_input.valueChanged.connect(self._range_input_changed)
        self.end_input.valueChanged.connect(self._range_input_changed)
        self.waveform.selectionChanged.connect(self._waveform_selection_changed)
        self.selection_length_label = QLabel("Selection length: 00:00.000")

        self.keep_button = self._standard_icon_button(
            QStyle.StandardPixmap.SP_DialogApplyButton,
            "Keep selection and discard audio outside it",
        )
        self.keep_button.setEnabled(False)
        self.keep_button.clicked.connect(self._keep_selection)
        self.cut_button = self._icon_button("✂", "Cut selection")
        self.cut_button.setEnabled(False)
        self.cut_button.clicked.connect(self._cut_selection)
        self.undo_button = self._icon_button("↶", "Undo last edit")
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(self._undo_cut)

        self.replace_radio = QRadioButton("Replace original")
        self.copy_radio = QRadioButton("Save timestamped copy")
        self.copy_radio.setChecked(True)
        self.replace_radio.setEnabled(False)
        self.copy_radio.setEnabled(False)
        self.save_button = QToolButton()
        self.save_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton)
        )
        self.save_button.setIconSize(QSize(16, 16))
        self.save_button.setFixedSize(28, 28)
        self.save_button.setAutoRaise(True)
        self.save_button.setToolTip("Save edited audio")
        self.save_button.setAccessibleName("Save edited audio")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save_edits)
        self.status_label = QLabel("Load an MP3 to begin editing.")
        self.status_label.setWordWrap(True)

        header = QHBoxLayout()
        header.addWidget(self.source_label, 1)
        header.addWidget(self.mute_button)
        header.addWidget(self.play_button)
        header.addWidget(self.stop_button)
        header.addWidget(self.keep_button)
        header.addWidget(self.cut_button)
        header.addWidget(self.clear_selection_button)
        header.addWidget(self.delete_button)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Start:"))
        controls.addWidget(self.start_input)
        controls.addWidget(QLabel("End:"))
        controls.addWidget(self.end_input)
        controls.addWidget(self.zoom_in_button)
        controls.addWidget(self.zoom_out_button)
        controls.addWidget(self.fit_all_button)
        controls.addWidget(self.zoom_label)
        controls.addWidget(self.waveform_scroll, 1)
        controls.addWidget(self.undo_button)

        save_row = QHBoxLayout()
        save_row.addWidget(self.replace_radio)
        save_row.addWidget(self.copy_radio)
        save_row.addStretch(1)
        save_row.addWidget(self.save_button)

        self.bottom_panel = QWidget()
        self.bottom_panel.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Fixed,
        )
        bottom_layout = QVBoxLayout(self.bottom_panel)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.addLayout(controls)
        bottom_layout.addWidget(self.selection_length_label)
        bottom_layout.addLayout(save_row)
        bottom_layout.addWidget(self.status_label)

        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.waveform, 1)
        layout.addWidget(self.bottom_panel)

        self.player = FFmpegAudioPlayer(self)
        self.player.positionChanged.connect(self._playback_position_changed)
        self.player.playbackStateChanged.connect(self._playback_state_changed)
        self.player.errorOccurred.connect(self._player_error)
        self._update_zoom_controls(0, 0, 1.0)
        self._update_edit_controls()

    def _icon_button(self, symbol: str, tooltip: str) -> QToolButton:
        button = QToolButton()
        button.setText(symbol)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setFixedSize(28, 28)
        button.setAutoRaise(True)
        return button

    def _standard_icon_button(
        self,
        icon: QStyle.StandardPixmap,
        tooltip: str,
    ) -> QToolButton:
        button = QToolButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setFixedSize(28, 28)
        button.setAutoRaise(True)
        return button

    @property
    def is_busy(self) -> bool:
        return self._waveform_worker is not None or self._export_worker is not None

    def load_file(self, path: str) -> None:
        if self.is_busy:
            raise RuntimeError(
                "Wait for the current operation to finish before loading another file."
            )
        source = Path(path)
        if source.suffix.lower() != ".mp3":
            raise ValueError("Only MP3 files can be loaded.")
        if not source.is_file():
            raise FileNotFoundError(f"File not found: {source}")
        audio = MutagenFile(str(source))
        if audio is None or audio.info is None:
            raise ValueError("The selected file is not a readable MP3.")
        duration_ms = round(audio.info.length * 1000)
        if duration_ms <= 0:
            raise ValueError("The MP3 file has no playable duration.")

        self._stop_playback()
        self.source = source.resolve()
        self.duration_ms = duration_ms
        self._source_duration_ms = duration_ms
        self._segments = ((0, duration_ms),)
        self._saved_segments = self._segments
        self._undo_stack.clear()
        self._original_waveform = QImage()
        self._current_waveform = QImage()
        self._has_unsaved_edits = False
        track = self.catalog.get_track(str(self.source))
        title = track.metadata.title.strip() if track is not None else ""
        self.setTitle(title or self.source.stem)
        self.setToolTip(str(self.source))
        self.source_label.setText(self.source.name)
        self.source_label.setToolTip(str(self.source))
        self.waveform.set_waveform(QImage(), self.duration_ms)
        self.start_input.setRange(0.0, max(0.0, (duration_ms - 1) / 1000))
        self.end_input.setRange(0.0, duration_ms / 1000)
        self._updating_range = True
        self.start_input.setValue(0.0)
        self.end_input.setValue(0.0)
        self._updating_range = False
        self.replace_radio.setEnabled(True)
        self.copy_radio.setEnabled(True)
        self.start_input.setEnabled(True)
        self.end_input.setEnabled(True)
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.mute_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        self._update_edit_controls()
        self._update_selection_length()
        self.status_label.setText("Loading waveform…")
        self._load_waveform()

    def _load_waveform(self) -> None:
        if self.source is None:
            return
        self.delete_button.setEnabled(False)
        self._waveform_worker = WaveformWorker(str(self.source), self)
        self._waveform_worker.loaded.connect(self._waveform_loaded)
        self._waveform_worker.failed.connect(self._waveform_failed)
        self._waveform_worker.finished.connect(self._waveform_finished)
        self._waveform_worker.start()
        self.busyChanged.emit()

    def _waveform_loaded(self, image: QImage) -> None:
        if self.source is None:
            return
        self._original_waveform = image
        self._current_waveform = image
        self.waveform.set_waveform(image, self.duration_ms)
        self.status_label.setText("Drag on the waveform or edit Start and End.")
        self._update_edit_controls()

    def _waveform_failed(self, error: str) -> None:
        self.status_label.setText(f"Waveform could not be loaded: {error}")

    def _waveform_finished(self) -> None:
        worker = self._waveform_worker
        self._waveform_worker = None
        if worker:
            worker.deleteLater()
        has_source = self.source is not None
        not_exporting = self._export_worker is None
        self.delete_button.setEnabled(has_source and not_exporting)
        self._update_edit_controls()
        self.busyChanged.emit()

    def _waveform_selection_changed(self, start_ms: int, end_ms: int) -> None:
        if self._updating_range:
            return
        if self.player.playbackState() != PlaybackState.StoppedState:
            self._stop_playback()
        self._updating_range = True
        self.start_input.setValue(start_ms / 1000)
        self.end_input.setValue(end_ms / 1000)
        self._updating_range = False
        self.waveform.set_playhead(start_ms)
        self._update_selection_length()
        self._update_edit_controls()

    def _range_input_changed(self, _value: float) -> None:
        if self._updating_range or not self.duration_ms:
            return
        if self.player.playbackState() != PlaybackState.StoppedState:
            self._stop_playback()
        start_ms = round(self.start_input.value() * 1000)
        end_ms = round(self.end_input.value() * 1000)
        if end_ms <= start_ms:
            if self.sender() == self.start_input:
                end_ms = min(self.duration_ms, start_ms + 1)
                self._updating_range = True
                self.end_input.setValue(end_ms / 1000)
                self._updating_range = False
            else:
                start_ms = max(0, end_ms - 1)
                self._updating_range = True
                self.start_input.setValue(start_ms / 1000)
                self._updating_range = False
        self.waveform.set_selection(start_ms, end_ms)
        self.waveform.ensure_selection_visible()
        self._update_selection_length()
        self._update_edit_controls()

    def _update_selection_length(self) -> None:
        if not self.waveform.has_selection:
            self.selection_length_label.setText("Selection length: 00:00.000")
            return
        start_ms = round(self.start_input.value() * 1000)
        end_ms = round(self.end_input.value() * 1000)
        self.selection_length_label.setText(
            f"Selection length: {self._format_time(max(0, end_ms - start_ms))}"
        )

    def _update_edit_controls(self) -> None:
        has_source = self.source is not None
        has_waveform = self.waveform.has_waveform
        selection_start = round(self.start_input.value() * 1000)
        selection_end = round(self.end_input.value() * 1000)
        can_cut = (
            has_waveform
            and self.waveform.has_selection
            and selection_end > selection_start
            and selection_end - selection_start < self.duration_ms
        )
        can_keep = (
            has_waveform
            and self.waveform.has_selection
            and selection_end > selection_start
            and selection_end <= self.duration_ms
            and not (selection_start == 0 and selection_end == self.duration_ms)
        )
        self.cut_button.setEnabled(can_cut and not self.is_busy)
        self.keep_button.setEnabled(can_keep and not self.is_busy)
        self.clear_selection_button.setEnabled(
            has_source and self.waveform.has_selection and not self.is_busy
        )
        self.undo_button.setEnabled(bool(self._undo_stack) and not self.is_busy)
        self.save_button.setEnabled(
            has_source and self._has_unsaved_edits and not self.is_busy
        )

    def _play(self) -> None:
        if self.source is None:
            return
        state = self.player.playbackState()
        if state == PlaybackState.PlayingState:
            self.player.pause()
            return
        if state == PlaybackState.PausedState:
            self.player.resume()
            return
        if self.waveform.has_selection:
            start_ms = round(self.start_input.value() * 1000)
            end_ms = round(self.end_input.value() * 1000)
            if end_ms <= start_ms:
                QMessageBox.warning(
                    self,
                    "Invalid selection",
                    "The selection end must be later than its start.",
                )
                return
            self._play_end_ms = end_ms
        else:
            start_ms = self.waveform.playhead_ms or 0
            start_ms = min(start_ms, max(0, self.duration_ms - 1))
            self._play_end_ms = None
        self.player.play_segments(str(self.source), self._segments, start_ms)
        self.stop_button.setEnabled(
            self.player.playbackState() != PlaybackState.StoppedState
        )

    def _clear_selection(self) -> None:
        if self.source is None or not self.waveform.has_selection:
            return
        self._stop_playback()
        self._set_cursor(0)

    def _waveform_seek_requested(self, position_ms: int) -> None:
        if self.source is None:
            return
        self._stop_playback()
        self._set_cursor(position_ms)

    def _set_cursor(self, position_ms: int) -> None:
        position_ms = max(0, min(position_ms, max(0, self.duration_ms - 1)))
        self._updating_range = True
        self.start_input.setValue(position_ms / 1000)
        self.end_input.setValue(position_ms / 1000)
        self._updating_range = False
        self.waveform.clear_selection(position_ms)
        self._update_selection_length()
        self._update_edit_controls()

    def _stop_playback(self) -> None:
        self._play_end_ms = None
        self.player.stop()
        self.waveform.set_playhead(None)
        self.stop_button.setEnabled(False)

    def _stop_and_reset_cursor(self) -> None:
        selection_start = (
            round(self.start_input.value() * 1000)
            if self.waveform.has_selection
            else None
        )
        self._stop_playback()
        if self.source is not None:
            if selection_start is None:
                self._set_cursor(0)
            else:
                self.waveform.set_playhead(selection_start)

    def _playback_position_changed(self, position_ms: int) -> None:
        self.waveform.set_playhead(position_ms)
        if (
            self._play_end_ms is not None
            and position_ms >= self._play_end_ms
            and self.player.playbackState() == PlaybackState.PlayingState
        ):
            self._stop_playback()

    def _playback_state_changed(self, state: PlaybackState) -> None:
        is_playing = state == PlaybackState.PlayingState
        tooltip = "Pause playback" if is_playing else "Play selected audio"
        icon = (
            QStyle.StandardPixmap.SP_MediaPause
            if is_playing
            else QStyle.StandardPixmap.SP_MediaPlay
        )
        self.play_button.setIcon(self.style().standardIcon(icon))
        self.play_button.setToolTip(tooltip)
        self.play_button.setAccessibleName(tooltip)
        self.stop_button.setEnabled(state != PlaybackState.StoppedState)
        if state == PlaybackState.StoppedState:
            self.waveform.set_playhead(None)
        else:
            self.waveform.set_playhead(self.player.position())

    def _player_error(self, message: str) -> None:
        self.status_label.setText(f"Playback error: {message}")

    def _set_muted(self, muted: bool) -> None:
        self.player.setVolume(0.0 if muted else 0.7)
        tooltip = "Unmute" if muted else "Mute"
        icon = (
            QStyle.StandardPixmap.SP_MediaVolumeMuted
            if muted
            else QStyle.StandardPixmap.SP_MediaVolume
        )
        self.mute_button.setIcon(self.style().standardIcon(icon))
        self.mute_button.setToolTip(tooltip)
        self.mute_button.setAccessibleName(tooltip)

    def _keep_selection(self) -> None:
        if self.source is None or not self.waveform.has_waveform:
            return
        start_ms = round(self.start_input.value() * 1000)
        end_ms = round(self.end_input.value() * 1000)
        try:
            updated_segments = keep_timeline_segments(
                self._segments,
                start_ms,
                end_ms,
            )
            updated_waveform = compose_waveform(
                self._original_waveform,
                self._source_duration_ms,
                updated_segments,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Unable to Keep Selection", str(exc))
            return

        if updated_segments == self._segments:
            return

        self._undo_stack.append(
            EditSnapshot(
                segments=self._segments,
                selection_start_ms=start_ms,
                selection_end_ms=end_ms,
            )
        )
        self._stop_playback()
        self._segments = updated_segments
        self._has_unsaved_edits = self._segments != self._saved_segments
        edited_duration = sum(
            segment_end - segment_start for segment_start, segment_end in self._segments
        )
        self._set_edit_timeline(updated_waveform, edited_duration, 0, 0)
        self.status_label.setText(
            f"Kept {self._format_time(end_ms - start_ms)}. Use Undo to restore it."
        )

    def _cut_selection(self) -> None:
        if self.source is None or not self.waveform.has_waveform:
            return
        start_ms = round(self.start_input.value() * 1000)
        end_ms = round(self.end_input.value() * 1000)
        try:
            updated_segments = cut_timeline_segments(
                self._segments,
                start_ms,
                end_ms,
            )
            updated_waveform = compose_waveform(
                self._original_waveform,
                self._source_duration_ms,
                updated_segments,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Unable to Cut Selection", str(exc))
            return

        self._undo_stack.append(
            EditSnapshot(
                segments=self._segments,
                selection_start_ms=start_ms,
                selection_end_ms=end_ms,
            )
        )
        self._stop_playback()
        self._segments = updated_segments
        self._has_unsaved_edits = self._segments != self._saved_segments
        edited_duration = sum(
            segment_end - segment_start for segment_start, segment_end in self._segments
        )
        cursor = min(start_ms, edited_duration - 1)
        self._set_edit_timeline(
            updated_waveform,
            edited_duration,
            cursor,
            cursor,
        )
        self.status_label.setText(
            f"Cut {self._format_time(end_ms - start_ms)}. Use Undo to restore it."
        )

    def _undo_cut(self) -> None:
        if not self._undo_stack:
            return
        snapshot = self._undo_stack.pop()
        try:
            restored_waveform = compose_waveform(
                self._original_waveform,
                self._source_duration_ms,
                snapshot.segments,
            )
        except ValueError as exc:
            QMessageBox.critical(self, "Unable to Undo Cut", str(exc))
            self._undo_stack.append(snapshot)
            return
        self._stop_playback()
        self._segments = snapshot.segments
        self._has_unsaved_edits = self._segments != self._saved_segments
        duration = sum(
            segment_end - segment_start for segment_start, segment_end in self._segments
        )
        self._set_edit_timeline(
            restored_waveform,
            duration,
            snapshot.selection_start_ms,
            snapshot.selection_end_ms,
        )
        self.status_label.setText("Last edit undone.")

    def _set_edit_timeline(
        self,
        image: QImage,
        duration_ms: int,
        selection_start_ms: int,
        selection_end_ms: int,
    ) -> None:
        self.duration_ms = duration_ms
        self._current_waveform = image
        selection_start_ms = max(0, min(selection_start_ms, duration_ms - 1))
        selection_end_ms = max(
            selection_start_ms,
            min(selection_end_ms, duration_ms),
        )
        self._updating_range = True
        self.start_input.setRange(0.0, max(0.0, (duration_ms - 1) / 1000))
        self.end_input.setRange(0.0, duration_ms / 1000)
        if selection_end_ms > selection_start_ms:
            self.start_input.setValue(selection_start_ms / 1000)
            self.end_input.setValue(selection_end_ms / 1000)
        else:
            self.start_input.setValue(selection_start_ms / 1000)
            self.end_input.setValue(selection_start_ms / 1000)
        self._updating_range = False
        self.waveform.set_waveform(image, duration_ms)
        if selection_end_ms > selection_start_ms:
            self.waveform.set_selection(selection_start_ms, selection_end_ms)
        else:
            self.waveform.clear_selection(selection_start_ms)
        self._update_selection_length()
        self._update_edit_controls()

    def _update_zoom_controls(
        self,
        view_start_ms: int,
        view_duration_ms: int,
        zoom_factor: float,
    ) -> None:
        maximum_start = max(0, self.duration_ms - view_duration_ms)
        self.waveform_scroll.blockSignals(True)
        self.waveform_scroll.setRange(0, 1000)
        self.waveform_scroll.setPageStep(
            max(1, round(1000 / zoom_factor))
        )
        self.waveform_scroll.setValue(
            round(1000 * view_start_ms / maximum_start) if maximum_start else 0
        )
        self.waveform_scroll.blockSignals(False)
        has_waveform = self.waveform.has_waveform
        self.waveform_scroll.setEnabled(has_waveform and maximum_start > 0)
        self.zoom_out_button.setEnabled(has_waveform and zoom_factor > 1.0)
        self.zoom_in_button.setEnabled(
            has_waveform and zoom_factor < self.waveform.MAX_ZOOM
        )
        self.fit_all_button.setEnabled(has_waveform and zoom_factor > 1.0)
        self.zoom_label.setText(f"{round(zoom_factor * 100)}%")

    def _save_edits(self) -> None:
        if self.source is None or self._export_worker or not self._has_unsaved_edits:
            return
        replace_original = self.replace_radio.isChecked()
        if replace_original:
            answer = QMessageBox.question(
                self,
                "Replace original MP3?",
                f"The original file will be replaced with the edited audio:\n\n"
                f"{self.source}\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.sourceWillBeModified.emit(str(self.source))
            destination = self.source
            self._stop_playback()
        else:
            destination = timestamped_copy_path(self.source, self.source.parent)

        self._pending_replace_original = replace_original
        self._export_worker = MP3ExportWorker(
            str(self.source),
            self._segments,
            str(destination),
            replace_original,
            self,
        )
        self._export_worker.completed.connect(self._export_completed)
        self._export_worker.failed.connect(self._export_failed)
        self._export_worker.finished.connect(self._export_finished)
        self._set_export_busy(True)
        self.status_label.setText("Saving edited MP3…")
        self._export_worker.start()
        self.busyChanged.emit()

    def _export_completed(self, output_path: str, duration_ms: int) -> None:
        output = Path(output_path)
        if self._pending_replace_original:
            self._adopt_replaced_source(output, duration_ms)
        else:
            self._saved_segments = self._segments
            self._undo_stack.clear()
            self._has_unsaved_edits = False
            self._update_edit_controls()
        self._pending_replace_original = False
        try:
            indexed_track = self.catalog.index_audio_file(str(output))
        except (OSError, MutagenError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(
                self,
                "Save completed; catalog update failed",
                f"The MP3 was saved, but the catalog could not be updated:\n{exc}",
            )
            self.status_label.setText(f"Saved: {output}")
            self.trackChanged.emit(str(output))
            return
        if indexed_track is not None:
            self.trackChanged.emit(str(output))
            message = f"Saved and added to catalog: {output}"
        else:
            message = (
                f"Saved: {output}. Add its folder as a source and run Check / Sync to catalog it."
            )
        self.status_label.setText(message)
        QMessageBox.information(self, "MP3 Saved", message)

    def _adopt_replaced_source(self, output: Path, duration_ms: int) -> None:
        if duration_ms <= 0:
            raise RuntimeError("The saved MP3 has no playable duration.")
        self.source = output
        self.source_label.setText(output.name)
        self.source_label.setToolTip(str(output))
        self._source_duration_ms = duration_ms
        self._segments = ((0, duration_ms),)
        self._saved_segments = self._segments
        self._original_waveform = self._current_waveform
        self._undo_stack.clear()
        self._has_unsaved_edits = False
        self._set_edit_timeline(
            self._current_waveform,
            duration_ms,
            0,
            0,
        )

    def _export_failed(self, error: str) -> None:
        self.status_label.setText(f"Save failed: {error}")
        QMessageBox.critical(self, "MP3 save failed", error)

    def _export_finished(self) -> None:
        worker = self._export_worker
        self._export_worker = None
        self._pending_replace_original = False
        self._set_export_busy(False)
        if worker:
            worker.deleteLater()
        self.busyChanged.emit()

    def _set_export_busy(self, busy: bool) -> None:
        has_source = self.source is not None
        self.play_button.setEnabled(has_source and not busy)
        self.stop_button.setEnabled(
            not busy
            and self.player.playbackState() != PlaybackState.StoppedState
        )
        self.start_input.setEnabled(has_source and not busy)
        self.end_input.setEnabled(has_source and not busy)
        self.replace_radio.setEnabled(has_source and not busy)
        self.copy_radio.setEnabled(has_source and not busy)
        self.delete_button.setEnabled(
            has_source and not busy and self._waveform_worker is None
        )
        self._update_edit_controls()

    def _delete_source(self) -> None:
        if self.source is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete source MP3?",
            f"This will delete the MP3 file from disk and cannot be undone. "
            f"Any unsaved cuts will be discarded.\n\n"
            f"{self.source}\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        source = self.source
        self.sourceWillBeModified.emit(str(source))
        self._stop_playback()
        try:
            source.unlink()
        except OSError as exc:
            QMessageBox.critical(self, "Could not delete MP3", str(exc))
            return
        catalog_updated = True
        try:
            removed_from_catalog = self.catalog.remove_track(str(source))
        except sqlite3.Error as exc:
            catalog_updated = False
            QMessageBox.warning(
                self,
                "MP3 deleted; catalog removal failed",
                f"The file was deleted, but the catalog could not be updated:\n{exc}",
            )
        else:
            if not removed_from_catalog:
                catalog_updated = False
                QMessageBox.warning(
                    self,
                    "MP3 deleted; catalog entry not found",
                    "The file was deleted, but no matching catalog entry was found.",
                )
        self._clear_file()
        self.sourceDeleted.emit(str(source))
        if catalog_updated:
            QMessageBox.information(
                self,
                "MP3 Deleted",
                f"Deleted the MP3 file:\n{source}",
            )

    def _clear_file(self) -> None:
        self._stop_playback()
        self.source = None
        self.duration_ms = 0
        self._source_duration_ms = 0
        self._segments = ()
        self._saved_segments = ()
        self._undo_stack.clear()
        self._original_waveform = QImage()
        self._current_waveform = QImage()
        self._has_unsaved_edits = False
        self.source_label.setText("No MP3 file loaded.")
        self.source_label.setToolTip("")
        self.setTitle("No MP3 selected")
        self.setToolTip("")
        self.waveform.set_waveform(QImage(), 0)
        self._updating_range = True
        self.start_input.setRange(0.0, 0.0)
        self.end_input.setRange(0.0, 0.0)
        self.start_input.setValue(0.0)
        self.end_input.setValue(0.0)
        self._updating_range = False
        self.start_input.setEnabled(False)
        self.end_input.setEnabled(False)
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.mute_button.setEnabled(False)
        self.mute_button.setChecked(False)
        self.delete_button.setEnabled(False)
        self.replace_radio.setEnabled(False)
        self.copy_radio.setEnabled(False)
        self.selection_length_label.setText("Selection length: 00:00.000")
        self.status_label.setText("Load an MP3 to begin editing.")
        self._update_edit_controls()

    @staticmethod
    def _format_time(milliseconds: int) -> str:
        total_seconds, ms = divmod(max(0, milliseconds), 1000)
        minutes, seconds = divmod(total_seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}.{ms:03d}"
        return f"{minutes:02d}:{seconds:02d}.{ms:03d}"


class MP3CutterDialog(QDialog):
    sourceDeleted = Signal(str)
    sourceWillBeModified = Signal(str)
    trackChanged = Signal(str)

    def __init__(
        self,
        catalog: Catalog,
        initial_paths: list[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.setWindowTitle("MP3 Segment Cutter")
        self.resize(1120, 900)

        self.information_label = QLabel(
            "The selected MP3 files are loaded from the library list. "
            "Each editor has independent playback and save controls."
        )
        self.information_label.setWordWrap(True)
        self.editor_one = MP3TrackEditor(catalog)
        self.editor_two = MP3TrackEditor(catalog)
        self.editors = (self.editor_one, self.editor_two)
        for editor in self.editors:
            editor.sourceDeleted.connect(self.sourceDeleted.emit)
            editor.sourceWillBeModified.connect(self.sourceWillBeModified.emit)
            editor.trackChanged.connect(self.trackChanged.emit)
            editor.busyChanged.connect(self._update_close_button)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(self.editor_one)
        self.splitter.addWidget(self.editor_two)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([420, 420])

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        header = QHBoxLayout()
        header.addWidget(self.information_label, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.close_button, alignment=Qt.AlignmentFlag.AlignRight)

        if initial_paths:
            self._load_paths(initial_paths)

    def _load_paths(self, paths: list[str]) -> None:
        existing = {
            os.path.normcase(str(editor.source))
            for editor in self.editors
            if editor.source is not None
        }
        new_paths = [
            path
            for path in paths
            if Path(path).suffix.lower() == ".mp3"
            and os.path.normcase(str(Path(path).resolve())) not in existing
        ]
        if len(new_paths) > len(self.editors):
            QMessageBox.warning(
                self,
                "Too many MP3 files",
                "Only two MP3 files can be edited at a time. "
                "Select one or two MP3 tracks in the library list.",
            )
            return
        if not new_paths:
            return
        for editor, path in zip(self.editors, new_paths):
            try:
                editor.load_file(path)
            except (
                OSError,
                MutagenError,
                RuntimeError,
                sqlite3.Error,
                TypeError,
                ValueError,
            ) as exc:
                QMessageBox.warning(self, "Unable to load MP3", str(exc))

    def _update_close_button(self) -> None:
        busy = any(editor.is_busy for editor in self.editors)
        self.close_button.setEnabled(not busy)
        if busy:
            self.status_label.setText("Wait for waveform loading or saving to finish before closing.")
        else:
            self.status_label.clear()

    def reject(self) -> None:
        if any(editor.is_busy for editor in self.editors):
            self.status_label.setText("Wait for waveform loading or saving to finish before closing.")
            return
        for editor in self.editors:
            editor._stop_playback()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if any(editor.is_busy for editor in self.editors):
            event.ignore()
            return
        for editor in self.editors:
            editor._stop_playback()
        event.accept()
