import unittest

from audio_manager.ffmpeg_player import (
    EQUALIZER_FREQUENCIES,
    EQUALIZER_PRESETS,
    build_equalizer_filter,
    build_ffmpeg_arguments,
)


class EqualizerTests(unittest.TestCase):
    def test_flat_equalizer_does_not_add_a_filter(self) -> None:
        self.assertIsNone(build_equalizer_filter(EQUALIZER_PRESETS["FLAT"]))

    def test_filter_includes_only_bands_with_nonzero_gain(self) -> None:
        gains = (0, 3, 0, -2, 0, 0, 0, 0, 0, 0)
        self.assertEqual(
            build_equalizer_filter(gains),
            "equalizer=f=62:t=q:w=1:g=3,equalizer=f=250:t=q:w=1:g=-2",
        )

    def test_equalizer_rejects_invalid_gain_count_or_range(self) -> None:
        with self.assertRaises(ValueError):
            build_equalizer_filter((0, 0))
        with self.assertRaises(ValueError):
            build_equalizer_filter((13,) + (0,) * 9)

    def test_ffmpeg_arguments_keep_source_as_one_argument(self) -> None:
        source = r"C:\Music Library\song.mp3"
        arguments = build_ffmpeg_arguments(source, 1250, EQUALIZER_PRESETS["FLAT"])
        self.assertIn(source, arguments)
        self.assertEqual(arguments[arguments.index("-ss") + 1], "1.250")
        self.assertEqual(arguments[-1], "pipe:1")
        self.assertEqual(len(EQUALIZER_FREQUENCIES), 10)

    def test_presets_define_ten_gains_in_supported_range(self) -> None:
        for gains in EQUALIZER_PRESETS.values():
            self.assertEqual(len(gains), 10)
            self.assertTrue(all(-12 <= gain <= 12 for gain in gains))

    def test_rock_preset_has_10_band_values(self) -> None:
        self.assertEqual(len(EQUALIZER_PRESETS["ROCK"]), 10)

    def test_presets_have_requested_order_and_define_ten_bands(self) -> None:
        self.assertEqual(
            list(EQUALIZER_PRESETS),
            [
                "BASS BOOST",
                "TREBLE BOOST",
                "ROCK",
                "POP",
                "JAZZ",
                "VOCAL",
                "TRIBUNE",
                "FLAT",
            ],
        )
        for name in EQUALIZER_PRESETS:
            self.assertEqual(len(EQUALIZER_PRESETS[name]), 10)
            self.assertTrue(
                all(-12 <= gain <= 12 for gain in EQUALIZER_PRESETS[name])
            )


if __name__ == "__main__":
    unittest.main()
