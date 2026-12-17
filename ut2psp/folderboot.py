"""Prepare a native PSP/GAME EBOOT with audio and battle input tuning."""

import struct

from . import elfpatch, runtime_audio, runtime_controls


def tuned_pbp(pbp: bytes) -> bytes:
    """Replace DATA.PSP in place within a new PBP; preserve all other sections."""
    elf = elfpatch.verified_elf(pbp)
    patched = runtime_controls.patch_battle_analog(runtime_audio.tune_audio(elf))
    start, end = struct.unpack_from("<2I", pbp, 0x20)
    if len(patched) != end - start:
        raise elfpatch.PatchError("tuned DATA.PSP does not fit the original PBP section")
    return pbp[:start] + patched + pbp[end:]
