#!/usr/bin/env python3
"""Run one C program on the board, change its settings first, read its results afterwards.

    source scripts/env.sh
    python fpga/hwrun.py sniff --set period=521 --show text:s decoded:s overflowed done
    python fpga/hwrun.py --id                        # is the chip there?
    python fpga/hwrun.py --memtest 10                # both memories, 10 random patterns

The program is a name from sw/examples or sw/tests (built if needed) or an .elf file. --set
writes 32-bit variables (name=value, name[3]=value, or name="text" for a char array). After
--wait seconds, or earlier when every thread has stopped, all threads are halted (memory can
only be read then) and the variables after --show are printed: `name` one word, `name:4` four
words, `name:4x` in hex, `name:s` a string, `name:16b` 16 bytes. --keep leaves the program running and reads
nothing, to look at it with the logic analyzer.

--rehearse runs the same thing on the instruction-set simulator instead of the board (cycle
exact, about 100,000 clocks per second), with pull-ups on uio[0..7]; --low uio1 ties a pin to 0,
--jumper uio7=uio6 connects two pins.
fpga/HARDWARE_TESTS.md lists what to run and what to expect."""
import argparse
import asyncio
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, "tools", "mtload"), os.path.join(REPO, "model")]
from metronome.elf import symbol  # noqa: E402
from mtload import Loader, STATUS_NAMES  # noqa: E402

DMEM_SPI, DMEM = 0x40_0000, 0x1000_0000


class IssBackend:
    """The SPI load/debug port (docs/info.md, "How to test") in front of the simulator."""

    def __init__(self, low=(), cycles=2_000_000, jumpers=()):
        from metronome.iss import RUNNING, Machine
        self.m, self.running, self.low, self.cycles = Machine(), RUNNING, set(low), cycles
        self.jumpers = [[7 + int(p[3:]) for p in j.split("=")] for j in jumpers]
        self.sync = [self._pins()] * 2

    def _pins(self):
        m, v = self.m, 0
        for i in range(8):                      # uio: driven level, else pulled up / tied low
            lvl = (m.pad_out_val >> (7 + i)) & 1 if (m.pad_out_oe >> i) & 1 else 1
            v |= (lvl and f"uio{i}" not in self.low) << (7 + i)
        for a, b in self.jumpers:               # joined pins: low if either is low
            if (v >> a ^ v >> b) & 1:
                v &= ~(1 << a | 1 << b)
        return v

    def run(self):
        for _ in range(self.cycles):
            self.m.gpio_in = self.sync.pop(0)
            self.m.step()
            self.sync.append(self._pins())
            if self.running not in self.m.status and not any(self.m._inflight):
                break

    def _word(self, a, v=None):
        m = self.m
        if a < DMEM_SPI or a < 0x80_0000:
            mem, i = (m.imem, a // 4) if a < DMEM_SPI else (m.dmem, (a - DMEM_SPI) // 4)
            if v is not None:
                mem[i] = v
            return mem[i] if i < len(mem) else 0
        r = a - 0x80_0000
        if v is not None:
            if r == 0:
                for h in range(4):
                    if v >> h & 1:
                        m.status[h] = self.running
                    elif m.status[h] == self.running:
                        m.status[h] = 1
            elif 0x10 <= r < 0x20:
                m.pc[(r - 0x10) // 4] = m.start_pc[(r - 0x10) // 4] = v
            return 0
        if r == 0:
            return sum((s == self.running) << h for h, s in enumerate(m.status))
        if r == 0x20:
            return sum(s << 3 * h for h, s in enumerate(m.status))
        return 0x4D54_0001 if r == 0x30 else 0

    async def transfer(self, tx):
        a, out = int.from_bytes(tx[1:4], "big"), bytearray(len(tx))
        first = 4 if tx[0] == 2 else 5
        for i in range(first, len(tx)):
            b = a + i - first
            old = self._word(b & ~3)
            if tx[0] == 3:
                out[i] = old >> 8 * (b & 3) & 255
            elif b < 0x80_0000:
                self._word(b & ~3, old & ~(255 << 8 * (b & 3)) | tx[i] << 8 * (b & 3))
            elif b & 3 == 3:
                self._word(b & ~3, int.from_bytes(tx[i - 3:i + 1], "little"))
        return bytes(out)


def build(name):
    if name.endswith(".elf"):
        return name
    subprocess.run(["make", "-s", "-C", os.path.join(REPO, "sw"), f"build/{name}.elf"], check=True)
    return os.path.join(REPO, "sw", "build", f"{name}.elf")


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("program", nargs="?")
    ap.add_argument("--set", nargs="+", default=[], metavar="NAME=VALUE")
    ap.add_argument("--show", nargs="+", default=[], metavar="NAME[:FORMAT]")
    ap.add_argument("--wait", type=float, default=2.0, help="seconds (default 2)")
    ap.add_argument("--keep", action="store_true", help="leave it running, read nothing")
    ap.add_argument("--id", action="store_true", help="only read the chip's ID and thread status")
    ap.add_argument("--memtest", type=int, metavar="N", help="write and read back all memory N times")
    ap.add_argument("--port", default="/dev/ttyUSB1")
    ap.add_argument("--rehearse", action="store_true", help="simulator instead of the board")
    ap.add_argument("--low", nargs="+", default=[], metavar="uioN", help="rehearsal: pins tied to 0")
    ap.add_argument("--jumper", nargs="+", default=[], metavar="uioA=uioB", help="rehearsal: a wire")
    ap.add_argument("--cycles", type=int, default=2_000_000, help="rehearsal: at most this many clocks")
    a = ap.parse_args()
    if not a.program and not a.id and not a.memtest:
        ap.error("give a program, --id or --memtest N")
    if a.rehearse:
        be = IssBackend(a.low, a.cycles, a.jumper)
    else:
        from mtload.backends import FpgaUartBackend
        be = FpgaUartBackend(a.port)
    ld = Loader(be)
    chip = await ld.chip_id()
    print(f"chip id 0x{chip:08X}", "OK" if chip == 0x4D54_0001 else "WRONG: expected 0x4D540001")
    if chip != 0x4D54_0001:
        return 1
    if a.id:
        print("threads:", [STATUS_NAMES[s] for s in await ld.status()])
        return 0
    if a.memtest:
        await ld.halt()
        bad = 0
        for n in range(a.memtest):
            data = {base: os.urandom(4096) for base in (0, DMEM_SPI)}
            for base, d in data.items():
                for i in range(0, 4096, 256):
                    await ld.write(base + i, d[i:i + 256])
            for base, d in data.items():
                got = b"".join([await ld.read(base + i, 256) for i in range(0, 4096, 256)])
                bad += sum(x != y for x, y in zip(got, d))
        print(f"memory test: {a.memtest} x 8 KB, {bad} wrong bytes", "OK" if not bad else "FAIL")
        return int(bad > 0)
    elf = build(a.program)

    def at(name):
        name, _, idx = name.rstrip("]").partition("[")
        return symbol(elf, name) - DMEM + DMEM_SPI + 4 * int(idx or "0", 0)
    await ld.load_elf(elf)
    for s in a.set:
        name, _, v = s.partition("=")
        try:
            await ld.write_word(at(name), int(v, 0) & 0xFFFF_FFFF)
        except ValueError:
            await ld.write(at(name), v.encode().decode("unicode_escape").encode("latin1") + b"\0")
    await ld.run(1)
    if a.keep:
        print("running; BTN0 or the next hwrun stops it")
        return 0
    if a.rehearse:
        be.run()
    else:
        end = time.monotonic() + a.wait
        while time.monotonic() < end and await ld.running():
            await asyncio.sleep(0.05)
    print("threads:", [STATUS_NAMES[s] for s in await ld.status()])
    await ld.halt()
    for s in a.show:
        name, _, f = s.partition(":")
        if f == "s":
            print(f"{name} = {(await ld.read(at(name), 128)).split(bytes(1))[0]!r}")
        elif f.endswith("b"):
            print(f"{name} = {(await ld.read(at(name), int(f[:-1]))).hex(' ')}")
        else:
            n = int(f.rstrip("x") or 1)
            w = [int.from_bytes(await ld.read(at(name) + 4 * i, 4), "little") for i in range(n)]
            t = [f"0x{x:X}" if f.endswith("x") else str(x) for x in w]
            print(f"{name} = {' '.join(t)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
