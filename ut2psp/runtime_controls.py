"""Battle-only analog nub support for the v1.0.0 PSP runner."""

import hashlib
import struct

from . import elfpatch


_READ_CALL = 0x0880474C
_CAVE = 0x0887F7FC  # Unused NoopFileSystem methods (dead code in the runner).
_CAVE_SHA256 = "73ef2d930d4974b404bd95590919d601bfcdd0391b647b0c7b900f414f462a03"

# Linked little-endian MIPS from patches/battle_analog.s. Sample input is
# unchanged outside the named rooms. The existing key dispatcher handles
# presses and releases after the hook, including on battle exit.
_HOOK = bytes.fromhex("""
e0ffbd27 1c00bfaf 1800b0af 1400b1af 9269240e 21808000 30004018 1000a2af
1400c88e 2d000011 00000000 0000048d 2a008010 00000000 00008990 72000a24
26002a15 00000000 01001104 00000000 a400f127 00002892 20000011 21282002
ca0d240e 00000000 04004010 14003126 1400c88e f7ff0010 0000048d 0400088e
a0000931 09002015 08000a92 5800492d 05002015 a800492d 04002015 00000000
02000010 20000835 80000835 50000931 09002015 09000a92 5800492d 05002015
a800492d 04002015 00000000 02000010 40000835 10000835 040008ae 1000a28f
1400b18f 1800b08f 1c00bf8f 0800e003 2000bd27
726f6f6d 5f626174 746c6500 00000000 00000000
726f6f6d 5f666c6f 77657978 00000000 00000000
726f6f6d 5f666c6f 77657962 6174746c 65000000
726f6f6d 5f666173 74626174 746c6500 00000000
726f6f6d 5f73746f 72796261 74746c65 00000000 00000000
""")


def patch_battle_analog(elf: bytes) -> bytes:
    """Apply the input change to an ELF extracted from a verified runner."""
    call = elfpatch._off(_READ_CALL)
    cave = elfpatch._off(_CAVE)
    if elf[call:call + 8] != bytes.fromhex("9269240e 01000524"):
        raise elfpatch.PatchError("unexpected controller sampling call or delay slot")
    if hashlib.sha256(elf[cave:cave + len(_HOOK)]).hexdigest() != _CAVE_SHA256:
        raise elfpatch.PatchError("unexpected controller hook storage region")
    patched = bytearray(elf)
    struct.pack_into("<I", patched, call, elfpatch._jal(_CAVE))
    patched[cave:cave + len(_HOOK)] = _HOOK
    return bytes(patched)
