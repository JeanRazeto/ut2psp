"""Run the PSP audio tuning in Unicorn with deterministic SDK and mixer stubs.

    python tools/emu/runtime_audio_check.py stock/EBOOT.PBP [--built tuned/EBOOT.PBP]

Executes the real SDK channel setup, output thread, callback and teardown. A
marker mixer distinguishes a call to mixAudio from a zero-filled block. Lock
durations are supplied by the test, not measured PSP or PPSSPP timings.
"""

import struct
import sys
import unittest
from pathlib import Path

from unicorn import UC_ARCH_MIPS, UC_HOOK_CODE, UC_MODE_LITTLE_ENDIAN, UC_MODE_MIPS32, Uc
from unicorn import mips_const as reg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ut2psp import elfpatch, runtime_audio


GP = 0x08944720
STOP = 0x08800000
SP = 0x0B010000
STATE = 0x0A000000
BUFFER = 0x0A220100
COUNTER = 0x0893D3A0
TERMINATE = 0x0893D410
SDK_INIT = 0x088F7DB4
SDK_END = 0x088F802C
SDK_SET_CALLBACK = 0x088F7D04
SDK_CHANNEL_THREAD = 0x088F7B7C
CALLBACK = 0x088DCD88
FRAMES = 1024
MARKER = struct.pack("<hh", 701, -3301) * FRAMES


class Machine:
    def __init__(self, elf):
        self.mu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
        self.mu.mem_map(STOP, 0x300000)
        # Load both original PT_LOAD segments, including their zero-initialized BSS.
        phoff = struct.unpack_from("<I", elf, 28)[0]
        phsize, phnum = struct.unpack_from("<HH", elf, 42)
        for i in range(phnum):
            kind, off, va, _, length = struct.unpack_from("<5I", elf, phoff + i * phsize)
            if kind == 1:
                self.mu.mem_write(va, elf[off:off + length])
        self.mu.mem_map(STATE, 0x230000)
        self.mu.mem_map(SP - 0x10000, 0x20000)
        self.mu.reg_write(reg.UC_MIPS_REG_GP, GP)
        self.write32(STATE + 0x201870, 31)
        self.mu.mem_write(STATE + 0x201868, b"\1")
        self.lock_us = 0
        self.lock_error = False
        self.reserve_error = False
        self.thread_error = False
        self.blocks = []
        self.reserves = []
        self.creates = []
        self.starts = []
        self.releases = []
        self.deletes = []
        self.waits = []
        self.signals = 0
        self.mix_count = 0
        self.silence_bytes = 0
        hooks = {
            0x0891A678: self.reserve, 0x0891A680: self.release,
            0x0891A808: self.create, 0x0891A818: self.start,
            0x0891A810: self.delete, 0x0891A820: lambda *_: 0,
            0x0891A670: self.output, 0x0891A7B8: self.poll,
            0x0891A7B0: self.wait, 0x0891A7A8: self.signal,
            0x088DC36C: self.mix, 0x08903B78: self.clear,
        }
        for address, function in hooks.items():
            self.mu.hook_add(UC_HOOK_CODE, self.hook, function, begin=address, end=address)

    def write32(self, addr, word):
        self.mu.mem_write(addr, struct.pack("<I", word))

    def word(self, addr):
        return struct.unpack("<I", self.mu.mem_read(addr, 4))[0]

    def hook(self, uc, addr, size, function):
        args = (uc.reg_read(r) for r in (reg.UC_MIPS_REG_A0, reg.UC_MIPS_REG_A1,
                                          reg.UC_MIPS_REG_A2, reg.UC_MIPS_REG_A3))
        result = function(*args)
        uc.reg_write(reg.UC_MIPS_REG_V0, result & 0xFFFFFFFF)
        uc.reg_write(reg.UC_MIPS_REG_PC, uc.reg_read(reg.UC_MIPS_REG_RA))

    def call(self, address, *args):
        for index, value in enumerate(args):
            self.mu.reg_write(reg.UC_MIPS_REG_A0 + index, value)
        self.mu.reg_write(reg.UC_MIPS_REG_SP, SP)
        self.mu.reg_write(reg.UC_MIPS_REG_RA, STOP)
        saved_regs = [getattr(reg, "UC_MIPS_REG_S" + str(i)) for i in range(8)]
        saved_regs.append(reg.UC_MIPS_REG_FP)
        for index, r in enumerate(saved_regs):
            self.mu.reg_write(r, 1000 + index)
        self.mu.emu_start(address, STOP, count=100000)
        assert self.mu.reg_read(reg.UC_MIPS_REG_PC) == STOP
        assert self.mu.reg_read(reg.UC_MIPS_REG_SP) == SP
        assert all(self.mu.reg_read(r) == 1000 + i for i, r in enumerate(saved_regs))
        return self.mu.reg_read(reg.UC_MIPS_REG_V0)

    def reserve(self, channel, frames, mode, _):
        assert (channel, frames, mode) == (0xFFFFFFFF, FRAMES, 0)
        if self.reserve_error:
            return -1
        channel = 7 - len(self.reserves)
        self.reserves.append(channel)
        return channel

    def create(self, name, entry, priority, stack):
        assert entry == SDK_CHANNEL_THREAD and priority == 18 and stack == 65536
        if self.thread_error:
            return -1
        thread_id = 201 + len(self.creates)
        self.creates.append(thread_id)
        return thread_id

    def start(self, thread_id, size, arg, _):
        assert size == 4 and thread_id in self.creates
        self.starts.append(self.word(arg))
        return 0

    def delete(self, thread_id, *_):
        self.deletes.append(thread_id)
        return 0

    def release(self, channel, *_):
        self.releases.append(channel)
        return 0

    def output(self, channel, left, right, buffer):
        self.blocks.append((channel, left, right, bytes(self.mu.mem_read(buffer, FRAMES * 4))))
        # Deliver exactly one block from this SDK thread, then exercise its exit path.
        self.write32(TERMINATE, 1)
        return 0

    def poll(self, handle, count, *_):
        assert (handle, count) == (31, 1)
        self.waits.append(0)
        return -1 if self.lock_us or self.lock_error else 0

    def wait(self, handle, count, timeout, _):
        assert (handle, count) == (31, 1)
        assert timeout == self.mu.reg_read(reg.UC_MIPS_REG_SP) + 12
        limit = self.word(timeout)
        self.waits.append(limit)
        self.write32(timeout, max(0, limit - self.lock_us))
        return -1 if self.lock_us > limit or self.lock_error else 0

    def signal(self, handle, count, *_):
        assert (handle, count) == (31, 1)
        self.signals += 1
        return 0

    def mix(self, state, buffer, frames, _):
        assert state == STATE and frames == FRAMES
        self.mu.mem_write(buffer, MARKER)
        self.mix_count += 1
        return 0

    def clear(self, buffer, value, size, _):
        assert value == 0 and size == FRAMES * 4
        self.silence_bytes += size
        self.mu.mem_write(buffer, bytes(size))
        return buffer


class AudioPatchTest(unittest.TestCase):
    def machine(self, wait=False, channel=False):
        return Machine(self.builds[wait, channel])

    @classmethod
    def setUpClass(cls):
        cls.builds = {(wait, chan): runtime_audio.patch_audio_elf(PBP, bounded_wait=wait,
                                                                  single_channel=chan)
                      for wait in (False, True) for chan in (False, True)}

    def test_patch_scope(self):
        stock = elfpatch.verified_elf(PBP)
        self.assertEqual(self.builds[False, False], stock)
        def changed(candidate):
            return {i for i, (a, b) in enumerate(zip(stock, candidate)) if a != b}
        single = changed(self.builds[False, True])
        wait = changed(self.builds[True, False])
        self.assertEqual(len(single), 2)
        self.assertTrue(wait)
        self.assertTrue(single.isdisjoint(wait))
        self.assertEqual(single | wait, changed(self.builds[True, True]))
        with self.assertRaises(elfpatch.PatchError):
            runtime_audio.patch_audio_elf(PBP[:-1])

    def test_callback(self):
        for patched in (False, True):
            for hold in (0, 250, runtime_audio.WAIT_US, runtime_audio.WAIT_US + 1, 10000):
                with self.subTest(patched=patched, hold=hold):
                    m = self.machine(wait=patched)
                    m.lock_us = hold
                    # Fill the destination and guard both boundaries before the callback.
                    m.mu.mem_write(BUFFER - 4, b"x" * (4 * FRAMES + 8))
                    m.call(CALLBACK, BUFFER, FRAMES, STATE)
                    mixed = hold <= (runtime_audio.WAIT_US if patched else 0)
                    expected = MARKER if mixed else bytes(len(MARKER))
                    self.assertEqual(bytes(m.mu.mem_read(BUFFER - 4, len(MARKER) + 8)),
                                     b"xxxx" + expected + b"xxxx")
                    self.assertEqual(m.waits, [runtime_audio.WAIT_US if patched else 0])
                    self.assertEqual((m.mix_count, m.signals), (int(mixed), int(mixed)))
                    self.assertEqual(m.word(COUNTER), 1)

    def test_inactive_or_failed_callback(self):
        for state, enabled, error in ((0, True, False), (STATE, False, False), (STATE, True, True)):
            m = self.machine(wait=True)
            m.mu.mem_write(STATE + 0x201868, bytes([enabled]))
            m.mu.mem_write(BUFFER, MARKER)
            m.write32(COUNTER, 20)
            m.lock_error = error
            m.call(CALLBACK, BUFFER, FRAMES, state)
            self.assertEqual(bytes(m.mu.mem_read(BUFFER, len(MARKER))), bytes(len(MARKER)))
            self.assertEqual((m.mix_count, m.signals, m.word(COUNTER)), (0, 0, 20))
            self.assertEqual(len(m.waits), int(bool(state) and enabled))

    def test_sdk_channels(self):
        for patched, wait, count in ((False, False, 4), (True, False, 1), (True, True, 1)):
            m = self.machine(wait=wait, channel=patched)
            m.lock_us = 250 if wait else 0
            self.assertEqual(m.call(SDK_INIT), 0)
            self.assertEqual(m.starts, list(range(count)))
            self.assertEqual(len(m.reserves), count)
            m.call(SDK_SET_CALLBACK, 0, CALLBACK, STATE)
            for channel in m.starts:
                m.write32(TERMINATE, 0)
                m.write32(BUFFER, channel)
                m.call(SDK_CHANNEL_THREAD, 4, BUFFER)
            self.assertEqual(m.blocks[0], (7, 0x8000, 0x8000, MARKER))
            for i, block in enumerate(m.blocks[1:], 1):
                self.assertEqual(block, (7 - i, 0x8000, 0x8000, bytes(len(MARKER))))
            self.assertEqual(m.silence_bytes, 4096 * (count - 1))
            self.assertEqual((len(m.blocks), m.mix_count), (count, 1))
            m.call(SDK_END)
            self.assertEqual(m.deletes, m.creates)
            self.assertEqual(m.releases, m.reserves)

    def test_resource_failure(self):
        for fail_reserve in (True, False):
            m = self.machine(channel=True)
            m.reserve_error = fail_reserve
            m.thread_error = not fail_reserve
            self.assertEqual(m.call(SDK_INIT), 0xFFFFFFFF)
            self.assertEqual(m.starts, [])
            m.call(SDK_END)
            self.assertEqual(m.deletes, [])
            self.assertEqual(m.releases, m.reserves)

    @unittest.skipUnless("--built" in sys.argv, "no prepared EBOOT supplied")
    def test_prepared_folder_audio(self):
        m = Machine(elfpatch.split_pbp(BUILT_PBP)["elf"])
        m.lock_us = 250
        self.assertEqual(m.call(SDK_INIT), 0)
        self.assertEqual(m.starts, [0])
        self.assertEqual(len(m.reserves), 1)
        m.call(SDK_SET_CALLBACK, 0, CALLBACK, STATE)
        m.write32(BUFFER, 0)
        m.call(SDK_CHANNEL_THREAD, 4, BUFFER)
        self.assertEqual(m.waits, [runtime_audio.WAIT_US])
        self.assertEqual(m.blocks, [(7, 0x8000, 0x8000, MARKER)])
        m.call(SDK_END)
        self.assertEqual(m.releases, m.reserves)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    PBP = Path(sys.argv.pop(1)).read_bytes()
    if "--built" in sys.argv:
        index = sys.argv.index("--built")
        BUILT_PBP = Path(sys.argv[index + 1]).read_bytes()
        del sys.argv[index:index + 2]
    unittest.main(verbosity=2)
