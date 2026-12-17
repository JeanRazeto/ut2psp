"""Mux XMB-sized, short-GOP H.264 into the PSP's 2048-byte PSMF packs.

The container layout is documented by TotalKommando's psp-media-toolkit:
https://github.com/TotalKommando/psp-media-toolkit
"""
import re
import struct

SECTOR = 2048
TICKS_PER_FRAME = 3003
FIRST_PTS = 90000
MUX_RATE = 25000


def _clock(value):
    base, ext = divmod(value, 300)
    # MPEG-2 SCR, with marker bits interleaved with the base and extension.
    bits = (1 << 46 | (base >> 30) << 43 | 1 << 42 |
            ((base >> 15) & 0x7fff) << 27 | 1 << 26 |
            (base & 0x7fff) << 11 | 1 << 10 | ext << 1 | 1)
    return bits.to_bytes(6, "big")


def _timestamp(prefix, ticks):
    value = (prefix << 36 | (ticks >> 30) << 33 | 1 << 32 |
             ((ticks >> 15) & 0x7fff) << 17 | 1 << 16 |
             (ticks & 0x7fff) << 1 | 1)
    return value.to_bytes(5, "big")


def _packet(stream, payload):
    return b"\0\0\1" + struct.pack(">BH", stream, len(payload)) + payload


def _groups(video):
    groups = []
    frame = bytearray()
    idr = False
    starts = list(re.finditer(rb"\x00\x00(?:\x00)?\x01", video))
    ends = [m.start() for m in starts[1:]] + [len(video)]

    def push():
        if idr:
            groups.append([])
        if not groups:
            raise ValueError("PSMF expects its first access unit to be an IDR")
        groups[-1].append(bytes(frame))

    for start, end in zip(starts, ends):
        if start.end() == end:
            raise ValueError("Empty H.264 NAL unit")
        kind = video[start.end()] & 31
        if kind == 9 and frame:
            push()
            frame.clear()
            idr = False
        if kind == 12 or (kind == 6 and video[start.end() + 1:start.end() + 2] == b"\x05"):
            continue  # Filler and encoder-version messages are irrelevant to the preview.
        frame.extend(video[start.start():end])
        idr |= kind == 5
    if frame:
        push()
    return groups


def _sectors(groups):
    frame_index = 0
    sectors = []
    for index, frames in enumerate(groups):
        sizes = [len(frame) for frame in frames]
        # A PSMF private-stream directory precedes each group of pictures.
        control = (0, 0, 1, 1, 0, 0) if index == 0 else (0, 1, 1, 2, 0, 0)
        directory = b"\x01\xe0" + struct.pack(">8H", *control, 2 + 4 * len(sizes), len(sizes))
        for i, size in enumerate(sizes):
            directory += struct.pack(">HH", 0 if i == len(sizes) - 1 else 0x80, size)
        first = _packet(0xbf, directory)
        if index == 0:
            first = bytes.fromhex("000001bb000c80c35180f07fb9e050bde008") + first
        pts = FIRST_PTS + frame_index * TICKS_PER_FRAME
        stamp = _timestamp(3, pts) + _timestamp(1, pts - TICKS_PER_FRAME) + b"\x1e\x60\x50"
        frame_index += len(frames)
        payload = b"".join(frames)
        pos = 0
        while pos < len(payload):
            remaining = SECTOR - 14 - len(first) - 9 - len(stamp)
            count = min(remaining, len(payload) - pos)
            padding = remaining - count
            stuffing = padding if padding < 6 else 0
            flags = 0xc1 if stamp else 0
            extra = stamp + b"\xff" * stuffing
            body = bytes((0x81, flags, len(extra))) + extra + payload[pos:pos + count]
            pack_payload = first + _packet(0xe0, body)
            if padding >= 6:
                pack_payload += _packet(0xbe, b"\xff" * (padding - 6))
            sectors.append(pack_payload)
            pos += count
            first, stamp = b"", b""
    total = frame_index * TICKS_PER_FRAME
    pace = max(44237, min(TICKS_PER_FRAME * 300, total * 300 // len(sectors)))
    scr = (FIRST_PTS - TICKS_PER_FRAME - 76850) * 300
    return b"".join(b"\0\0\1\xba" + _clock(scr + i * pace) + b"\x01\x86\xa3\xf8" + sector
                    for i, sector in enumerate(sectors))


def make_icon(video, expected_frames):
    groups = _groups(video)
    frame_count = sum(map(len, groups))
    if not groups or frame_count != expected_frames:
        raise ValueError(f"Expected {expected_frames} H.264 access units, got {frame_count}")
    if any(len(group) > 16 or max(map(len, group)) > 65535 for group in groups):
        raise ValueError("H.264 stream exceeds XMB access-unit limits")
    stream = _sectors(groups)
    header = bytearray(SECTOR)
    struct.pack_into(">8sII", header, 0, b"PSMF0014", SECTOR, len(stream))
    start = FIRST_PTS.to_bytes(6, "big")
    end = (FIRST_PTS + frame_count * TICKS_PER_FRAME).to_bytes(6, "big")
    struct.pack_into(">I6s6sII2BI6s6sHIH", header, 0x50, 0x3e, start, end, MUX_RATE, 90000,
                     1, 1, 0x24, start, end, 1, 0x12, 1)
    header[0x82:0x92] = bytes((0xe0, 0, 0x20, 0x50)) + bytes(8) + bytes((9, 5, 0, 0))
    return bytes(header) + stream
