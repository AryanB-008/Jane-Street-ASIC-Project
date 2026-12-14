"""NEC infrared remote models (cocotb): an IR receiver module and a remote control.

Times are in chip clock cycles, counted from simulation time (`cycle_ns` per cycle). NEC
timing is given as `unit` (cycles per 562.5 us: 33750 at 60 MHz) so a test can run the same
protocol scaled down (unit 33750/16, carrier 16x faster); real-time figures are reported by
scaling with `unit`.

IrReceiverModule(led, out, unit, cycle_ns=10, carrier=1578, hold_periods=1.5)
    Stands for a TSOP-style receiver looking at the chip's IR LED pin: `out` (active low) goes
    low at the first rising edge of a carrier burst and back high when no carrier pulse has
    started for `hold_periods` carrier periods (so bursts come out ~1 carrier period longer,
    as real modules do). It also records every LED edge; `analyze()` checks them offline:
    carrier period and on-time (every pulse), bursts (pulses closer than 2 carrier periods),
    and decodes NEC from the burst/space lengths with its own limits (+-`tol`, default 10%,
    of the nominal lengths; a burst may be shorter by up to one carrier period, since an
    encoder sends whole carrier periods). Returns (bursts, events, errors):
    bursts [(start, end, pulses)], events [(t, "frame", raw32) | (t, "repeat", None)].

NecRemote(out, unit, cycle_ns=10)
    A remote control's demodulated output (active low, what a receiver module gives the chip):
    `await send(raw32, jitter=0.0, rng=None)`, `await repeat(...)`, `await idle(units)`.
    jitter: each mark/space length is multiplied by (1 + uniform(-jitter, +jitter)).
    `await send_bits([(mark_units, space_units), ...])` sends anything (error tests).
    `log`: [(t_leader_fall, kind, raw)].
"""
import cocotb
from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

from .pins import pin


def nec_raw(addr, cmd):
    """32 bits as sent (bit 0 first): addr, ~addr, cmd, ~cmd; addr > 0xFF: 16-bit address."""
    a = addr & 0xFFFF if addr > 0xFF else (addr & 0xFF) | ((~addr & 0xFF) << 8)
    return a | (cmd & 0xFF) << 16 | ((~cmd & 0xFF) << 24)


class _Clock:
    def __init__(self, cycle_ns):
        self.cycle_ns = cycle_ns

    def now(self):
        return int(get_sim_time("ns")) // self.cycle_ns


class IrReceiverModule(_Clock):
    def __init__(self, led, out, unit, cycle_ns=10, carrier=1578, hold_periods=1.5, tol=0.10):
        super().__init__(cycle_ns)
        self.led, self.out = pin(led), pin(out) if out is not None else None
        self.unit, self.carrier, self.tol = unit, carrier, tol
        self.hold = int(hold_periods * carrier)
        self.edges = []                  # LED [(cycle, level)]
        self.out_edges = []              # demodulated output [(cycle, level)]
        self._task = None

    def start(self):
        if self.out is not None:
            self.out.write(1)
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task:
            self._task.cancel()

    def _set(self, v):
        if self.out is not None:
            self.out.write(v)
        self.out_edges.append((self.now(), v))

    async def _run(self):
        last = self.led.read()
        self.edges.append((self.now(), last))
        active = False
        deadline = 0               # cycle at which the output goes high again (if active)
        while True:
            if active:
                # The LED pin is one bit of uo_out: other bits (e.g. the SPI debug port's
                # MISO on uo_out[7]) wake this loop too, so the hold time is kept as an
                # absolute deadline, moved only by a carrier pulse (rising LED edge).
                left = deadline - self.now()
                if left <= 0:
                    active = False
                    self._set(1)
                    continue
                r = await First(self.led.change(), Timer(left * self.cycle_ns, "ns"))
                if isinstance(r, Timer):
                    continue
            else:
                await self.led.change()
            v = self.led.read()
            if v == last:
                continue
            last = v
            self.edges.append((self.now(), v))
            if v == 1:
                if not active:
                    active = True
                    self._set(0)
                deadline = self.now() + self.hold

    # ------------------------------------------------------------------ offline checks
    def analyze(self):
        errors = []
        rises = [t for t, v in self.edges[1:] if v == 1]
        falls = [t for t, v in self.edges[1:] if v == 0]
        on_times = {f - r for r, f in zip(rises, [f for f in falls if f > rises[0]])}
        bursts = []
        for i, r in enumerate(rises):
            if not bursts or r - bursts[-1][1] > 2 * self.carrier:
                bursts.append([r, r, 0, i])
            b = bursts[-1]
            b[2] += 1
            b[1] = r
        periods = set()
        for b in bursts:
            rr = rises[b[3]:b[3] + b[2]]
            periods |= {y - x for x, y in zip(rr, rr[1:])}
        # a burst ends when its last pulse ends
        out = []
        for b in bursts:
            end = min((f for f in falls if f > b[1]), default=b[1])
            out.append((b[0], end, b[2]))
        self.carrier_periods, self.on_times = periods, on_times
        return out, self.decode_bursts(out, errors), errors

    def decode_bursts(self, bursts, errors):
        u, tol, cp = self.unit, self.tol, self.carrier

        def mark_ok(d, units):
            return units * u * (1 - tol) - cp <= d <= units * u * (1 + tol)

        def space_ok(d, units):
            return units * u * (1 - tol) <= d <= units * u * (1 + tol) + cp

        events, i = [], 0
        while i < len(bursts):
            s, e, _ = bursts[i]
            if not mark_ok(e - s, 16):
                errors.append((s, "burst of %.3f U is not a leader" % ((e - s) / u)))
                i += 1
                continue
            if i + 1 >= len(bursts):
                errors.append((s, "leader at the end"))
                break
            sp = bursts[i + 1][0] - e
            if space_ok(sp, 4):                      # repeat code
                s2, e2, _ = bursts[i + 1]
                if not mark_ok(e2 - s2, 1):
                    errors.append((s2, "repeat stop burst %.3f U" % ((e2 - s2) / u)))
                events.append((s, "repeat", None))
                i += 2
                continue
            if not space_ok(sp, 8):
                errors.append((e, "leader space %.3f U" % (sp / u)))
                i += 1
                continue
            raw = 0
            for k in range(32):
                if i + 2 + k >= len(bursts):
                    errors.append((s, "frame cut off"))
                    return events
                bs, be, _ = bursts[i + 1 + k]
                if not mark_ok(be - bs, 1):
                    errors.append((bs, "bit burst %.3f U" % ((be - bs) / u)))
                gap = bursts[i + 2 + k][0] - be
                if space_ok(gap, 1):
                    pass
                elif space_ok(gap, 3):
                    raw |= 1 << k
                else:
                    errors.append((be, "bit space %.3f U" % (gap / u)))
            bs, be, _ = bursts[i + 33]
            if not mark_ok(be - bs, 1):
                errors.append((bs, "stop burst %.3f U" % ((be - bs) / u)))
            events.append((s, "frame", raw))
            i += 34
        return events


class NecRemote(_Clock):
    def __init__(self, out, unit, cycle_ns=10):
        super().__init__(cycle_ns)
        self.out, self.unit = pin(out), unit
        self.log = []

    def start(self):
        self.out.write(1)
        return self

    async def _level(self, v, units, jitter, rng):
        f = 1 + (rng.uniform(-jitter, jitter) if jitter else 0.0)
        self.out.write(v)
        await Timer(max(1, round(units * self.unit * f)) * self.cycle_ns, "ns")

    async def send_bits(self, pairs, jitter=0.0, rng=None):
        for m, s in pairs:
            await self._level(0, m, jitter, rng)
            if s:
                await self._level(1, s, jitter, rng)
        self.out.write(1)

    async def send(self, raw, jitter=0.0, rng=None):
        self.log.append((self.now(), "frame", raw))
        pairs = [(16, 8)] + [(1, 3 if (raw >> k) & 1 else 1) for k in range(32)] + [(1, 0)]
        await self.send_bits(pairs, jitter, rng)

    async def repeat(self, jitter=0.0, rng=None):
        self.log.append((self.now(), "repeat", None))
        await self.send_bits([(16, 4), (1, 0)], jitter, rng)

    async def idle(self, units):
        self.out.write(1)
        await Timer(round(units * self.unit) * self.cycle_ns, "ns")
