"""DMX512 receiver model (ANSI E1.11) with timing checks (cocotb).

    rx = Dmx512Receiver(pin=(dut.uo_out, 1), cycle_ns=10, f_clk=60e6).start()
    ... rx.packets, rx.errors ...

Times: the chip's clock cycles are counted from simulation time (`cycle_ns` per cycle) and
turned into real time with `f_clk` (60 MHz: one cycle = 16.67 ns), so a chip that runs its
real-time program in a simulation at another clock rate is still judged in real time.

It records every change of the line (a coroutine, no per-cycle callback) and decodes on
demand (`decode()`, also behind the `packets` / `errors` properties), applying the receiver
limits of E1.11 (table 6) plus the bit timing of a 250 kbaud UART:
- BREAK: low for >= 88 us (a shorter low that is not a valid slot is an error);
- MARK AFTER BREAK: high for >= 8 us and < 1 s;
- slot: start bit low, 8 data bits LSB first, 2 stop bits high; every edge inside a slot
  must fall on the 4 us bit grid started by the slot's falling edge (tolerance `bit_tol`,
  default 2% of a bit, the E1.11 transmitter limit 3.92..4.08 us), bits are sampled in the
  middle; a low stop bit is a framing error;
- MARK between slots: >= 0 and < 1 s; at most 512 data slots after the start code;
- BREAK to BREAK >= 1204 us. Decoding starts at the first mark (high level): before the
  chip sets its port up, the pin is low from reset.
Each decoded packet: dict(t_break, break_us, mab_us, start_code, slots (bytes), slot_times
(start-bit edge of every slot incl. the start code, in cycles), mbb_us (to the next BREAK or
None), gaps (cycles of mark between consecutive slots)).
"""
import bisect

import cocotb
from cocotb.utils import get_sim_time

from .pins import pin


class Dmx512Receiver:
    def __init__(self, line, cycle_ns=10, f_clk=60e6, bit_us=4.0, bit_tol=0.02):
        self.line = pin(line)
        self.cycle_ns, self.f_clk = cycle_ns, f_clk
        self.bit = bit_us * 1e-6 * f_clk          # cycles per bit
        self.tol = bit_tol * self.bit
        self.edges = []                           # [(cycle, level)]
        self._task = None

    def us(self, cycles):
        return cycles * 1e6 / self.f_clk

    def cycles(self, us):
        return us * 1e-6 * self.f_clk

    def now(self):
        return int(get_sim_time("ns")) // self.cycle_ns

    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None

    async def _run(self):
        last = self.line.read()
        self.edges.append((self.now(), last))
        while True:
            await self.line.change()
            v = self.line.read()
            if v != last:
                self.edges.append((self.now(), v))
                last = v

    # --------------------------------------------------------------------------- decoding
    def level_at(self, c):
        """Line level during cycle c (edges sorted)."""
        k = bisect.bisect_right(self._times, c) - 1
        return self.edges[max(k, 0)][1]

    def decode(self, end=None):
        """(packets, errors) from the edges recorded so far (or up to cycle `end`)."""
        ed = [e for e in self.edges if end is None or e[0] <= end]
        self._times = [t for t, _ in self.edges]
        end = self.now() if end is None else end
        packets, errors = [], []
        # before the transmitter is set up the pin may sit low (chip reset): start at the
        # first mark
        while ed and ed[0][1] != 1:
            ed.pop(0)
        if not ed:
            return [], [(end, "line never idles high (mark)")]
        # runs: (start, end, level)
        runs = [(ed[i][0], ed[i + 1][0] if i + 1 < len(ed) else end, ed[i][1])
                for i in range(len(ed))]
        i, pkt = 0, None
        n = len(runs)
        while i < n:
            t0, t1, lv = runs[i]
            if lv == 1:
                i += 1
                continue
            low = t1 - t0
            if low >= self.cycles(88):                       # BREAK
                if pkt is not None:
                    packets.append(pkt)
                if i + 1 >= n:
                    errors.append((t0, "BREAK at the end of the trace"))
                    break
                m0, m1, _ = runs[i + 1]
                mab = m1 - m0
                pkt = dict(t_break=t0, break_us=self.us(low), mab_us=self.us(mab),
                           start_code=None, slots=bytearray(), slot_times=[], gaps=[],
                           mbb_us=None)
                if packets and packets[-1]["mbb_us"] is None:
                    packets[-1]["mbb_us"] = self.us(t0 - packets[-1]["t_break"])
                    if t0 - packets[-1]["t_break"] < self.cycles(1204):
                        errors.append((t0, "BREAK to BREAK %.1f us < 1204 us"
                                       % self.us(t0 - packets[-1]["t_break"])))
                if mab < self.cycles(8) or mab >= self.cycles(1e6):
                    errors.append((m0, "MAB %.2f us out of [8 us, 1 s)" % self.us(mab)))
                i += 2
                continue
            # a slot starts at t0 (falling edge)
            if pkt is None:
                errors.append((t0, "slot without a BREAK"))
            v, j, err = self._slot(runs, i, t0)
            if err:
                errors.append((t0, err))
            if pkt is not None:
                if pkt["slot_times"]:
                    prev = pkt["slot_times"][-1]
                    gap = t0 - (prev + round(11 * self.bit))
                    pkt["gaps"].append(gap)
                    if gap < -self.tol or gap >= self.cycles(1e6):
                        errors.append((t0, "mark between slots %d cycles" % gap))
                pkt["slot_times"].append(t0)
                if pkt["start_code"] is None:
                    pkt["start_code"] = v
                else:
                    pkt["slots"].append(v)
                    if len(pkt["slots"]) > 512:
                        errors.append((t0, "more than 512 slots"))
            i = j
        if pkt is not None:
            packets.append(pkt)
        return packets, errors

    def _slot(self, runs, i, t0):
        """Decode the slot whose start bit begins at run i. Returns (value, next run, error)."""
        b, tol = self.bit, self.tol
        bits, err = [], None
        for k in range(11):                    # start, 8 data, 2 stop: sample mid-bit
            bits.append(self.level_at(t0 + (k + 0.5) * b))
        # every edge inside the slot lies on the bit grid
        j = i + 1
        while j < len(runs) and runs[j][0] < t0 + 11 * b - tol:
            off = (runs[j][0] - t0) / b
            if abs(off - round(off)) * b > tol:
                err = err or "edge off the 4 us grid at bit %.3f" % off
            j += 1
        if bits[0] != 0:
            err = err or "start bit not low"
        if bits[9] != 1 or bits[10] != 1:
            err = err or "framing error (stop bit low)"
        v = sum(bits[1 + k] << k for k in range(8))
        # resume at the first falling edge after the stop bits
        while j < len(runs) and runs[j][2] == 1:
            j += 1
        return v, j, err

    @property
    def packets(self):
        return self.decode()[0]

    @property
    def errors(self):
        return self.decode()[1]
