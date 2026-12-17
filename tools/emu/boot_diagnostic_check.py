"""Machine-code smoke test for the boot diagnostic builder (tools/boot_diagnostic.py)."""
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_MIPS, UC_MODE_MIPS32, UC_MODE_LITTLE_ENDIAN, UC_HOOK_CODE
from unicorn import mips_const as regs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import boot_diagnostic as diag
from ut2psp import elfpatch

SP = 0x0B010000
STOP = 0x08800000


def check(pbp, *, fail_open=False):
    elf = elfpatch.split_pbp(pbp)["elf"]
    mu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    mu.mem_map(STOP, 0x400000)
    mu.mem_map(SP - 0x10000, 0x20000)
    phoff = struct.unpack_from("<I", elf, 28)[0]
    phsize, phcount = struct.unpack_from("<HH", elf, 42)
    for index in range(phcount):
        kind, off, va, _, length = struct.unpack_from("<5I", elf, phoff + index * phsize)
        if kind == 1:
            mu.mem_write(va, elf[off:off + length])
    mu.mem_write(diag.HEAP_TOP, struct.pack("<3I", 0x0A000000, 0x08E00000, 0x08C00000))
    events = []

    def read(reg):
        return mu.reg_read(getattr(regs, "UC_MIPS_REG_" + reg))

    def write(reg, value):
        mu.reg_write(getattr(regs, "UC_MIPS_REG_" + reg), value & 0xFFFFFFFF)

    def string(address):
        return bytes(mu.mem_read(address, 128)).split(b"\0", 1)[0]

    def ret(value):
        write("V0", value)
        write("PC", read("RA"))

    def fopen(*_):
        assert string(read("A0")) == diag.TRACE_PATH[:-1]
        assert read("A1") == 0x302 and read("A2") == 0o666
        ret(-2 if fail_open else 7)

    def fwrite(*_):
        assert read("A0") == 7 and read("A2") == diag.RECORD.size
        events.append(diag.RECORD.unpack(bytes(mu.mem_read(read("A1"), diag.RECORD.size))))
        ret(diag.RECORD.size)

    def close(*_):
        assert read("A0") == 7
        ret(0)

    def snprintf(*_):
        assert string(read("A2")) == b"%s/data.win"
        path = string(read("A3")) + b"/data.win\0"
        assert len(path) < read("A1")
        mu.mem_write(read("A0"), path)
        ret(len(path) - 1)

    def getstat(*_):
        assert string(read("A0")) == diag.GAME_PATH + b"/data.win"
        ret(0)

    def chdir(*_):
        assert string(read("A0")) == diag.GAME_PATH
        ret(0)

    def strdup(*_):
        assert string(read("A0")) == diag.GAME_PATH
        ret(read("A0"))

    allocations = []
    allocated = 0
    chunk_bytes = 5_264_628

    def malloc(*_):
        assert read("A0") == chunk_bytes
        allocations.append(read("A0"))
        ret(allocated)

    screen = []
    buttons = iter([0x4000, 0, 0, 0x4000])

    def print_screen(*_):
        address = read("A0")
        screen.append(bytes(mu.mem_read(address, len(diag.MEMORY_MESSAGE))))
        ret(0)

    def poll_pad(*_):
        assert read("A1") == 1
        mu.mem_write(read("A0") + 4, struct.pack("<I", next(buttons)))
        ret(1)

    def no_op(*_):
        ret(0)

    hooks = {0x0891A6C8: fopen, 0x0891A6D8: fwrite, 0x0891A6C0: close,
             0x08900BF8: snprintf, 0x0891A710: getstat, diag.CHDIR: chdir, diag.STRDUP: strdup,
             0x088FAA60: malloc, 0x088F5664: no_op, 0x088F5398: no_op,
             0x088F59D4: print_screen, 0x0891A5F0: no_op, 0x0891A640: poll_pad}
    for address, hook in hooks.items():
        mu.hook_add(UC_HOOK_CODE, hook, begin=address, end=address)
    # Actual first startup JAL, original path probe, chdir, and original return.
    write("SP", SP)
    write("V0", 0x1234)
    mu.emu_start(0x08804114, 0x0880411C, count=3000)
    assert read("SP") == SP
    assert read("PC") == 0x0880411C
    assert string(read("V0")) == diag.GAME_PATH
    if fail_open:
        assert events == []
        return
    assert events[0][:4] == (0x08804114, 0x1234, 20 << 20, 2 << 20)
    assert events[1][1:] == (0, 20 << 20, 2 << 20, elfpatch.CAND_VA)
    assert "chdir " + diag.GAME_PATH.decode() in list(diag.describe_trace(diag.RECORD.pack(*events[1])))[0]
    # Abort trampoline must record its real caller and replay the original prologue.
    write("SP", SP)
    write("RA", 0x088E0B00)
    mu.emu_start(diag.ABORT, diag.ABORT + 8, count=2000)
    assert read("PC") == diag.ABORT + 8
    assert read("SP") == SP - 8
    assert bytes(mu.mem_read(SP - 4, 4)) == struct.pack("<I", 0x088E0B00)
    assert events[2][0] == 0x088E0AF8
    # CODE and STRG go straight to the file-backed dispatch without allocating.
    write("SP", SP)
    write("S4", chunk_bytes)
    for fourcc in (b"CODE", b"STRG"):
        mu.mem_write(SP, fourcc)
        mu.emu_start(diag.CHUNK_ALLOCATE, 0x0880C5AC, count=2000)
        assert read("PC") == 0x0880C5AC
        assert read("SP") == SP and read("S1") == 0
        assert read("V0") == int.from_bytes(fourcc, "little")
    assert allocations == [] and len(events) == 3
    # Other chunks retain buffering unless malloc fails.
    mu.mem_write(SP, b"ROOM")
    mu.emu_start(diag.CHUNK_ALLOCATE, 0x0880C5AC, count=2000)
    assert read("PC") == 0x0880C5AC and read("S1") == 0
    assert read("V0") == int.from_bytes(b"ROOM", "little")
    assert events[3] == (diag.PREFETCH_FAILURE, 0, 20 << 20, 2 << 20, chunk_bytes)
    # A successful allocation follows the original buffered path.
    allocated = 0x08A00000
    mu.emu_start(diag.CHUNK_ALLOCATE, 0x0880CC6C, count=2000)
    assert read("PC") == 0x0880CC6C and read("S1") == allocated and len(events) == 4
    # A separate essential allocation failure still stops with a visible error.
    write("S1", 5_239_536)
    mu.emu_start(diag.READ_ALLOCATION_ABORT, 0x0891A868, count=2000)
    assert read("PC") == 0x0891A868 and read("SP") == SP
    assert screen == [diag.MEMORY_MESSAGE]
    assert events[4][0] == diag.READ_ALLOCATION_ABORT and events[4][4] == 5_239_536
    write("V1", 1)
    mu.emu_start(diag.ROOM_LOAD_OPTION, diag.ROOM_LOAD_OPTION + 4, count=5)
    assert bytes(mu.mem_read(SP + 1672, 4)) == b"\x01\x00\x00\x00"


if __name__ == "__main__":
    pbp = Path(sys.argv[1]).read_bytes()
    check(pbp)
    check(pbp, fail_open=True)
    print("PASS: native path, tracing, buffered and file-backed reads, and the out-of-memory screen")
