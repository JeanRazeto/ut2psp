from dataclasses import replace
import io
import math, os, random, sys, unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from ut2psp import audio

# Optional: set UT2PSP_PREPROCESSOR_EXE to "Butterscotch Preprocessor.exe" to compare against the stock encoder.
EXE = Path(os.environ.get("UT2PSP_PREPROCESSOR_EXE", "/nonexistent"))


def decode(b):
    pred = idx = 0
    out = []
    for by in b:
        for nib in (by & 15, by >> 4):
            step = audio._STEP[idx]
            d = step >> 3
            if nib & 1: d += step >> 2
            if nib & 2: d += step >> 1
            if nib & 4: d += step
            pred = max(-32768, min(32767, pred + (-d if nib & 8 else d)))
            idx = max(0, min(88, idx + audio._INDEX[nib]))
            out.append(pred)
    return out


class EncoderTests(unittest.TestCase):
    def test_roundtrip_error_is_small_and_length_exact(self):
        x = [int(12000 * math.sin(i / 11)) for i in range(5001)]
        b = audio.encode_adpcm(x)
        self.assertEqual(len(b), (len(x) + 1) // 2)
        y = decode(b)[:len(x)]
        err = np.abs(np.array(x) - np.array(y))
        self.assertLess(err[200:].mean(), 600)

    def test_empty(self):
        self.assertEqual(audio.encode_adpcm([]), b"")
        self.assertEqual(audio.encode_adpcm_lookahead([]), b"")

    def test_lookahead_uses_the_next_sample_and_pads_odd_length(self):
        # The best first code by itself is 0xf, but code 0xe improves the pair.
        self.assertEqual(audio.encode_adpcm_lookahead([-12]), b"\x0f")
        encoded = audio.encode_adpcm_lookahead([-12, -11])
        self.assertEqual(encoded, b"\x8e")
        self.assertEqual(decode(encoded), [-10, -11])


class PcmTests(unittest.TestCase):
    def test_lookahead_changes_only_music_codes(self):
        t = np.arange(22055) / 44100
        signal = (0.3 * np.sin(2 * np.pi * 151 * t) + 0.1 * np.sin(2 * np.pi * 188.75 * t))
        wav = io.BytesIO()
        audio.sf.write(wav, signal, 44100, format="WAV")
        data = wav.getvalue()
        balanced = audio.AudioProfile(gain_db=1.0, music_ceiling_db=-18.0)
        lookahead = replace(balanced, music_lookahead=True)

        self.assertEqual(audio.convert_blob((data, False, balanced)),
                         audio.convert_blob((data, False, lookahead)))
        rate, regular, count, gain = audio.convert_blob((data, True, balanced))
        next_rate, upgraded, next_count, next_gain = audio.convert_blob((data, True, lookahead))
        self.assertEqual((rate, count), (22050, 11027))
        self.assertEqual((next_rate, next_count, next_gain), (rate, count, gain))
        self.assertEqual(len(upgraded), len(regular))
        self.assertEqual(len(upgraded), (count + 1) // 2)
        self.assertEqual(upgraded[-1] >> 4, 0)
        self.assertNotEqual(upgraded, regular)

    def test_rate_rules(self):
        for sr, n, want_rate, want_n in ((44100, 44100, 22050, 22050), (48000, 48000, 22050, 22049),
                                         (22050, 777, 22050, 777), (11025, 500, 11025, 500)):
            y, rate = audio.to_output_rate(np.zeros(n), sr, 10000)
            self.assertEqual((rate, len(y)), (want_rate, want_n), (sr, n))

    def test_levels_untouched_and_clip_guard(self):
        t = np.arange(44100) / 44100
        quiet = (0.3 * np.sin(2 * np.pi * 440 * t)).astype("float32")[:, None]
        y, gain, _ = audio.process_pcm(quiet, 44100, True, audio.AudioProfile())
        self.assertEqual(gain, 0.0)
        self.assertAlmostEqual(np.abs(y).max() / 32767, 0.3, delta=0.01)
        hot = (1.2 * np.sin(2 * np.pi * 440 * t)).astype("float32")[:, None]
        y, gain, _ = audio.process_pcm(hot, 44100, True, audio.AudioProfile())
        self.assertLess(gain, 0.0)
        self.assertLess(np.abs(y).max(), 32768)

    def test_lowpass_removes_aliasing_band(self):
        t = np.arange(44100) / 44100
        tone = (0.5 * np.sin(2 * np.pi * 15000 * t)).astype("float32")  # above new Nyquist 11025
        y, _ = audio.to_output_rate(tone, 44100, 10000)
        self.assertLess(np.abs(y[300:-300]).max(), 0.02)               # stock decimation would alias it at full level

    def test_short_clip_keeps_impulse_at_original_time(self):
        x = np.zeros(80)
        x[24] = 1
        y, rate = audio.to_output_rate(x, 44100, 10000)
        self.assertEqual((len(y), rate, np.argmax(y)), (40, 22050, 12))
        self.assertGreater(y[12], 0.4)

    def test_balanced_parser_is_restored_after_failed_conversion(self):
        stock_ogg, stock_wav = object(), object()
        module = SimpleNamespace(parse_ogg=stock_ogg, parse_wav=stock_wav)
        with self.assertRaisesRegex(RuntimeError, "conversion interrupted"):
            with audio.install(module, {}, audio.AudioProfile(), lambda _: None):
                self.assertIsNot(module.parse_ogg, stock_ogg)
                raise RuntimeError("conversion interrupted")
        self.assertIs(module.parse_ogg, stock_ogg)
        self.assertIs(module.parse_wav, stock_wav)


@unittest.skipUnless(EXE.is_file() and sys.version_info[:2] == (3, 14), "preprocessor exe or Python 3.14 missing")
class StockParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ut2psp.pyz_loader import PreprocessorExe
        PreprocessorExe(EXE)
        import butterscotch.audio as A
        cls.A = A

    def test_encoder_matches_stock(self):
        random.seed(5)
        for n in (1, 2, 3, 999, 4001):
            for x in ([random.randint(-32768, 32767) for _ in range(n)],
                      [int(30000 * math.sin(i / 7)) for i in range(n)]):
                self.assertEqual(audio.encode_adpcm(x), self.A.ima_adpcm_encode(x, 1))

    def test_frame_counts_match_stock(self):
        for sr in (8000, 11025, 22050, 32000, 44100, 48000, 96000):
            for n in (1, 3, 999, 44101, 123457):
                st, fr = self.A.downsample_to_22050([i % 3000 for i in range(n)], sr, 1)
                y, rate = audio.to_output_rate(np.zeros(n), sr, 10000)
                self.assertEqual((rate, len(y)), (fr, len(st)), (sr, n))


if __name__ == "__main__":
    unittest.main()
