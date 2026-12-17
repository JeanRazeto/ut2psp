"""Helpers for patching a COPY of the supported runner (v1.0.0 EBOOT.PBP).

Safety rules (see CONTRIBUTING.md and docs/runtime-notes.md): check the exact input SHA-256, assert every
original byte before writing, produce a new buffer (the input is never modified) and never commit
patched output. Only the v1.0.0 runner below is supported.
"""
import hashlib
import struct

KNOWN_PBP_SHA256 = "d59ac61cf0ddab3916f0a6c5a8852993af446a55f3af4d7a3af62e12bf0f14d9"
TEXT_VA, TEXT_OFF = 0x08804000, 0x100          # PT_LOAD #1 (R+X): file offset = va - TEXT_VA + TEXT_OFF
DATA_VA_START, DATA_OFF_START, DATA_FILESZ = 0x089300BC, 0x0012C0BC, 0xD1E4   # PT_LOAD #2 (R+W)
CAVE_VA = 0x0887F4C8                            # dead NoopFileSystem_* block (no callers), 1720 bytes
CAVE_ORIG_LEN = 244                             # bytes of the cave that the boot diagnostic overwrites
CAVE_ORIG_SHA256 = "f755c678ee08608b921b2b55bb26199014905e40f16b81373ca9e628c2529d8b"  # original first 244 bytes
CAND_VA, CAND_ORIG = 0x08925FD0, b"ms0:/PSP/GAME/butterscotch\0"   # getDefaultPath first candidate


class PatchError(Exception):
    pass


def _jal(target):
    return 0x0C000000 | ((target >> 2) & 0x03FFFFFF)


def _off(va):
    """File offset of a virtual address in the TEXT segment (file = va - TEXT_VA + 0x100)."""
    return va - TEXT_VA + TEXT_OFF


def _off_data(va):
    """File offset of a virtual address in the DATA segment (different mapping from _off!)."""
    if not DATA_VA_START <= va < DATA_VA_START + DATA_FILESZ:
        raise PatchError(f"0x{va:08x} is outside the data segment file image")
    return va - DATA_VA_START + DATA_OFF_START


def split_pbp(pbp: bytes):
    """Return dict of PBP parts: sfo, icon0, pic1, elf."""
    if pbp[:4] != b"\0PBP":
        raise PatchError("not a PBP file")
    o = struct.unpack("<8I", pbp[8:40])
    return {"sfo": pbp[o[0]:o[1]], "icon0": pbp[o[1]:o[2]], "pic1": pbp[o[4]:o[5]], "elf": pbp[o[6]:o[7]]}


def verified_elf(pbp: bytes) -> bytes:
    """Check the source runner before applying any executable patches."""
    if hashlib.sha256(pbp).hexdigest() != KNOWN_PBP_SHA256:
        raise PatchError("Runtime patches require the original v1.0.0 PSP runtime (EBOOT.PBP). "
                         "Use an untouched copy from that release as input.")
    elf = split_pbp(pbp)["elf"]
    if elf[:4] != b"\x7fELF":
        raise PatchError("DATA.PSP is not an ELF")
    return elf
