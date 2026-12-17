"""Audio scheduling patches for the SHA-pinned v1.0.0 runner."""

import struct

from . import elfpatch


# The SDK creates four physical stereo outputs, each with a dedicated 64 KiB
# thread stack. The game registers its software mixer on SDK channel 0 only.
# All four SDK records still get initialized to -1, which cleanup checks.
_ONE_CHANNEL = (
    (0x088F7E58, 0x2A840004, 0x2A840001),  # slti a0,s4,1 (reserve loop)
    (0x088F7EB8, 0x2AA30004, 0x2AA30001),  # slti v1,s5,1 (create/start loop)
)

# A callback requests 1024 frames per 23.22 ms at 44.1 kHz. Give the lock
# holder up to 1 ms to finish, then use the runner's existing silence path.
# The kernel takes a pointer to a writable timeout in microseconds. The
# callback's 24-byte stack frame saves the buffer, count, instance and ra
# at offsets 0, 4, 8 and 20. Offset 12 is a private aligned scratch word.
WAIT_US = 1000
_BOUNDED_WAIT = (
    (0x088DCDF4, 0x0E2469EE, elfpatch._jal(0x088DCE50)),  # jal local wait helper
    (0x088DCE08, 0x04400011, 0x0440FFEA),  # bltz v0,0x088dcdb4 (silence on error)
    # Repurpose the beginning of the redundant lock-failure silence path.
    # A tail jump leaves ra pointing at the original callback continuation.
    (0x088DCE50, 0x00063080, 0x24080000 | WAIT_US),  # addiu t0,zero,1000
    (0x088DCE54, 0x00002825, 0xAFA8000C),  # sw t0,12(sp)
    (0x088DCE58, 0x00E02025, 0x0A2469EC),  # j sceKernelWaitSema
    (0x088DCE5C, 0x0E240EDE, 0x27A6000C),  # addiu a2,sp,12 (delay slot)
)


def patch_audio_elf(pbp: bytes, *, bounded_wait=True, single_channel=True) -> bytes:
    """Build a tuned runner from a v1.0.0 EBOOT.PBP. The switches support independent A/B tests."""
    return tune_audio(elfpatch.verified_elf(pbp), bounded_wait=bounded_wait, single_channel=single_channel)


def tune_audio(elf: bytes, *, bounded_wait=True, single_channel=True) -> bytes:
    """Apply audio changes to an ELF extracted from a verified runner."""
    elf = bytearray(elf)
    changes = (_ONE_CHANNEL if single_channel else ()) + (_BOUNDED_WAIT if bounded_wait else ())
    for address, original, _ in changes:
        if struct.unpack_from("<I", elf, elfpatch._off(address))[0] != original:
            raise elfpatch.PatchError(f"unexpected original audio instruction at 0x{address:08x}")
    for address, _, replacement in changes:
        struct.pack_into("<I", elf, elfpatch._off(address), replacement)
    return bytes(elf)
