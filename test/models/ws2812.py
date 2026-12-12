"""WS2812 / WS2812B LED chain model: decodes the data line by pulse widths.

The core (``Ws2812Chain``) is plain Python, fed with line edges in clock cycles, so the same
model checks the RTL (``Ws2812Bench`` watches a pin in cocotb) and the ISS (call
``on_edge`` from the ISS loop).

Decoding, as an LED does it: a bit starts at a rising edge; the high time says 0 or 1; the
line low for >= ``reset_us`` latches. The first LED keeps the first 24 bits after a reset
(G, R, B, MSB first) and passes the rest on, so LED i shows bits 24*i .. 24*i+23 of the frame.

Timing checks (datasheet tolerances; every bit is checked, violations go to ``errors``):
- T0H 0.40 us +-150 ns, T1H 0.80 us +-150 ns (a high time in neither window is an error);
- bit period (rising edge to rising edge inside a frame) 1.25 us +-600 ns;
- low time T0L 0.85 us / T1L 0.45 us +-150 ns (WS2812B), unless it is the last bit;
- a low time longer than the period window but shorter than the reset time is an error
  (neither a bit nor a latch).
``latched``: list of frames; each frame is a list of (r, g, b) per LED that got 24 bits.
``bits``: per frame, every bit as (rise cycle, high cycles, period cycles or None, value).
"""


class Ws2812Chain:
    def __init__(self, n_leds, f_clk=60e6, reset_us=50.0, t0h=0.40, t1h=0.80, th_tol=0.15,
                 period=1.25, period_tol=0.60, t0l=0.85, t1l=0.45, tl_tol=0.15):
        self.n_leds, self.f = n_leds, f_clk
        self.reset_us = reset_us
        self.t0h, self.t1h, self.th_tol = t0h, t1h, th_tol
        self.period, self.period_tol = period, period_tol
        self.t0l, self.t1l, self.tl_tol = t0l, t1l, tl_tol
        self.level = 0
        self.rise = self.fall = None
        self.cur = []             # bits of the frame being received
        self.latched = []
        self.bits = []
        self.errors = []

    def us(self, cycles):
        return cycles * 1e6 / self.f

    def _bit_done(self, next_rise):
        """The bit that started at self.rise ended (next rise, or reset)."""
        h = self.fall - self.rise
        hu = self.us(h)
        if abs(hu - self.t0h) <= self.th_tol + 1e-9:
            v = 0
        elif abs(hu - self.t1h) <= self.th_tol + 1e-9:
            v = 1
        else:
            self.errors.append((self.rise, f"high time {hu:.3f} us is neither T0H nor T1H"))
            v = int(hu > (self.t0h + self.t1h) / 2)
        per = None
        if next_rise is not None:
            per = next_rise - self.rise
            if abs(self.us(per) - self.period) > self.period_tol + 1e-9:
                self.errors.append((self.rise, f"bit period {self.us(per):.3f} us"))
            lo = self.us(next_rise - self.fall)
            want = self.t1l if v else self.t0l
            if abs(lo - want) > self.tl_tol + 1e-9:
                self.errors.append((self.rise, f"low time {lo:.3f} us for a {v} bit"))
        self.cur.append((self.rise, h, per, v))

    def _latch(self):
        if not self.cur:
            return
        vals = [b[3] for b in self.cur]
        leds = []
        for i in range(min(self.n_leds, len(vals) // 24)):
            w = 0
            for b in vals[24 * i:24 * i + 24]:
                w = (w << 1) | b
            g, r, b = (w >> 16) & 0xFF, (w >> 8) & 0xFF, w & 0xFF
            leds.append((r, g, b))
        if len(vals) % 24:
            self.errors.append((self.cur[0][0], f"frame of {len(vals)} bits (not 24 per LED)"))
        self.latched.append(leds)
        self.bits.append(self.cur)
        self.cur = []

    def on_edge(self, cycle, level):
        if level == self.level:
            return
        self.level = level
        if level:                                     # rising: a new bit starts
            if self.rise is not None and self.fall is not None and self.fall > self.rise:
                gap = self.us(cycle - self.fall)
                if gap >= self.reset_us:
                    self._bit_done(None)
                    self._latch()
                else:
                    if gap > self.period + self.period_tol:
                        self.errors.append((cycle, f"low gap {gap:.3f} us inside a frame"))
                    self._bit_done(cycle)
            self.rise, self.fall = cycle, None
        else:
            self.fall = cycle

    def finish(self, cycle):
        """End of the recording at `cycle`: latch if the line has been low long enough."""
        if self.level == 0 and self.rise is not None and self.fall is not None \
                and self.fall > self.rise and self.us(cycle - self.fall) >= self.reset_us:
            self._bit_done(None)
            self._latch()
            self.rise = self.fall = None


class Ws2812Bench:
    """cocotb adapter: watches one pin (see pins.py) and feeds the chain, in clock cycles
    (sim time // clk_ns)."""

    def __init__(self, din, chain, clk_ns):
        from .pins import pin
        self.din, self.chain, self.clk_ns = pin(din), chain, clk_ns
        self.edges = []          # (cycle, level) of every change
        self._task = None

    def _cycle(self):
        from cocotb.utils import get_sim_time
        return int(get_sim_time("ns")) // self.clk_ns

    async def _run(self):
        from .pins import wait_change
        last = self.din.read()
        self.edges.append((self._cycle(), last))
        self.chain.level = last
        while True:
            await wait_change(self.din)
            v = self.din.read()
            if v != last:
                c = self._cycle()
                self.edges.append((c, v))
                self.chain.on_edge(c, v)
                last = v

    def start(self):
        import cocotb
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        self._task.cancel()
        self.chain.finish(self._cycle())
