"""10BASE-T Ethernet in C on the full chip (sw/lib/eth10.c; sw/examples/eth_udp.c sends,
eth_rx.c receives), at real timing for a 60 MHz chip: 50 ns half-bits = 3 clocks.

TD+ uo_out[0], TD- uo_out[1]. Independent checks:
1. the receiver model (test/models/eth10_rx.py, written from IEEE 802.3): clock recovery from
   the edges, a mid-bit edge in every bit, TD+ / TD- complementary, preamble, SFD, length, FCS
   (zlib), end-of-frame mark, gap >= 9.6 us, link pulses 100 ns wide 8..24 ms apart, and the
   Ethernet / IPv4 / UDP headers with both checksums;
2. stricter than the standard, because the port promises exact cycles: every edge at exactly
   0 ns from its place, the gap between two prepared frames exactly 9.9 us;
3. the ISS running the same program with the same settings: every edge of both pins on the
   same cycle (relative to the first edge);
4. what the program reports (frames sent, frames damaged).
Receiver (test_eth10_rx_*): RD uio[2] gets the standard's signal from a station with its own
clock (+-200 ppm, random phase, +-5 ns jitter on every edge, edges at any picosecond between
the chip's clock edges); every byte must arrive, and the program answers over TD+ / TD-.
Run: make -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10 [COCOTB_TEST_FILTER=...]
"""
import os
import random
import sys
import zlib

import cocotb
from cocotb.triggers import ClockCycles, Timer
from cocotb.utils import get_sim_time

from system_util import HERE, setup, wait_status
from models.eth10_rx import Eth10Receiver, line_signal, parse_udp
from models.pins import Pin
from test_protocols import CLK_NS, Program

sys.path.insert(0, os.path.join(HERE, "..", "model"))
from metronome.elf import load_elf, symbol  # noqa: E402
from metronome.iss import DMEM_BASE, Machine  # noqa: E402

ST_EBREAK = 2
NS = 1000 / 60                  # one chip cycle at 60 MHz
SEED = int(os.environ.get("PROTO_SEED", "1"))
FAST = dict(frames=1, burst=1, interval=1000, settle=0, count_digits=0)


def with_fcs(b):
    b = b + bytes(max(0, 60 - len(b)))
    return b + zlib.crc32(b).to_bytes(4, "little")


def iss_edges(elf, settings, blobs):
    """The same program and settings on the ISS: [(cycle, p, n)] of the two pins."""
    m = Machine()
    im, dm, m.start_pc[0] = load_elf(elf)
    m.load_imem(im)
    mem = bytearray(b"".join(w.to_bytes(4, "little") for w in dm)).ljust(4096, b"\0")
    for a, data in ([(symbol(elf, k) - DMEM_BASE, v.to_bytes(4, "little"))
                     for k, v in settings.items()]
                    + [(symbol(elf, k) - DMEM_BASE + off, v) for k, off, v in blobs]):
        mem[a:a + len(data)] = data
    m.load_dmem([int.from_bytes(mem[i:i + 4], "little") for i in range(0, 4096, 4)])
    m.enable(1)
    out, last = [], 0
    while m.status[0] == 0:
        m.step()
        v = m.pad_val & 3
        if v != last:
            out.append((m.cycle - 1, v & 1, v >> 1))
            last = v
    return out


async def run(dut, cycles, blobs=(), link_ms=(8.0, 24.0), compare=True, **settings):
    """Load eth_udp with the settings (`blobs`: (variable, offset, bytes)), run it for `cycles`
    and return (Program, receiver Result)."""
    settings = {**FAST, **settings}
    ld = await setup(dut, div=4)
    prog = Program(ld, "eth_udp")
    await prog.load()
    for k, v in settings.items():
        await prog.set(k, v)
    for name, off, data in blobs:
        # the load port writes whole words: read back what is around the bytes
        a = prog.addr(name) + off
        lo, hi = a & ~3, (a + len(data) + 3) & ~3
        cur = bytearray(await ld.read(lo, hi - lo))
        cur[a - lo:a - lo + len(data)] = data
        await ld.write(lo, bytes(cur))
    rx = Eth10Receiver(NS, link_ms=link_ms).start((dut.uo_out, 0), (dut.uo_out, 1), CLK_NS)
    await ld.run(1)
    await ClockCycles(dut.clk, cycles)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=4000)
    assert s[0] == ST_EBREAK and await prog.get("done") == 0x600D
    # the program has ended; what follows it is not judged as "line silent"
    end = rx.edges[-1][0] / NS + 1000
    assert end <= int(get_sim_time("ns")) / CLK_NS + 1000
    r = rx.decode(end)
    if compare:                # check 3; off where the ISS would take long
        got = [(round(t / NS), p, n) for t, p, n in rx.edges]
        got = got[1:] if got[0][1:] == (0, 0) else got
        exp = iss_edges(prog.elf, settings, blobs)
        assert len(got) == len(exp) > 0
        assert [(c - got[0][0], p, n) for c, p, n in got] == \
               [(c - exp[0][0], p, n) for c, p, n in exp], "RTL and ISS differ"
    dut._log.info("%d frames, %d link pulses, %d edges, %s", len(r.frames), len(r.pulses),
                  len(rx.edges), r.errors[:3])
    return prog, r


def exact(r):
    for f in r.frames:
        assert f.max_dev_ns < 1e-3 and abs(f.bit_ns - 100) < 1e-3 and abs(f.idl_ns - 300) < 1e-3


def frame_cycles(n):
    return (max(n, 60) + 12) * 48


async def raw(dut, size):
    body = random.Random(SEED * 1000 + size).randbytes(size)
    # setup + FCS pass (16 cycles per byte) + two frames
    prog, r = await run(dut, 6000 + 16 * size + 2 * frame_cycles(size),
                        blobs=[("frame", 0, body)], raw_len=size, burst=2)
    assert r.errors == []
    assert [f.data for f in r.frames] == [with_fcs(body)] * 2
    exact(r)
    assert abs(r.frames[1].gap_ns - 9900) < 1e-3 and r.frames[1].idle_gap_ns > 9600 - 1e-3
    assert await prog.get("sent") == 2 and await prog.get("errors") == 0


@cocotb.test()
@cocotb.parametrize(size=[14, 60, 61, 64, 257])
async def test_eth10_raw(dut, size):
    """Random frames from the shortest (padded to the minimum) on, sent twice with the minimum
    gap."""
    await raw(dut, size)


@cocotb.test()
@cocotb.parametrize(size=[1513, 1514])
async def test_eth10_large_raw(dut, size):
    """The same with the largest frames."""
    await raw(dut, size)


async def udp(dut, n):
    rng = random.Random(SEED * 77 + n)
    addr, ports, pay = rng.randbytes(20), rng.randbytes(4), rng.randbytes(n)
    prog, r = await run(dut, 20000 + 2 * 40 * n + 2 * frame_cycles(n + 42),
                        blobs=[("addr", 0, addr + ports), ("frame", 42, pay)],
                        data_len=n, frames=2)
    assert r.errors == [] and len(r.frames) == 2 and await prog.get("errors") == 0
    exact(r)
    for i, f in enumerate(r.frames):
        u = parse_udp(f.data)
        assert u["dst"] + u["src"] + u["src_ip"] + u["dst_ip"] == addr
        assert (u["src_port"], u["dst_port"]) == (int.from_bytes(ports[:2], "little"),
                                                  int.from_bytes(ports[2:], "little"))
        assert u["payload"] == pay and u["udp_checksum"] and u["ident"] == i


@cocotb.test()
@cocotb.parametrize(n=[1, 18, 500])
async def test_eth10_udp(dut, n):
    """UDP packets with random addresses, ports and payload."""
    await udp(dut, n)


@cocotb.test()
async def test_eth10_large_udp(dut):
    """The largest UDP packet: 1472 bytes of payload."""
    await udp(dut, 1472)


@cocotb.test()
async def test_eth10_timing_busy(dut):
    """Thread 1 prints on a UART (port 2) and thread 2 computes: the ISS comparison inside run()
    already pins every edge; here also: the same edges as when they do not run."""
    body = random.Random(SEED * 5).randbytes(301)
    first = []
    for busy in (0, 1):
        prog, r = await run(dut, 60000 + 4 * frame_cycles(301), blobs=[("frame", 0, body)],
                            raw_len=301, burst=2, frames=2, settle=20000, link_cycles=6000,
                            link_ms=(.05, .2), busy=busy)
        assert r.errors == [] and len(r.frames) == 4 and await prog.get("errors") == 0
        exact(r)
        t0 = r.pulses[0][0]
        first.append([f.t_start - t0 for f in r.frames] + [p[0] - t0 for p in r.pulses])
        assert (await prog.get("work") > 1) == bool(busy)
    assert all(abs(a - b) < 1e-3 for a, b in zip(*first)) and len(first[0]) == len(first[1])


@cocotb.test()
async def test_eth10_timing_underrun(dut):
    """PERIOD 2 is faster than one thread can encode: the driver must report every frame."""
    prog, r = await run(dut, 40000, blobs=[("frame", 42, bytes(range(100)))], data_len=100,
                        period=2, burst=2, frames=2)
    assert r.errors
    assert await prog.get("sent") == 4 and await prog.get("errors") == 4
    assert await prog.get("result") == 0xFFFF_FFFF               # ETH10_ERR_LATE


@cocotb.test()
async def test_eth10_link_realtime(dut):
    """Real link timing: a pulse, one 16 ms later, the default message, one more 16 ms after it
    (2 million cycles = 33 ms of chip time)."""
    prog, r = await run(dut, 1_990_000, settle=1_000_000, interval=970_000, count_digits=4,
                        compare=False)
    assert r.errors == [] and len(r.frames) == 1 and len(r.pulses) == 3
    exact(r)
    assert parse_udp(r.frames[0].data)["payload"] == b"Hello from Metronome, packet 0000"
    t = [p[0] for p in r.pulses]
    assert all(abs(p[1] - 100) < 1e-3 for p in r.pulses)
    assert abs(t[1] - t[0] - 16e6) < 1e-2 and abs(t[2] - r.frames[0].t_end - 16e6) < 1e-2


# ------------------------------------------------------------------------------ receiver

RD_UIO = 2                      # uio[2]: the line receiver's output


async def station(dut, frames, rng, ppm, jitter_ns, gap_ns, first_ns):
    """Another station on the line: sends the frames with its own clock (`ppm` off), a random
    phase and jitter on every edge. Times in ns of real time; one chip cycle is CLK_NS of
    simulation time."""
    scale = CLK_NS / NS * 1000                                     # ns -> ps of simulation
    pin = Pin((dut.uio_in, RD_UIO))
    pin.write(0)
    t0, now, last = first_ns + rng.uniform(0, NS), 0, 0
    for f in frames:
        for t, p, _ in line_signal(f):
            if p == last:
                continue
            at = round((t0 + t * (1 + ppm * 1e-6) + rng.uniform(-jitter_ns, jitter_ns)) * scale)
            await Timer(at - now, "ps")
            now, last = at, p
            pin.write(p)
        t0 = now / scale + gap_ns


async def receive(dut, sizes, ppm, echo):
    """Random frames of the given sizes from a station `ppm` off; the program must return every
    byte (last frame, read back) and, with echo, send every frame back."""
    rng = random.Random(SEED * 31 + sizes[0] + ppm)
    frames = [with_fcs(rng.randbytes(n)) for n in sizes]
    ld = await setup(dut, div=4)
    prog = Program(ld, "eth_rx")
    await prog.load()
    await prog.set("want", len(frames))
    await prog.set("echo", echo)
    rx = Eth10Receiver(NS).start((dut.uo_out, 0), (dut.uo_out, 1), CLK_NS)
    gap = 100_000 + 3.0 * 1000 * max(sizes) * (1 + echo)          # time to check and answer
    await ld.run(1)
    await station(dut, frames, rng, ppm, 5.0, gap, 20_000)
    await ClockCycles(dut.clk, int(gap / NS))
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=4000)
    assert s[0] == ST_EBREAK and await prog.get("done") == 0x600D
    assert (await prog.get("good"), await prog.get("bad")) == (len(frames), 0)
    n = await prog.get("result")
    assert n == len(frames[-1]) - 4
    got = await prog.get_bytes("frame", (n + 7) & ~3)
    f = frames[-1]
    assert got[:n] == (f[6:12] + f[:6] + f[12:-4] if echo else f[:-4])
    r = rx.decode(rx.edges[-1][0] / NS + 1000)
    assert r.errors == [], r.errors[:3]
    assert [x.data for x in r.frames] == \
        [with_fcs(f[6:12] + f[:6] + f[12:-4]) for f in frames] * echo
    assert await prog.get("echo_errors") == 0
    dut._log.info("%d frames received, %d sent back", len(frames), len(r.frames))


@cocotb.test()
@cocotb.parametrize(ppm=[-200, 200])
async def test_eth10_rx_short(dut, ppm):
    """Five short frames and one of 300 bytes, each answered; clocks +-200 ppm apart (both
    stations at the standard's limit), +-5 ns jitter."""
    await receive(dut, [60, 61, 62, 63, 97, 300], ppm, 1)


@cocotb.test()
@cocotb.parametrize(ppm=[-200, 200])
async def test_eth10_rx_large(dut, ppm):
    """The largest frame."""
    await receive(dut, [1514], ppm, 0)
