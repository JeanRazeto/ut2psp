import struct
import unittest
import contextlib
import io
from pathlib import Path
import tempfile
import types
from unittest.mock import patch

from ut2psp.audio_bank import validate_audio_bank


def bank(ref=0, offset=0, size=8, rate=22050, channels=1, bits=4, fmt=1):
    return (struct.pack('<BHH', 0, 1, 1) + struct.pack('<HIHHH', ref, 1, 256, 256, 0)
            + struct.pack('<IIHBBBBH', offset, size, rate, channels, bits, fmt, 0, 0))


class AudioBankTests(unittest.TestCase):
    def test_valid_matching_pair(self):
        self.assertEqual(validate_audio_bank(bank(), 8), [])

    def test_stock_index_cannot_address_shorter_converted_payload(self):
        errors = validate_audio_bank(bank(offset=8, size=8), 12)
        self.assertTrue(any('beyond SOUNDS.BIN' in e for e in errors))

    def test_invalid_sound_id(self):
        self.assertTrue(any('references audio' in e for e in validate_audio_bank(bank(ref=1), 8)))
        self.assertEqual(validate_audio_bank(bank(ref=0xffff), 8), [])

    def test_truncated_tables(self):
        self.assertTrue(validate_audio_bank(b'', 8))
        self.assertTrue(validate_audio_bank(bank()[:-1], 8))

    def test_empty_audio_slot(self):
        self.assertEqual(validate_audio_bank(bank(size=0, rate=0, channels=0, bits=0, fmt=0), 0), [])

    def test_unsupported_encoding(self):
        for kwargs in ({'rate':0}, {'channels':2}, {'bits':16}, {'fmt':9}):
            with self.subTest(kwargs=kwargs):
                self.assertTrue(validate_audio_bank(bank(**kwargs), 8))

    def test_converter_keeps_generated_bank_paired_with_its_payload(self):
        # Regression: the shipped GUI copies a fixed bank; it is wrong for a
        # conversion whose audio entries have different lengths or ordering.
        from ut2psp import cli
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            port = root / 'port'
            repl = port / 'PSPreprocessor/replacement'
            repl.mkdir(parents=True)
            (port / 'EBOOT.PBP').write_bytes(b'\0PBPstub')
            (repl / 'SOUNDBNK.BIN').write_bytes(bank(offset=99))
            source = root / 'game.ios'
            source.write_bytes(b'original-game-data')
            credits = root / 'credits.txt'
            credits.write_text('credits')
            g = types.SimpleNamespace(data_file=source, credits=credits, source='fixture')
            res = types.SimpleNamespace(game_name='fixture', clut4_bin=b'a', clut8_bin=b'b',
                                        textures_bin=b'c', atlas_bin=b'd',
                                        soundbnk_bin=bank(), sounds_bin=bytes(8))
            pkg = types.ModuleType('butterscotch')
            pkg.__path__ = []
            pipeline = types.ModuleType('butterscotch.pipeline')
            pipeline.process_data_win = lambda *args, **kw: res
            pipeline._build_audio_bins = lambda *args, **kw: (res.soundbnk_bin, res.sounds_bin)
            data_win = types.ModuleType('butterscotch.data_win')
            data_win.parse = lambda data: object()
            replacements = types.ModuleType('butterscotch.replacements')
            replacements.load_replacements = lambda *args, **kw: []
            pre = types.SimpleNamespace(gui_constants=lambda: {'CONFIG_JSN_DEFAULT':'{}', 'LINEARFILTER_TXT':'# none\n'})
            args = types.SimpleNamespace(game=None, port=None, out=str(root / 'out'), force=False,
                                         swap_ox=False, audio='stock', audio_only=False, debug_overlay=False, allow_unknown_exe=True)
            modules = {'butterscotch':pkg, 'butterscotch.pipeline':pipeline,
                       'butterscotch.replacements':replacements, 'butterscotch.data_win':data_win}
            with patch.dict('sys.modules', modules), patch.object(cli.gamedata, 'locate_game', return_value=g), \
                 patch.object(cli.gamedata, 'resolve_external_audio', return_value=({}, [], [])), \
                 patch.object(cli, 'locate_port', return_value=(port, None)), \
                 patch.object(cli, 'find_exe', return_value=root / 'unused.exe'), \
                 patch.object(cli, 'PreprocessorExe', return_value=pre), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.cmd_convert(args), 0)
                # Also exercise the audio-only path.
                out = root / 'out/UNDERTALE'
                (out / 'SOUNDBNK.BIN').write_bytes(bank(offset=99))
                args.audio_only = True
                self.assertEqual(cli.cmd_convert(args), 0)
            out = root / 'out/UNDERTALE'
            self.assertEqual((out / 'SOUNDBNK.BIN').read_bytes(), res.soundbnk_bin)
            self.assertEqual(cli.verify_output(out), [])
            self.assertEqual(source.read_bytes(), b'original-game-data')


if __name__ == '__main__':
    unittest.main()
