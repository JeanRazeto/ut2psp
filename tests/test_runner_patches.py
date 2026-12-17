import os
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ut2psp import elfpatch, folderboot, runtime_audio, runtime_controls

# Optional: set UT2PSP_RUNNER_PBP to the v1.0.0 EBOOT.PBP to run the checks against the real runner.
REAL_PBP = Path(os.environ.get("UT2PSP_RUNNER_PBP", "/nonexistent"))


def fake_pbp():
    sfo = b"\0PSFxMG\0yy"
    parts = [sfo, b"\x89PNGicon", b"", b"", b"\x89PNGpic", b"", b"\x7fELF" + b"\0" * 60]
    off = 0x28
    offs = []
    body = b""
    for p in parts:
        offs.append(off + len(body))
        body += p
    offs.append(off + len(body))
    hdr = b"\0PBP" + struct.pack("<I", 0x10000) + struct.pack("<8I", *offs[:8])
    return hdr + body


class PatchTests(unittest.TestCase):
    def test_data_segment_offset_mapping(self):
        # data segment: file offset = va - 0x08804000 (NOT +0x100 like the text segment)
        self.assertEqual(elfpatch._off_data(0x0893B340), 0x0893B340 - 0x08804000)
        self.assertEqual(elfpatch._off(0x0893B340), 0x0893B340 - 0x08804000 + 0x100)
        with self.assertRaises(elfpatch.PatchError):
            elfpatch._off_data(0x08804000)

    def test_refuses_unknown_binary(self):
        with self.assertRaises(elfpatch.PatchError):
            elfpatch.verified_elf(fake_pbp())
        with self.assertRaises(elfpatch.PatchError):
            folderboot.tuned_pbp(fake_pbp())

    def test_split_pbp_rejects_non_pbp(self):
        with self.assertRaises(elfpatch.PatchError):
            elfpatch.split_pbp(b"not a pbp")

    @unittest.skipUnless(REAL_PBP.is_file(), "release EBOOT.PBP not present")
    def test_folder_keeps_pbp_metadata_and_only_changes_the_runner(self):
        pbp = REAL_PBP.read_bytes()
        tuned = folderboot.tuned_pbp(pbp)
        start, end = struct.unpack_from("<2I", pbp, 0x20)
        self.assertEqual(len(tuned), len(pbp))
        self.assertEqual(tuned[:start], pbp[:start])
        self.assertEqual(tuned[end:], pbp[end:])
        self.assertNotEqual(tuned[start:end], pbp[start:end])
        expected = runtime_controls.patch_battle_analog(runtime_audio.tune_audio(elfpatch.verified_elf(pbp)))
        self.assertEqual(tuned[start:end], expected)


if __name__ == "__main__":
    unittest.main()
