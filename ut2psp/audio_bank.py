"""Structural checks for the PSP runtime's packed version-0 sound bank.

Layout confirmed against pspInit at 0x088d9868 in the supplied ELF and the
preprocessor's _build_audio_bins. This validates metadata, not audible fidelity.
"""
import struct

HEADER = struct.Struct('<BHH')
SOUND = struct.Struct('<HIHHH')
AUDIO = struct.Struct('<IIHBBBBH')


def validate_audio_bank(bank: bytes, payload_size: int):
    """Return errors without reading the potentially large SOUNDS.BIN payload."""
    if len(bank) < HEADER.size:
        return ['SOUNDBNK.BIN: truncated header']
    version, sounds, audio = HEADER.unpack_from(bank)
    if version != 0:
        return [f'SOUNDBNK.BIN: unsupported version {version} (expected 0)']
    required = HEADER.size + sounds * SOUND.size + audio * AUDIO.size
    if len(bank) < required:
        return [f'SOUNDBNK.BIN: truncated tables (need {required} bytes, have {len(bank)})']
    problems = []
    for idx in range(sounds):
        ref, flags, gain, pitch, reserved = SOUND.unpack_from(bank, HEADER.size + idx * SOUND.size)
        if ref != 0xffff and ref >= audio:
            problems.append(f'SOUNDBNK.BIN: sound {idx} references audio {ref}, count is {audio}')
    start = HEADER.size + sounds * SOUND.size
    for idx in range(audio):
        off, size, rate, channels, bits, fmt, pad1, pad2 = AUDIO.unpack_from(bank, start + idx * AUDIO.size)
        if off + size > payload_size:
            problems.append(f'SOUNDBNK.BIN: audio {idx} ends at {off + size}, beyond SOUNDS.BIN ({payload_size} bytes)')
        if not size:  # explicit empty/decode-failed slot
            continue
        if not rate or channels != 1 or (fmt, bits) not in ((0, 8), (0, 16), (1, 4)):
            problems.append(f'SOUNDBNK.BIN: audio {idx} has unsupported encoding (rate={rate}, channels={channels}, bits={bits}, format={fmt})')
    return problems
