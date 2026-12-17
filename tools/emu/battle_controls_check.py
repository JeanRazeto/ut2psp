"""Run the real PSP polling and key dispatch with fake PSP controller samples.

Usage: python tools/emu/battle_controls_check.py path/to/EBOOT.PBP [--built]
Use --built to test a prepared folder's EBOOT directly.
Requires Unicorn. Only SDK input, strcmp, and the key-event sinks are stubbed.
"""

import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_MIPS, UC_HOOK_CODE, UC_MODE_LITTLE_ENDIAN, UC_MODE_MIPS32, Uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ut2psp import elfpatch, runtime_audio, runtime_controls


START, DONE = 0x0880474C, 0x0880476C
MEMORY, STACK = 0x0A000000, 0x0B008000
PAD, ROOM, NAME, MAP = STACK + 24, MEMORY + 0x1000, MEMORY + 0x1100, MEMORY + 0x1200
DIRECTIONS = {16: 38, 32: 39, 64: 40, 128: 37, 16384: 90}


def check(pbp, built=False):
    if built:
        elf = elfpatch.split_pbp(pbp)["elf"]
    else:
        elf = runtime_controls.patch_battle_analog(runtime_audio.patch_audio_elf(pbp))
    mu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    mu.mem_map(0x08800000, 0x300000)
    phoff = struct.unpack_from("<I", elf, 28)[0]
    phsize, phnum = struct.unpack_from("<HH", elf, 42)
    for index in range(phnum):
        kind, off, va, _, length = struct.unpack_from("<5I", elf, phoff + index * phsize)
        if kind == 1:
            mu.mem_write(va, elf[off:off + length])
    mu.mem_map(MEMORY, 0x2000)
    mu.mem_map(STACK - 0x8000, 0x10000)
    mu.mem_write(MEMORY + 240, struct.pack("<I", MEMORY + 0x300))
    mu.mem_write(0x0893D394, struct.pack("<II", len(DIRECTIONS), MAP))
    mu.mem_write(MAP, b"".join(struct.pack("<II", *pair) for pair in DIRECTIONS.items()))
    keys = []
    sample = None
    result = 1

    def ret(value):
        mu.reg_write(reg.UC_MIPS_REG_V0, value)
        mu.reg_write(reg.UC_MIPS_REG_PC, mu.reg_read(reg.UC_MIPS_REG_RA))

    def read_pad(uc, pc, size, _):
        assert uc.reg_read(reg.UC_MIPS_REG_A0) == PAD
        assert uc.reg_read(reg.UC_MIPS_REG_A1) == 1
        uc.mem_write(PAD, sample)
        ret(result & 0xFFFFFFFF)

    def compare(uc, pc, size, _):
        lhs = bytes(uc.mem_read(uc.reg_read(reg.UC_MIPS_REG_A0), 20)).split(b"\0", 1)[0]
        rhs = bytes(uc.mem_read(uc.reg_read(reg.UC_MIPS_REG_A1), 20)).split(b"\0", 1)[0]
        ret(int(lhs != rhs))

    def key(uc, pc, size, event):
        assert uc.reg_read(reg.UC_MIPS_REG_A0) == MEMORY + 0x300
        keys.append((event, uc.reg_read(reg.UC_MIPS_REG_A1)))
        ret(0)

    for addr, callback, extra in ((0x0891A648, read_pad, None), (0x08903728, compare, None),
                                  (0x08890640, key, "down"), (0x08890664, key, "up")):
        mu.hook_add(UC_HOOK_CODE, callback, extra, begin=addr, end=addr)

    def frame(room="room_battle", x=128, y=128, buttons=0, read_result=1):
        nonlocal sample, result
        sample = struct.pack("<IIBB6x", 0, buttons, x, y)
        result = read_result
        if room is not None:
            mu.mem_write(NAME, room.encode().ljust(24, b"\0"))
        mu.mem_write(ROOM, struct.pack("<I", NAME))
        mu.mem_write(MEMORY + 20, struct.pack("<I", ROOM if room is not None else 0))
        for r, value in ((reg.UC_MIPS_REG_A0, PAD), (reg.UC_MIPS_REG_SP, STACK),
                         (reg.UC_MIPS_REG_GP, 0x08944720), (reg.UC_MIPS_REG_S6, MEMORY)):
            mu.reg_write(r, value)
        keys.clear()
        mu.emu_start(START, DONE, count=2000)
        assert mu.reg_read(reg.UC_MIPS_REG_SP) == STACK
        assert mu.reg_read(reg.UC_MIPS_REG_PC) == DONE
        return list(keys)

    frame()  # The original runner initializes its previous mask to all bits set.
    assert frame(x=88, y=167) == []
    assert frame(x=87, y=168, buttons=16384) == [("down", 40), ("down", 37), ("down", 90)]
    assert frame(x=87, y=168, buttons=16384) == []
    assert frame(x=87, y=168, buttons=32) == [("down", 39), ("up", 37), ("up", 90)]
    assert frame("room_ruins2", x=87, y=168, buttons=32) == [("up", 40)]
    assert frame("room_ruins2") == [("up", 39)]
    assert frame("room_fire_core_freebattle", x=255) == []
    assert frame(None, x=255) == []
    assert frame(x=255, read_result=0) == []
    assert frame(x=255, read_result=-1) == []
    for room in ("room_battle", "room_floweyx", "room_floweybattle", "room_fastbattle", "room_storybattle"):
        assert frame(room, x=255, y=0) == [("down", 38), ("down", 39)], room
        assert frame(room) == [("up", 38), ("up", 39)], room
    print("PASS: battle input, transitions, dead zone, diagonals, D-pad priority and failed reads")


if __name__ == "__main__":
    check(Path(sys.argv[1]).read_bytes(), built="--built" in sys.argv[2:])
