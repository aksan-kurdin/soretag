import unittest
from threading import Event, Thread
from typing import cast
from unittest.mock import patch

from PySide6.QtCore import QProcess

from audio_manager.ffmpeg_player import FFmpegAudioPlayer, _PcmStream
from audio_manager.main_window import MainWindow


class PlayerTests(unittest.TestCase):
    def test_time_display_formats_minutes_and_hours(self) -> None:
        self.assertEqual(MainWindow._format_time(125_000), "02:05")
        self.assertEqual(MainWindow._format_time(3_661_000), "1:01:01")
        self.assertEqual(MainWindow._format_time(-1), "00:00")

    def test_stale_process_completion_does_not_stop_a_new_playback(self) -> None:
        player = FFmpegAudioPlayer()
        active_process = cast(QProcess, object())
        stale_process = cast(QProcess, object())
        player._process = active_process
        player._stream = cast(_PcmStream, object())
        player._stopping = False

        with (
            patch.object(player, "_read_process_output") as read_output,
            patch.object(player, "_read_process_error") as read_error,
            patch.object(player, "_handle_error") as handle_error,
        ):
            player._process_completed(
                stale_process,
                1,
                QProcess.ExitStatus.CrashExit,
            )

        read_output.assert_not_called()
        read_error.assert_not_called()
        handle_error.assert_not_called()
        player._process = None
        player._stream = None
        player.deleteLater()

    def test_pcm_stream_does_not_block_when_temporarily_empty(self) -> None:
        stream = _PcmStream()
        stream.feed(b"pcm")
        first_read_done = Event()
        second_read: list[bytes] = []

        def read_twice() -> None:
            stream.readData(3)
            first_read_done.set()
            second_read.append(stream.readData(3))

        reader = Thread(target=read_twice)
        reader.start()
        self.assertTrue(first_read_done.wait(timeout=1))
        reader.join(timeout=0.1)
        was_blocked = reader.is_alive()
        stream.finish()
        reader.join(timeout=1)
        stream.close()

        self.assertFalse(was_blocked, "An empty PCM read must return without waiting.")
        self.assertFalse(reader.is_alive())
        self.assertEqual(second_read, [b""])


if __name__ == "__main__":
    unittest.main()
