"""Synthetic format/decoder tests. No game or proprietary binary fixtures."""
from pathlib import Path
import struct
import tempfile
import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from inspect_eboot import Image, bounded, cstring, decode, sfo, signed16


def tiny_elf():
    names = b'\0.text\0.shstrtab\0'
    hdr = struct.pack('<16sHHIIIIIHHHHHH', b'\x7fELF\x01\x01\x01' + bytes(9),
                      2, 8, 1, 0x08804000, 0, 52, 0, 52, 0, 0, 40, 3, 2)
    sections = bytes(40)
    sections += struct.pack('<10I', 1, 1, 6, 0x08804000, 172, 4, 0, 0, 4, 0)
    sections += struct.pack('<10I', 7, 3, 0, 0, 176, len(names), 0, 0, 1, 0)
    return hdr + sections + bytes(4) + names


class FormatTests(unittest.TestCase):
    def read_image(self, b):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'test.bin'
            p.write_bytes(b)
            return Image(p)

    def test_bounded_reads(self):
        self.assertEqual(bounded(b'abc', 1, 2), b'bc')
        for off, size in [(-1, 1), (1, -1), (2, 2)]:
            with self.assertRaises(ValueError):
                bounded(b'abc', off, size)

    def test_strings_require_terminator(self):
        self.assertEqual(cstring(b'abc\0def', 0), 'abc')
        with self.assertRaises(ValueError):
            cstring(b'abc', 0)

    def test_sfo_integer(self):
        data = struct.pack('<5I', 0x46535000, 0x101, 36, 44, 1)
        data += struct.pack('<HHIII', 0, 0x404, 4, 4, 0)
        data += b'MEMSIZE\0' + struct.pack('<I', 1)
        self.assertEqual(sfo(data), {'MEMSIZE': 1})

    def test_plain_elf_and_va_mapping(self):
        i = self.read_image(tiny_elf())
        self.assertEqual(i.entry, 0x08804000)
        self.assertEqual(i.at(0x08804000, 4), bytes(4))
        with self.assertRaises(ValueError):
            i.at(0x08804002, 4)

    def test_pbp_container(self):
        params = struct.pack('<5I', 0x46535000, 0x101, 20, 20, 0)
        b = struct.pack('<10I', 0x50425000, 0x10000, 40, 60, 60, 60, 60, 60, 60, 60 + len(tiny_elf()))
        i = self.read_image(b + params + tiny_elf())
        self.assertEqual(i.base, 60)
        self.assertEqual(i.data, tiny_elf())

    def test_reject_descending_pbp_offsets(self):
        b = struct.pack('<10I', 0x50425000, 0x10000, 40, 39, 40, 40, 40, 40, 40, 40)
        with self.assertRaises(ValueError):
            self.read_image(b)

    def test_reject_truncated_section_table(self):
        with self.assertRaises(ValueError):
            self.read_image(tiny_elf()[:90])

    def test_reject_non_mips_and_big_endian(self):
        b = bytearray(tiny_elf())
        b[18:20] = struct.pack('<H', 3)
        with self.assertRaises(ValueError):
            self.read_image(b)
        b = bytearray(tiny_elf())
        b[5] = 2
        with self.assertRaises(ValueError):
            self.read_image(b)


class DecoderTests(unittest.TestCase):
    def test_sign_extension(self):
        self.assertEqual([signed16(x) for x in (0, 32767, 32768, 65535)], [0, 32767, -32768, -1])

    def test_jump_uses_pc_plus_four_region(self):
        text, target, flow = decode(0x0c000001, 0x0ffffffc)
        self.assertEqual(target, 0x10000004)
        self.assertTrue(flow)

    def test_backwards_branch_and_likely(self):
        self.assertEqual(decode(0x1040ffff, 0x08804000)[1], 0x08804000)
        self.assertTrue(decode(0x50400001, 0x08804000)[0].startswith('beql '))

    def test_register_indirect_call(self):
        self.assertEqual(decode(0x0040f809, 0)[0], 'jalr ra, v0')

    def test_raw_unknown_not_nop(self):
        self.assertTrue(decode(0x48000000, 0)[0].startswith('.word'))
        self.assertEqual(decode(0, 0)[0], 'nop')

    def test_target_runtime_key_instructions(self):
        self.assertEqual(decode(0x2405014d, 0)[0], 'addiu a1, zero, 333')
        self.assertEqual(decode(0x460cc303, 0)[0], 'div.s f12, f24, f12')
        self.assertEqual(decode(0x7c0259c4, 0)[0], 'ins v0, zero, 7, 5')


if __name__ == '__main__':
    unittest.main()
