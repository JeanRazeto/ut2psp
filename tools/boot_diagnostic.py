#!/usr/bin/env python3
"""Build a startup-diagnostic EBOOT for the SHA-pinned v1.0.0 runner.

The result records boot stages, the selected game path and heap size in BOOTTRACE.BIN on the
memory stick, which helps when the game exits silently on real hardware. Hardware debugging aid only.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ut2psp import folderboot, elfpatch, runtime_controls, xmb

GAME_PATH = b"ms0:/PSP/GAME/UNDERTALE"
TRACE_PATH = GAME_PATH + b"/BOOTTRACE.BIN\0"
CAVE = elfpatch.CAVE_VA
ABORT = 0x088FA920
PATH_RETURN = 0x088D8534
STRDUP = 0x08901E6C
CHDIR = 0x088FA354
HEAP_TOP = 0x0893D43C
HEAP_BOTTOM = 0x0893D444
RECORD = struct.Struct("<5I")
PREFETCH_FAILURE = 0x0880E5C4
CHUNK_DISPATCH = 0x0880CC98
CHUNK_ALLOCATE = 0x0880CC5C
MALLOC = 0x088FAA60
ROOM_LOAD_OPTION = 0x088041B4
READ_ALLOCATION_ABORT = 0x088060E4
MEMORY_MESSAGE = (b"UNDERTALE: Not enough memory to load game data.\n\n"
                  b"In ARK settings, set Use Extra Memory to\n"
                  b"Force MAX (or Forced), then start again.\n\n"
                  b"Press Cross or Circle to return to the menu.\0")

# Capture arguments before the SDK call, then tail-call the original target.
# The original delay slot still executes at each patched JAL.
SITES = {
    0x08804114: (0x088D847C, "enter main"),
    0x08804154: (0x0891A710, "check data.win"),
    0x088041C8: (0x0880BF5C, "parse data.win"),
    0x08804388: (0x088EA690, "create renderer"),
    0x088043B4: (0x08896FE0, "create script VM"),
    0x088043E0: (0x088DED64, "create audio system"),
    0x088043FC: (0x0888AD0C, "create runner and initialize renderer"),
    0x088045F8: (0x0888C0C0, "start first room"),
    0x0880465C: (0x0891A650, "first room ready"),
    0x08804238: (0x0891A868, "exit after missing or unparseable data.win"),
    0x08804F10: (0x0891A868, "exit after main loop"),
    0x08804F58: (0x0891A868, "exit after renderer/VM/runner setup returned null"),
    0x08805038: (0x0891A868, "exit during filesystem setup"),
}
KNOWN_ABORTS = {
    0x0880E5E8: "DataWin_parse could not allocate a whole-chunk prefetch buffer",
    READ_ALLOCATION_ABORT: "file reader could not allocate the requested data",
    0x088E0AF8: "renderer could not open ATLAS.BIN",
    0x088E0AD4: "renderer rejected the ATLAS.BIN header",
    0x088EA788: "renderer allocation failed",
    0x088DEDD8: "audio system allocation failed",
}


def jump(address):
    return 0x08000000 | (address >> 2 & 0x03FFFFFF)


def insn(op, source, target, immediate):
    return op << 26 | source << 21 | target << 16 | immediate & 0xFFFF


def load_address(register, value):
    return [insn(15, 0, register, value >> 16), insn(13, register, register, value)]


def diagnostic_elf(verified):
    """Add a native CWD fix and stage markers in the validated unused filesystem code."""
    elf = bytearray(verified)
    code = []

    def pc():
        return CAVE + len(code) * 4

    def emit(*words):
        code.extend(words)

    i = insn
    sp = 29
    # All caller-clobbered integer registers, including Allegrex extended
    # argument registers, plus ra. The wrapper performs no FP operations.
    registers = (*range(2, 16), 24, 25, 31)
    saved = {r: 20 + 4 * index for index, r in enumerate(registers)}

    trace = pc()
    emit(i(9, sp, sp, -96), i(43, sp, 1, 88))
    emit(*(i(43, sp, reg, off) for reg, off in saved.items()))
    # Caller site, v0, heap capacity, current sbrk extent, and first argument.
    emit(i(9, 31, 8, -8), i(43, sp, 8, 0), i(43, sp, 2, 4))
    emit(i(43, sp, 4, 16))
    emit(*load_address(8, HEAP_TOP))
    emit(i(35, 8, 9, 0), i(35, 8, 10, HEAP_BOTTOM - HEAP_TOP), 0x012A4823,
         i(43, sp, 9, 8), i(35, 8, 9, 4), 0x012A4823, i(43, sp, 9, 12))
    string_load = len(code)
    emit(0, 0, i(9, 0, 5, 0x302), elfpatch._jal(0x0891A6C8), i(9, 0, 6, 0o666))
    skip_write = len(code)
    emit(0, i(43, sp, 2, 92))
    emit(i(9, 2, 4, 0), i(9, sp, 5, 0), elfpatch._jal(0x0891A6D8), i(9, 0, 6, RECORD.size))
    emit(elfpatch._jal(0x0891A6C0), i(35, sp, 4, 92))
    code[skip_write] = i(1, 2, 0, len(code) - skip_write - 1)  # bltz v0
    emit(i(35, sp, 1, 88))
    emit(*(i(35, sp, reg, off) for reg, off in saved.items()))
    emit(0x00200008, i(9, sp, sp, 96))  # jr at

    abort_resume = pc()
    emit(0x27BDFFF8, 0xAFBF0004, jump(ABORT + 8), 0)

    # Set the SDK working directory to the path the runner chose, before its
    # first data stat and before the renderer's unqualified atlas open.
    chdir_copy = pc()
    emit(i(9, sp, sp, -16), i(43, sp, 31, 12), elfpatch._jal(CHDIR), i(43, sp, 4, 8))
    chdir_report = len(code)
    emit(0, i(35, sp, 4, 8), i(35, sp, 31, 12), 0x03E00008, i(9, sp, sp, 16))

    def thunk(target):
        address = pc()
        high, low = load_address(1, target)
        emit(high, jump(trace), low)
        return address

    def patch(address, original, updated):
        offset = elfpatch._off(address)
        if elf[offset:offset + len(original)] != original:
            raise ValueError(f"Unexpected instructions at {address:#010x}")
        elf[offset:offset + len(updated)] = updated

    code[chdir_report] = elfpatch._jal(thunk(STRDUP))
    for site, (target, _) in SITES.items():
        patch(site, struct.pack("<I", elfpatch._jal(target)), struct.pack("<I", elfpatch._jal(thunk(target))))
    patch(ABORT, struct.pack("<2I", 0x27BDFFF8, 0xAFBF0004), struct.pack("<2I", jump(thunk(abort_resume)), 0))
    patch(PATH_RETURN, struct.pack("<I", jump(STRDUP)), struct.pack("<I", jump(chdir_copy)))
    path = (GAME_PATH + b"\0").ljust(len(elfpatch.CAND_ORIG), b"\0")
    patch(elfpatch.CAND_VA, elfpatch.CAND_ORIG, path)

    # The runner already supports loading room contents on entry and discarding
    # the previous room. v1 contains 1 here, so byte +24 alone changes to 1.
    patch(ROOM_LOAD_OPTION, struct.pack("<I", 0xAFA00688), struct.pack("<I", 0xAFA30688))

    # CODE and STRG have dedicated resident copies. Read those copies directly
    # from disk and avoid a second allocation for either entire chunk.
    allocate_chunk = pc()
    emit(i(35, sp, 8, 0), *load_address(9, int.from_bytes(b"CODE", "little")), i(4, 8, 9, 4), 0)
    emit(*load_address(9, int.from_bytes(b"STRG", "little")), i(5, 8, 9, 3), 0)
    emit(jump(CHUNK_DISPATCH), 0x00008825)  # s1 = null buffer
    emit(jump(MALLOC), 0)
    patch(CHUNK_ALLOCATE, struct.pack("<I", elfpatch._jal(MALLOC)),
          struct.pack("<I", elfpatch._jal(allocate_chunk)))

    # The malloc failure leaves the FILE positioned at the chunk body and s1
    # (temporary buffer) null. The existing dispatch reloads FourCC from sp.
    patch(PREFETCH_FAILURE, struct.pack("<2I", 0x8F828B70, 0x240807DA),
          struct.pack("<2I", elfpatch._jal(thunk(CHUNK_DISPATCH)), 0x02802025))  # a0 = s4, chunk size

    # An essential allocation can still run out of memory. Its original
    # fprintf targets the invisible console, so show a short on-screen error.
    explain_memory = pc()
    emit(i(9, sp, sp, -32), elfpatch._jal(0x088F5664), 0)  # clear debug screen
    emit(i(9, 0, 4, 0), elfpatch._jal(0x088F5398), i(9, 0, 5, 0))
    message_load = len(code)
    emit(0, 0, elfpatch._jal(0x088F59D4), 0)
    for branch in (5, 4):  # wait for release, then wait for a new Cross/Circle press
        loop = len(code)
        emit(elfpatch._jal(0x0891A5F0), i(43, sp, 0, 4))
        emit(i(9, sp, 4, 0), elfpatch._jal(0x0891A640), i(9, 0, 5, 1))
        emit(i(35, sp, 2, 4), i(12, 2, 2, 0x6000), i(branch, 2, 0, loop - len(code) - 3), 0)
    emit(jump(0x0891A868), i(9, sp, sp, 32))
    patch(READ_ALLOCATION_ABORT, struct.pack("<2I", elfpatch._jal(ABORT), 0),
          struct.pack("<2I", elfpatch._jal(thunk(explain_memory)), 0x02202025))  # a0 = s1, read size

    # Keep diagnostic code before the analog hook and its screen text after it.
    # Assert the ranges explicitly so added trace stages cannot overwrite input.
    analog = runtime_controls._CAVE
    message = analog + len(runtime_controls._HOOK)
    code[string_load:string_load + 2] = load_address(4, pc())
    code[message_load:message_load + 2] = load_address(4, message)
    payload = struct.pack(f"<{len(code)}I", *code) + TRACE_PATH
    offset = elfpatch._off(CAVE)
    original = elf[offset:offset + elfpatch.CAVE_ORIG_LEN]
    if (CAVE + len(payload) > analog or message + len(MEMORY_MESSAGE) > CAVE + 1720 or
            hashlib.sha256(original).hexdigest() != elfpatch.CAVE_ORIG_SHA256):
        raise ValueError("The diagnostic does not fit the original inactive code region")
    elf[offset:offset + len(payload)] = payload
    text = elfpatch._off(message)
    elf[text:text + len(MEMORY_MESSAGE)] = MEMORY_MESSAGE
    return bytes(elf)


def build_pbp(original, preview):
    tuned = folderboot.tuned_pbp(original)
    start, end = struct.unpack_from("<2I", tuned, 0x20)
    elf = diagnostic_elf(tuned[start:end])
    offsets = (*struct.unpack_from("<8I", preview, 8), len(preview))
    return xmb.with_preview(tuned[:start] + elf + tuned[end:],
                            preview[offsets[2]:offsets[3]], preview[offsets[5]:offsets[6]])


def describe_trace(blob):
    paths = {elfpatch.CAND_VA: GAME_PATH.decode(), 0x08925FEC: "ms0:/PSP/GAME/Butterscotch",
             0x08926008: "ms0:/PSP/GAME/BCOTCH", 0x08926020: "host0:/", 0x0892289C: "."}
    for site, result, capacity, extent, argument in RECORD.iter_unpack(blob[:len(blob) // RECORD.size * RECORD.size]):
        if site in SITES:
            label = SITES[site][1]
        elif site == PREFETCH_FAILURE:
            label = f"stream {argument:,} bytes after prefetch allocation failed"
        elif site == READ_ALLOCATION_ABORT:
            label = f"abort: file reader allocation of {argument:,} bytes failed"
        elif CAVE <= site < CAVE + 1720:
            label = "chdir " + paths.get(argument, f"pointer 0x{argument:08x}")
        else:
            label = "abort: " + KNOWN_ABORTS.get(site, "unknown caller")
        yield (f"{site:08x} {label} | v0=0x{result:08x} | heap={capacity / 1048576:.2f} MiB"
               f" | committed={extent / 1048576:.2f} MiB")
    if len(blob) % RECORD.size:
        yield "The last trace record is incomplete."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build = sub.add_parser("build")
    for arg in ("original", "preview", "output"):
        build.add_argument(arg, type=Path)
    read = sub.add_parser("read")
    read.add_argument("trace", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        data = build_pbp(args.original.read_bytes(), args.preview.read_bytes())
        with args.output.open("xb") as out:
            out.write(data)
    else:
        print("\n".join(describe_trace(args.trace.read_bytes())))


if __name__ == "__main__":
    main()
