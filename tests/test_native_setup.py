from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from ut2psp import cli, gui, xmb
from ut2psp.psmf import make_icon


def parts(pbp):
    offsets = (*struct.unpack_from("<8I", pbp, 8), len(pbp))
    return [pbp[a:b] for a, b in zip(offsets, offsets[1:])]


class PreviewTests(unittest.TestCase):
    def test_repack_changes_only_media_and_offsets(self):
        sections = [b"sfo", b"png", b"", b"", b"pic", b"", b"\x7fELF executable", b"psar"]
        offsets = [40 + sum(map(len, sections[:i])) for i in range(8)]
        pbp = struct.pack("<4sI8I", b"\0PBP", 0x10000, *offsets) + b"".join(sections)
        video = make_icon(b"\0\0\0\1\x09\x10\0\0\1\x65\x80", 1)
        self.assertEqual(struct.unpack_from(">II", video, 8), (2048, len(video) - 2048))
        fmt = struct.pack("<HHIIHHH", 0x270, 2, 44100, 8268, 192, 0, 0)
        data = bytes(192 * 8)
        wave = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
        wave += b"data" + struct.pack("<I", len(data)) + data
        audio = xmb.snd0(b"RIFF" + struct.pack("<I", len(wave)) + wave, 8000)
        chunks = dict(xmb._riff_parts(audio))
        self.assertEqual(struct.unpack("<II", chunks[b"fact"]), (6800, 1024))
        self.assertEqual(struct.unpack_from("<II", chunks[b"smpl"], 28), (1, 24))
        actual = parts(xmb.with_preview(pbp, video, audio))
        sections[2], sections[5] = video, audio
        self.assertEqual(actual, sections)

    def test_bad_audio_does_not_repack(self):
        with self.assertRaises(xmb.PreviewError):
            xmb.snd0(b"RIFF\0\0", 100)

    def test_lp2_encode_preserves_preview_loop_and_verifies_decode(self):
        fmt = struct.pack("<HHIIHHH", 0x270, 2, 44100, 16537, 384, 0, 0)
        data = bytes(384 * 8)
        payload = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
        payload += b"data" + struct.pack("<I", len(data)) + data
        with tempfile.TemporaryDirectory() as temp, patch.object(xmb, "_run") as run:
            pcm = Path(temp) / "intro.wav"
            with wave.open(str(pcm), "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
                out.writeframes(bytes(8000 * 4))
            remux = pcm.with_suffix(".atrac.wav")
            remux.write_bytes(b"RIFF" + struct.pack("<I", len(payload)) + payload)
            audio = xmb.encode_audio(pcm, "ffmpeg", "atracdenc", audio_mode="lp2")
            self.assertEqual(run.call_args_list[0].args,
                             ("atracdenc", "-e", "atrac3", "-i", pcm, "-o", pcm.with_suffix(".oma")))
            verified = pcm.with_suffix(".at3")
            self.assertEqual(verified.read_bytes(), audio)
            run.assert_called_with("ffmpeg", "-nostdin", "-v", "error", "-xerror",
                                   "-i", verified, "-f", "null", "-")
            with self.assertRaisesRegex(xmb.PreviewError, "unexpected bitrate"):
                xmb.encode_audio(pcm, "ffmpeg", "atracdenc", audio_mode="lp4")
        chunks = dict(xmb._riff_parts(audio))
        self.assertEqual(struct.unpack("<II", chunks[b"fact"]), (6800, 1024))
        self.assertEqual(struct.unpack_from("<II", chunks[b"smpl"], 44), (1024, 7823))

    def test_preview_cli_selects_audio_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / cli.GAME_DIRNAME
            folder.mkdir()
            (folder / "EBOOT.PBP").write_bytes(b"original")
            game = object()
            with (patch.object(cli, "verify_output", return_value=[]),
                  patch.object(cli.gamedata, "locate_game", return_value=game),
                  patch.object(xmb, "build_preview", return_value=(None, None)) as preview):
                self.assertEqual(cli.main(["preview", "--out", temp]), 0)
                preview.assert_called_once_with(game, audio_mode="lp2")
                preview.reset_mock()
                self.assertEqual(cli.main(["preview", "--out", temp, "--xmb-audio", "lp4"]), 0)
                preview.assert_called_once_with(game, audio_mode="lp4")


class UsbInstallTests(unittest.TestCase):
    def test_reopen_validated_build_without_reconverting(self):
        job = gui.Job()
        with (patch.object(gui, "JOB", job), patch.object(gui, "KeepAwake"),
              patch.object(cli, "verify_output", return_value=[]) as verify,
              patch.object(cli, "cmd_setup") as setup):
            job.try_start()
            gui.run_job({"reuse": True}, Path("/output"))
        verify.assert_called_once_with(Path("/output/UNDERTALE"))
        setup.assert_not_called()
        self.assertEqual(job.snapshot(0)["result"]["folder"], "/output/UNDERTALE")

    def test_output_probe_leaves_existing_user_file(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            existing = output / ".write-test"
            existing.write_bytes(b"keep")
            self.assertEqual(gui.check_out_dir(temp), (output, None))
            self.assertEqual(existing.read_bytes(), b"keep")

    def test_port_detection_prefers_usable_release(self):
        cached = {"path": "cached.zip", "has_preprocessor": True, "tuning_supported": False}
        original = {"path": "original.zip", "has_preprocessor": True, "tuning_supported": True}
        with patch.object(gui, "inspect_port", side_effect=[cached, None, original]):
            self.assertEqual(gui.detect_port(["cached.zip", "missing.zip", "original.zip"]), original)

    def test_card_autoselect_and_disconnect_keep_local_result(self):
        result = {"out": "/local"}
        with patch.object(gui, "memory_cards", return_value=["/psp"]), patch.object(cli, "cmd_install") as install:
            gui.install_result("/local", None, result)
            self.assertEqual(install.call_args.args[0].target, "/psp")
        with patch.object(gui, "memory_cards", return_value=[]), patch.object(cli, "cmd_install") as install:
            gui.install_result("/local", None, result)
            self.assertIn("USB Connection", result["install_warning"])
            self.assertEqual(result["out"], "/local")
            install.assert_not_called()

    def test_verified_update_retains_saves_and_preserves_old_folder_on_copy_failure(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, "verify_output", return_value=[]):
            root = Path(temp)
            src = root / "out" / "UNDERTALE"
            src.mkdir(parents=True)
            mem = root / "card"
            dst = mem / "PSP/GAME/UNDERTALE"
            dst.mkdir(parents=True)
            for name in cli.OUTPUT_FILES:
                (src / name).write_bytes(b"new")
                (dst / name).write_bytes(b"old")
            (dst / "file0").write_bytes(b"save")
            (dst / "._EBOOT.PBP").write_bytes(b"metadata")
            options = SimpleNamespace(out=str(src.parent), target=str(mem), name="UNDERTALE")
            with patch.object(cli.shutil, "copyfile", side_effect=OSError("disconnected")):
                with self.assertRaises(cli.UserError):
                    cli.cmd_install(options)
            self.assertEqual((dst / "EBOOT.PBP").read_bytes(), b"old")
            self.assertEqual((dst / "file0").read_bytes(), b"save")
            cli.cmd_install(options)
            self.assertEqual((dst / "EBOOT.PBP").read_bytes(), b"new")
            self.assertEqual((dst / "file0").read_bytes(), b"save")
            backup, = (mem / "PSP").glob("UT2PSP-backup-*/UNDERTALE")
            self.assertFalse((dst / "._EBOOT.PBP").exists())
            self.assertTrue((backup / "._EBOOT.PBP").exists())
            self.assertEqual((backup / "file0").read_bytes(), b"save")
            self.assertEqual((backup / "EBOOT.PBP").read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
