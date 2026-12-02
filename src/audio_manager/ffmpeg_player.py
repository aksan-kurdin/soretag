from __future__ import annotations

from enum import Enum
from pathlib import Path
from threading import Lock

from imageio_ffmpeg import get_ffmpeg_exe
from mutagen import File as MutagenFile
from mutagen import MutagenError
from PySide6.QtCore import QObject, QIODevice, QProcess, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QtAudio


EQUALIZER_FREQUENCIES = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
AudioSegment = tuple[int, int]
EQUALIZER_PRESETS: dict[str, tuple[int, ...]] = {
    "BASS BOOST": (6, 5, 4, 2, 0, 0, 0, 0, 0, 0),
    "TREBLE BOOST": (0, 0, 0, 0, 0, 1, 2, 3, 4, 5),
    "ROCK": (5, 4, 2, -1, -2, 0, 2, 4, 5, 5),
    "POP": (-1, 2, 4, 5, 2, -1, -2, -1, 2, 3),
    "JAZZ": (4, 2, 0, 2, -1, 2, 3, 4, 3, 3),
    "VOCAL": (-2, -1, 0, 2, 4, 4, 2, 0, -1, -2),
    "TRIBUNE": (4, 3, 2, 0, -1, 1, 2, 3, 3, 2),
    "FLAT": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
}


class PlaybackState(Enum):
    StoppedState = "stopped"
    PlayingState = "playing"
    PausedState = "paused"


def build_equalizer_filter(gains: tuple[int, ...] | list[int]) -> str | None:
    if len(gains) != len(EQUALIZER_FREQUENCIES):
        raise ValueError("Equalizer requires exactly 10 gain values.")
    if any(not -12 <= gain <= 12 for gain in gains):
        raise ValueError("Equalizer gains must be between -12 and +12 dB.")
    filters = [
        f"equalizer=f={frequency}:t=q:w=1:g={gain}"
        for frequency, gain in zip(EQUALIZER_FREQUENCIES, gains)
        if gain
    ]
    return ",".join(filters) or None


def build_ffmpeg_arguments(
    source: str,
    start_ms: int,
    gains: tuple[int, ...] | list[int],
) -> list[str]:
    arguments = ["-hide_banner", "-loglevel", "error", "-re"]
    if start_ms > 0:
        arguments.extend(["-ss", f"{start_ms / 1000:.3f}"])
    arguments.extend(["-i", source, "-vn"])
    audio_filter = build_equalizer_filter(gains)
    if audio_filter:
        arguments.extend(["-af", audio_filter])
    arguments.extend(
        [
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            "pipe:1",
        ]
    )
    return arguments


def build_segment_filter(
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
    start_ms: int = 0,
) -> str:
    if not segments:
        raise ValueError("At least one audio segment is required.")
    if start_ms < 0:
        raise ValueError("Playback start cannot be negative.")

    duration_ms = 0
    for segment_start, segment_end in segments:
        if segment_start < 0 or segment_end <= segment_start:
            raise ValueError("Audio segments must have positive durations.")
        duration_ms += segment_end - segment_start
    if start_ms >= duration_ms:
        raise ValueError("Playback start must be before the end of the audio.")

    remaining: list[AudioSegment] = []
    timeline_position = 0
    for segment_start, segment_end in segments:
        segment_duration = segment_end - segment_start
        if timeline_position + segment_duration > start_ms:
            offset = max(0, start_ms - timeline_position)
            remaining.append((segment_start + offset, segment_end))
        timeline_position += segment_duration

    filters: list[str] = []
    if len(remaining) > 1:
        split_outputs = "".join(f"[source{index}]" for index in range(len(remaining)))
        filters.append(f"[0:a]asplit={len(remaining)}{split_outputs}")
    for index, (segment_start, segment_end) in enumerate(remaining):
        source_label = f"[source{index}]" if len(remaining) > 1 else "[0:a]"
        filters.append(
            f"{source_label}atrim=start={segment_start / 1000:.3f}:"
            f"end={segment_end / 1000:.3f},asetpts=PTS-STARTPTS"
            f"[segment{index}]"
        )
    if len(remaining) > 1:
        inputs = "".join(f"[segment{index}]" for index in range(len(remaining)))
        filters.append(
            f"{inputs}concat=n={len(remaining)}:v=0:a=1[output]"
        )
    else:
        filters[-1] = filters[-1].replace(
            "[segment0]",
            "[output]",
        )
    return ";".join(filters)


def build_ffmpeg_segment_arguments(
    source: str,
    segments: tuple[AudioSegment, ...] | list[AudioSegment],
    start_ms: int,
    gains: tuple[int, ...] | list[int],
) -> list[str]:
    filter_graph = build_segment_filter(segments, start_ms)
    audio_filter = build_equalizer_filter(gains)
    output_filters = [audio_filter] if audio_filter else []
    output_filters.append("arealtime")
    filter_graph += f";[output]{','.join(output_filters)}[realtime]"
    arguments = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        source,
        "-filter_complex",
        filter_graph,
        "-map",
        "[realtime]",
        "-vn",
    ]
    arguments.extend(
        [
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            "pipe:1",
        ]
    )
    return arguments


class _PcmStream(QIODevice):
    def __init__(self) -> None:
        super().__init__()
        self._lock = Lock()
        self._buffer = bytearray()
        self.open(QIODevice.OpenModeFlag.ReadOnly)

    def isSequential(self) -> bool:
        return True

    def bytesAvailable(self) -> int:
        with self._lock:
            return len(self._buffer) + super().bytesAvailable()

    def readData(self, max_size: int) -> bytes:
        with self._lock:
            count = min(max_size, len(self._buffer))
            data = bytes(self._buffer[:count])
            del self._buffer[:count]
            return data

    def writeData(
        self,
        _data: bytes | bytearray | memoryview,
        _max_size: int,
    ) -> int:
        return -1

    def feed(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            self._buffer.extend(data)
        self.readyRead.emit()

    def finish(self) -> None:
        self.readyRead.emit()

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    @property
    def buffered_bytes(self) -> int:
        with self._lock:
            return len(self._buffer)


class FFmpegAudioPlayer(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playbackStateChanged = Signal(object)
    ended = Signal()
    errorOccurred = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._ffmpeg_path = get_ffmpeg_exe()
        self._source: str | None = None
        self._segments: tuple[AudioSegment, ...] | None = None
        self._duration_ms = 0
        self._position_ms = 0
        self._gains = EQUALIZER_PRESETS["FLAT"]
        self._volume = 0.7
        self._state = PlaybackState.StoppedState
        self._process: QProcess | None = None
        self._sink: QAudioSink | None = None
        self._stream: _PcmStream | None = None
        self._stderr = bytearray()
        self._process_finished = False
        self._pcm_bytes_fed = 0
        self._stopping = False
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(100)
        self._position_timer.timeout.connect(self._update_position)

    def play(self, source: str) -> None:
        self.play_from(source, 0)

    def play_from(self, source: str, start_ms: int) -> None:
        path = Path(source)
        if not path.is_file():
            self.stop()
            self.errorOccurred.emit(f"File not found: {source}")
            return
        self._position_timer.stop()
        self._stop_pipeline()
        self._source = str(path)
        self._segments = None
        self._position_ms = max(0, start_ms)
        try:
            self._duration_ms = self._read_duration(self._source)
        except (OSError, MutagenError, TypeError, ValueError, OverflowError) as exc:
            self._source = None
            self._duration_ms = 0
            self.durationChanged.emit(0)
            self.positionChanged.emit(0)
            self._set_state(PlaybackState.StoppedState)
            self.errorOccurred.emit(f"Could not read audio duration: {exc}")
            return
        if self._duration_ms:
            self._position_ms = min(self._position_ms, self._duration_ms)
        self.durationChanged.emit(self._duration_ms)
        self._launch_pipeline()

    def play_segments(
        self,
        source: str,
        segments: tuple[AudioSegment, ...] | list[AudioSegment],
        start_ms: int = 0,
    ) -> None:
        path = Path(source)
        normalized_segments = tuple(segments)
        try:
            build_segment_filter(normalized_segments, start_ms)
        except ValueError as exc:
            self.stop()
            self.errorOccurred.emit(str(exc))
            return
        if not path.is_file():
            self.stop()
            self.errorOccurred.emit(f"File not found: {source}")
            return
        self._position_timer.stop()
        self._stop_pipeline()
        self._source = str(path)
        self._segments = normalized_segments
        self._duration_ms = sum(
            segment_end - segment_start
            for segment_start, segment_end in normalized_segments
        )
        self._position_ms = min(start_ms, self._duration_ms)
        self.durationChanged.emit(self._duration_ms)
        self.positionChanged.emit(self._position_ms)
        self._launch_pipeline()

    def pause(self) -> None:
        if self._state != PlaybackState.PlayingState:
            return
        self._position_ms = self.position()
        self._position_timer.stop()
        self._stop_pipeline()
        self._set_state(PlaybackState.PausedState)
        self.positionChanged.emit(self._position_ms)

    def resume(self) -> None:
        if self._state != PlaybackState.PausedState or not self._source:
            return
        if self._duration_ms and self._position_ms >= self._duration_ms:
            self._position_ms = 0
        self._launch_pipeline()

    def stop(self) -> None:
        self._position_timer.stop()
        self._stop_pipeline()
        self._source = None
        self._segments = None
        self._position_ms = 0
        self._duration_ms = 0
        self.durationChanged.emit(0)
        self.positionChanged.emit(0)
        self._set_state(PlaybackState.StoppedState)

    def position(self) -> int:
        if self._state != PlaybackState.PlayingState or not self._sink:
            return self._position_ms
        return min(
            self._duration_ms or self._position_ms + 1000,
            self._position_ms + self._sink.processedUSecs() // 1000,
        )

    def duration(self) -> int:
        return self._duration_ms

    def playbackState(self) -> PlaybackState:
        return self._state

    def setPosition(self, position_ms: int) -> None:
        if not self._source:
            return
        position_ms = max(0, min(position_ms, self._duration_ms or position_ms))
        was_playing = self._state == PlaybackState.PlayingState
        self._position_ms = position_ms
        if was_playing:
            self._position_timer.stop()
            self._stop_pipeline()
            self._launch_pipeline()
        else:
            self.positionChanged.emit(position_ms)

    def setVolume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, volume))
        if self._sink:
            self._sink.setVolume(self._volume)

    def setEqualizer(self, gains: tuple[int, ...] | list[int]) -> None:
        normalized = tuple(gains)
        build_equalizer_filter(normalized)
        if normalized == self._gains:
            return
        was_playing = self._state == PlaybackState.PlayingState
        if was_playing:
            self._position_ms = self.position()
            self._position_timer.stop()
            self._stop_pipeline()
        self._gains = normalized
        if was_playing:
            self._launch_pipeline()

    def _launch_pipeline(self) -> None:
        if not self._source:
            return
        self._stderr.clear()
        self._process_finished = False
        self._pcm_bytes_fed = 0
        self._stopping = False
        self._stream = _PcmStream()
        process = QProcess(self)
        self._process = process
        process.setProgram(self._ffmpeg_path)
        try:
            arguments = (
                build_ffmpeg_segment_arguments(
                    self._source,
                    self._segments,
                    self._position_ms,
                    self._gains,
                )
                if self._segments is not None
                else build_ffmpeg_arguments(
                    self._source,
                    self._position_ms,
                    self._gains,
                )
            )
        except ValueError as exc:
            self._handle_error(str(exc))
            return
        process.setArguments(arguments)
        process.readyReadStandardOutput.connect(
            lambda process=process: self._read_process_output(process)
        )
        process.readyReadStandardError.connect(
            lambda process=process: self._read_process_error(process)
        )
        process.finished.connect(
            lambda exit_code, exit_status, process=process: self._process_completed(
                process,
                exit_code,
                exit_status,
            )
        )
        process.errorOccurred.connect(
            lambda error, process=process: self._process_error(process, error)
        )
        process.start()
        if not process.waitForStarted(5000):
            self._handle_error("Could not start FFmpeg.")
            return

        audio_format = QAudioFormat()
        audio_format.setSampleRate(44100)
        audio_format.setChannelCount(2)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._sink = QAudioSink(audio_format, self)
        self._sink.setBufferSize(16384)
        self._sink.setVolume(self._volume)
        self._sink.start(self._stream)
        if self._sink.error() != QtAudio.Error.NoError:
            self._handle_error(f"Audio output failed: {self._sink.error().name}")
            return
        self._set_state(PlaybackState.PlayingState)
        self._position_timer.start()

    def _read_process_output(self, process: QProcess) -> None:
        if process is self._process and self._stream and not self._stopping:
            data = bytes(process.readAllStandardOutput().data())
            self._pcm_bytes_fed += len(data)
            self._stream.feed(data)

    def _read_process_error(self, process: QProcess) -> None:
        if process is self._process and not self._stopping:
            self._stderr.extend(bytes(process.readAllStandardError().data()))

    def _process_completed(
        self,
        process: QProcess,
        exit_code: int,
        exit_status: QProcess.ExitStatus,
    ) -> None:
        if process is not self._process or self._stopping or not self._stream:
            return
        self._read_process_output(process)
        self._read_process_error(process)
        if exit_code or exit_status != QProcess.ExitStatus.NormalExit:
            detail = self._stderr.decode(errors="replace").strip()
            self._handle_error(detail or f"FFmpeg stopped with exit code {exit_code}.")
            return
        self._process_finished = True
        self._stream.finish()
        self._finish_if_drained()

    def _process_error(
        self,
        process: QProcess,
        error: QProcess.ProcessError,
    ) -> None:
        if process is not self._process or self._stopping:
            return
        if error == QProcess.ProcessError.FailedToStart:
            self._handle_error("Could not start FFmpeg.")

    def _finish_if_drained(self) -> None:
        if (
            self._process_finished
            and self._stream
            and not self._stream.buffered_bytes
            and self._sink
            and self._sink.processedUSecs()
            >= self._pcm_bytes_fed * 1_000_000 // (44100 * 2 * 2)
            and self._state == PlaybackState.PlayingState
        ):
            self._position_ms = self._duration_ms
            self._position_timer.stop()
            self._stop_pipeline()
            self.positionChanged.emit(self._position_ms)
            self._set_state(PlaybackState.StoppedState)
            self.ended.emit()

    def _update_position(self) -> None:
        if self._state == PlaybackState.PlayingState:
            self.positionChanged.emit(self.position())
            self._finish_if_drained()

    def _handle_error(self, message: str) -> None:
        self._position_timer.stop()
        self._stop_pipeline()
        self._set_state(PlaybackState.StoppedState)
        self.errorOccurred.emit(message)

    def _stop_pipeline(self) -> None:
        self._stopping = True
        if self._stream:
            self._stream.clear()
            self._stream.close()
            self._stream = None
        if self._sink:
            self._sink.stop()
            self._sink.deleteLater()
            self._sink = None
        if self._process:
            process = self._process
            self._process = None
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(1000)
            process.deleteLater()
        self._process_finished = False

    def _set_state(self, state: PlaybackState) -> None:
        if self._state != state:
            self._state = state
            self.playbackStateChanged.emit(state)

    @staticmethod
    def _read_duration(source: str) -> int:
        audio = MutagenFile(source)
        if audio is None or audio.info is None:
            return 0
        return max(0, round(audio.info.length * 1000))
