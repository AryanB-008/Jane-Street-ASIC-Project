"""SPI controller (far end of the chip's SPI target, Plan 3 Task 3), as a plain-Python plan in
core clock cycles shared by the ISS tests (model/tests/test_targets_iss.py) and cocotb
(test/test_targets.py).

plan(frames, mode, half, t0, gap) -> (events, samples)
  events:  [(cycle, "sck" | "mosi" | "cs", level)], the controller's pad levels;
  samples: [(cycle, frame, byte, bit)], the cycles at which the controller reads MISO (its
           sample edges, at the pads).
Each frame: CS# falls, `half` cycles later the first clock phase starts; 8-bit words MSB first
back to back; CS# rises `half` cycles after the last edge; the next frame starts `gap` cycles
later. CPHA = 0: MOSI is set half a period before the leading (sample) edge; CPHA = 1: MOSI
changes on the leading (drive) edge and is sampled on the trailing edge.

Also the register-file device protocol of sw/examples/spi_target.c:
  write [addr] [data]; read [0x80 | addr] [dummy] [reply].
"""


def plan(frames, mode, half, t0, gap):
    cpol, cpha = (mode >> 1) & 1, mode & 1
    ev = [(0, "sck", cpol), (0, "cs", 1), (0, "mosi", 0)]
    samples = []
    t = t0
    for fi, frame in enumerate(frames):
        ev.append((t, "cs", 0))
        t += half
        for bi, byte in enumerate(frame):
            for i in range(8):
                b = (byte >> (7 - i)) & 1
                if cpha == 0:
                    ev.append((t, "mosi", b))
                    ev.append((t + half, "sck", 1 - cpol))
                    samples.append((t + half, fi, bi, i))
                    ev.append((t + 2 * half, "sck", cpol))
                else:
                    ev.append((t, "sck", 1 - cpol))
                    ev.append((t, "mosi", b))
                    ev.append((t + half, "sck", cpol))
                    samples.append((t + half, fi, bi, i))
                t += 2 * half
        t += half
        ev.append((t, "cs", 1))
        t += gap
    return sorted(ev, key=lambda e: e[0]), samples


def miso_bytes(frames, samples, bits):
    """bits[k] = MISO level read at samples[k] -> per frame, the list of received bytes."""
    out = [[0] * len(f) for f in frames]
    for (c, fi, bi, i), b in zip(samples, bits):
        out[fi][bi] |= b << (7 - i)
    return out


def regfile_ops(rng, n, nregs=16):
    """Random register-file operations: ("w", addr, data) or ("r", addr)."""
    ops = []
    for _ in range(n):
        a = rng.randrange(nregs)
        ops.append(("w", a, rng.randrange(256)) if rng.random() < 0.5 else ("r", a))
    return ops


def regfile_frames(ops):
    return [[a, d] if op == "w" else [0x80 | a, 0x00, 0x00]
            for op, a, *rest in ops for d in (rest[0] if rest else 0,)]


def regfile_expect(ops, init):
    """Expected replies (read ops, in order) and final registers."""
    regs = list(init)
    replies = []
    for op, a, *rest in ops:
        if op == "w":
            regs[a] = rest[0]
        else:
            replies.append(regs[a])
    return replies, regs
