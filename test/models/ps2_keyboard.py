"""PS/2 keyboard model (cocotb): the device side of a PS/2 port, with timing checks on the host.

    bus = I2cBus(sda=(dut.uio_in, 1), scl=(dut.uio_in, 0))     # open-drain wired-AND
    bus.add_scl(out=(dut.uio_out, 0), oe=(dut.uio_oe, 0)); bus.add_scl(drive_low=CLK_DRV)
    bus.add_sda(out=(dut.uio_out, 1), oe=(dut.uio_oe, 1)); bus.add_sda(drive_low=DATA_DRV)
    kbd = Ps2Keyboard(clk=(dut.uio_in, 0), data=(dut.uio_in, 1), clk_drive=CLK_DRV,
                      data_drive=DATA_DRV, half_us=40).start()
    kbd.send([0x1C, 0xF0, 0x1C])

(`I2cBus` from i2c_eeprom.py is a generic two-line open-drain bus: SCL = CLK, SDA = DATA.)
Times: chip cycles from simulation time (`cycle_ns`), real time via `f_clk` (60 MHz).

Device -> host (after both lines have been high for >= 50 us, CLK not held by the host):
11 bits, start 0, 8 data LSB first, odd parity, stop 1. Per bit: DATA set, half/2 later CLK
falls, CLK low for `half_us`, released for `half_us`; DATA changes half/2 after the rising
edge (so >= 5 us from either clock edge as the spec asks). If the host holds CLK low before
the 11th clock, the byte is abandoned and sent again later (logged in `inhibited`).

Host -> device: the host holds CLK low (`inhibits` logs each low time; < 100 us before a
request to send is a timing error), pulls DATA low and releases CLK = request to send. After
`rts_delay_us` the device clocks 10 bits (D0..D7, parity, stop) and reads DATA at each
rising edge, then pulls DATA low (ACK) for an 11th clock. Checks: the host changes DATA only
while CLK is low, >= `min_hold_us` after the falling edge and >= `min_setup_us` before the
rising edge; the stop bit is 1; the host never pulls CLK low while the device clocks
(`errors`). Contention (a pad driving 1) is the bus's `violations`.

Keyboard behaviour (each answer `response_us` after the command): 0xED -> 0xFA, next byte is
the LED state -> 0xFA (`leds`); 0xF2 -> 0xFA 0xAB 0x83; 0xEE -> 0xEE; 0xFF -> 0xFA, then
0xAA after `bat_us` (a real keyboard's self test takes 500..750 ms; shorter here to save
simulation time); 0xFE -> resend the last byte (ahead of anything queued); a byte with a parity error -> 0xFE; other
commands -> 0xFA. `bad_parity`: indices of bytes (count of bytes sent so far) that go out
with a wrong parity bit, once each.
Logs: `sent` [(t_first_fall, t_last_rise, byte, parity_ok)], `received` [(t_first_fall, t_end,
byte, parity_ok, t_clk_released)], `inhibits` [(t_low, cycles)], `errors`, `commands`.
"""
import cocotb
from cocotb.triggers import Event, First, Timer
from cocotb.utils import get_sim_time

from .pins import pin


def odd_parity(b):
    return 1 ^ (bin(b & 0xFF).count("1") & 1)


class Ps2Keyboard:
    def __init__(self, clk, data, clk_drive, data_drive, cycle_ns=10, f_clk=60e6, half_us=40,
                 rts_delay_us=150, response_us=500, bat_us=2000, bad_parity=(),
                 min_hold_us=1, min_setup_us=5):
        self.clk, self.data = pin(clk), pin(data)
        self.clk_drv, self.data_drv = pin(clk_drive), pin(data_drive)
        self.cycle_ns, self.f_clk = cycle_ns, f_clk
        self.half = self.cyc(half_us)
        self.rts_delay, self.response = self.cyc(rts_delay_us), self.cyc(response_us)
        self.bat = self.cyc(bat_us)
        self.bad_parity = set(bad_parity)
        self.min_hold, self.min_setup = self.cyc(min_hold_us), self.cyc(min_setup_us)
        self.queue = []                    # [(byte, not_before_cycle)]
        self.sent, self.received, self.inhibits, self.errors, self.commands = [], [], [], [], []
        self.leds = None
        self.inhibited = []                # [(cycle, byte, bit)] sends abandoned
        self.n_sent = 0
        self.last = None
        self.clocking = False              # the device drives CLK now
        self.rts = None                    # pending request to send: cycle CLK was released
        self.data_edges = []               # [(cycle, level)] of the DATA line
        self.host_delays = []              # cycles from a falling edge to the host's DATA change
        self.clk_edges = []
        self._low_since = None
        self._expect_leds = False
        self._kick = Event()
        self._tasks = []

    # ------------------------------------------------------------------ time
    def cyc(self, us):
        return int(round(us * 1e-6 * self.f_clk))

    def us(self, cycles):
        return cycles * 1e6 / self.f_clk

    def now(self):
        return int(get_sim_time("ns")) // self.cycle_ns

    async def wait(self, cycles):
        await Timer(max(1, int(cycles)) * self.cycle_ns, "ns")

    # ------------------------------------------------------------------ control
    def start(self):
        self.clk_drv.write(0)
        self.data_drv.write(0)
        self._tasks = [cocotb.start_soon(self._watch()), cocotb.start_soon(self._main())]
        return self

    def stop(self):
        for t in self._tasks:
            t.cancel()

    def send(self, data, delay_us=0):
        t = self.now() + self.cyc(delay_us)
        for b in data:
            self.queue.append((b, t))
        self._kick.set()

    def _answer(self, data, delay=None, front=False):
        t = self.now() + (self.response if delay is None else delay)
        if front:
            self.queue[:0] = [(b, t) for b in data]
        else:
            self.queue += [(b, t) for b in data]
        self._kick.set()

    # ------------------------------------------------------------------ line watcher
    async def _watch(self):
        c, d = self.clk.read(), self.data.read()
        self.clk_edges.append((self.now(), c))
        self.data_edges.append((self.now(), d))
        while True:
            await First(self.clk.change(), self.data.change())
            nc, nd = self.clk.read(), self.data.read()
            t = self.now()
            if nd != d:
                self.data_edges.append((t, nd))
                d = nd
            if nc != c:
                self.clk_edges.append((t, nc))
                c = nc
                if not self.clocking:
                    if nc == 0:
                        self._low_since = t
                    elif self._low_since is not None:
                        dur = t - self._low_since
                        self.inhibits.append((self._low_since, dur))
                        self._low_since = None
                        if d == 0:                       # DATA low: request to send
                            if dur < self.cyc(100):
                                self.errors.append((t, "RTS after CLK low %.1f us < 100 us"
                                                    % self.us(dur)))
                            self.rts = t
                            self._kick.set()
                elif nc == 0 and self.clk_drv.read() == 0:
                    self.errors.append((t, "host pulled CLK low while the device clocks"))

    def _idle_since(self):
        """Cycle since which CLK and DATA have both been high (None if not idle)."""
        if self.clk.read() != 1 or self.data.read() != 1:
            return None
        return max(self.clk_edges[-1][0], self.data_edges[-1][0])

    # ------------------------------------------------------------------ main loop
    async def _main(self):
        while True:
            if self.rts is not None:
                await self._receive()
                continue
            if self.queue:
                b, nb = self.queue[0]
                idle = self._idle_since()
                now = self.now()
                if idle is not None and now >= nb and now - idle >= self.cyc(50):
                    self.queue.pop(0)
                    await self._send(b)
                    continue
                wait = max(nb - now, (idle + self.cyc(50) - now) if idle is not None else 0, 1)
                self._kick.clear()
                await First(Timer(wait * self.cycle_ns, "ns"), self._kick.wait(),
                            self.clk.change(), self.data.change())
                continue
            self._kick.clear()
            await First(self._kick.wait(), self.clk.change())

    async def _clock_low(self):
        self.clocking = True
        self.clk_drv.write(1)
        await self.wait(self.half)
        self.clk_drv.write(0)

    async def _send(self, b):
        idx = self.n_sent
        self.n_sent += 1
        par = odd_parity(b)
        if idx in self.bad_parity:
            par ^= 1
            self.bad_parity.discard(idx)
        bits = [0] + [(b >> i) & 1 for i in range(8)] + [par, 1]
        t_first = None
        h2 = self.half // 2
        for i, v in enumerate(bits):
            self.data_drv.write(1 - v)
            await self.wait(h2)
            if self.clk.read() != 1:            # host inhibits: abandon, send again later
                self.data_drv.write(0)
                self.clocking = False
                self.inhibited.append((self.now(), b, i))
                self.queue.insert(0, (b, self.now()))
                return
            if t_first is None:
                t_first = self.now()
            await self._clock_low()
            t_rise = self.now()
            await self.wait(1)
            self.clocking = i < 10
            if i < 10 and self.clk.read() != 1:
                self.errors.append((self.now(), "CLK held low after device clock %d" % i))
            await self.wait(h2 - 1)
        self.data_drv.write(0)
        self.clocking = False
        self.last = b
        self.sent.append((t_first, t_rise, b, par == odd_parity(b)))

    async def _receive(self):
        t_rel = self.rts
        await self.wait(self.rts_delay)
        self.clocking = True
        bits, falls, rises = [], [], []
        for i in range(10):
            falls.append(self.now())
            await self._clock_low()
            rises.append(self.now())
            bits.append(self.data.read())
            if i < 9:
                await self.wait(self.half)
        # ACK: DATA low in the middle of the high phase, then the 11th clock, then release
        await self.wait(self.half // 2)
        self.data_drv.write(1)
        await self.wait(self.half - self.half // 2)
        falls.append(self.now())
        await self._clock_low()
        await self.wait(self.cyc(5))
        self.data_drv.write(0)
        self.clocking = False
        t_end = self.now()
        self.rts = None
        b = sum(bits[i] << i for i in range(8))
        ok = bits[8] == odd_parity(b)
        if bits[9] != 1:
            self.errors.append((t_end, "host stop bit 0"))
        # host DATA changes: only while CLK is low, hold/setup kept
        for t, v in self.data_edges:
            if not falls[0] <= t <= rises[9]:
                continue
            k = max(j for j in range(10) if falls[j] <= t)
            self.host_delays.append(t - falls[k])
            if not (falls[k] + self.min_hold <= t <= rises[k] - self.min_setup):
                self.errors.append((t, "host DATA change at %.2f us after falling edge %d"
                                    % (self.us(t - falls[k]), k)))
        self.received.append((falls[0], t_end, b, ok, t_rel))
        if not ok:
            self._answer([0xFE])
            return
        self._command(b)

    def _command(self, b):
        self.commands.append(b)
        if self._expect_leds:
            self._expect_leds = False
            self.leds = b
            self._answer([0xFA])
        elif b == 0xED:
            self._expect_leds = True
            self._answer([0xFA])
        elif b == 0xF2:
            self._answer([0xFA, 0xAB, 0x83])
        elif b == 0xEE:
            self._answer([0xEE])
        elif b == 0xFF:
            self._answer([0xFA])
            self._answer([0xAA], delay=self.response + self.bat)
        elif b == 0xFE:
            if self.last is not None:
                self._answer([self.last], front=True)      # before anything else queued
        else:
            self._answer([0xFA])
