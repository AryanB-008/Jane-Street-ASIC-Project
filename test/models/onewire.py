"""DS18B20-style 1-Wire device model (standard speed) and an open-drain bus for it.

The device core (``Ds18b20``) is plain Python and event driven, in clock cycles: it is told
when the (resolved) line changes (``on_edge``) and runs its own timed actions when their
cycle comes (``next_deadline`` / ``advance``). ``pull`` says whether it pulls the line low.
The same core runs on the RTL (``OneWireBench``, cocotb) and on the ISS (step it per cycle).

Behaviour (Maxim DS18B20 datasheet, standard speed):
- Reset: the line low for >= 480 us. tPDHIGH (``pdh_us``, 15..60) after the line rises, the
  device pulls low for tPDLOW (``pdl_us``, 60..240): the presence pulse.
- Write slots: the device samples the line ``sample_us`` after the falling edge. By default
  it samples twice, at 15 us and at 60 us (both ends of the datasheet's sampling window), and
  records an error if they differ: the master must hold a write-0 low and a write-1 high over
  the whole window.
- Read slots: to send a 0, the device pulls low from the falling edge for ``rdv_us``
  (default 15 us = tRDV, the shortest time the data is guaranteed valid: the master must
  sample before that); a 1 leaves the line alone.
- Master pulses are checked against the datasheet: slot >= 60 us (fall to fall, and < 120 us
  low), recovery >= 1 us, reset low >= 480 us, first slot >= 480 us after the reset release
  (tRSTH). Violations go to ``errors``.
- ROM commands: 0x33 READ ROM, 0xCC SKIP ROM, 0x55 MATCH ROM (a mismatch deselects the device
  until the next reset). Functions: 0x44 CONVERT T (read slots answer 0 while converting,
  ``conv_us``, then 1), 0xBE READ SCRATCHPAD (9 bytes, byte 8 = CRC8), 0x4E WRITE SCRATCHPAD
  (TH, TL, config). Anything else deselects until reset.
- ``log``: list of what happened: ("reset", presence), ("rom", cmd), ("match", ok),
  ("func", cmd), ("write_sp", (th, tl, cfg)), ("convert_done", cycle).
"""


def crc8(data):
    """Dallas/Maxim CRC8 (x^8 + x^5 + x^4 + 1, LSB first, init 0)."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


def make_rom(family=0x28, serial=0x0000_1A2B_3C4D):
    body = [family] + [(serial >> (8 * i)) & 0xFF for i in range(6)]
    return bytes(body + [crc8(body)])


class Ds18b20:
    def __init__(self, rom=None, f_clk=60e6, temp_c16=0x0191, pdh_us=30.0, pdl_us=120.0,
                 rdv_us=15.0, sample_us=(15.0, 60.0), conv_us=2000.0, present=True):
        self.f = f_clk
        self.rom = bytes(rom) if rom is not None else make_rom()
        self.temp_after = temp_c16 & 0xFFFF     # temperature after a conversion (1/16 C)
        self.sp = bytearray([0x50, 0x05, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10])  # 85 C at power-up
        self.pdh, self.pdl, self.rdv = self.cyc(pdh_us), self.cyc(pdl_us), self.cyc(rdv_us)
        self.samples = [self.cyc(s) for s in sample_us]
        self.conv = self.cyc(conv_us)
        self.present = present
        self.pull = False
        self.line = 1
        self.t_fall = None        # last falling edge (master or device-start slot)
        self.t_rise = None
        self.t_release = None     # end of the last reset pulse
        self.slot_start = None    # falling edge of the slot in progress
        self.prev_slot = None
        self.ignore_fall = self.ignore_rise = False
        self.actions = []         # (cycle, fn)
        self.state = "idle"       # idle, rom, match, send, func, write_sp, convert
        self.rx_bits, self.rx_need, self.rx_done = [], 0, None
        self.tx_bits = []
        self.conv_end = None
        self.log, self.errors = [], []
        self.slot_samples = []    # (fall cycle, values sampled) for write slots

    def cyc(self, us):
        return int(round(us * self.f / 1e6))

    def us(self, cycles):
        return cycles * 1e6 / self.f

    # ---------------------------------------------------------------- protocol layer
    def _recv(self, nbits, done):
        self.rx_bits, self.rx_need, self.rx_done = [], nbits, done

    def _send(self, data, then="idle"):
        self.tx_bits = [(b >> i) & 1 for b in data for i in range(8)]
        self.state, self.after_send = "send", then

    @staticmethod
    def _bytes(bits):
        return bytes(sum(bits[8 * i + j] << j for j in range(8)) for i in range(len(bits) // 8))

    def _rom_cmd(self, bits):
        cmd = self._bytes(bits)[0]
        self.log.append(("rom", cmd))
        if cmd == 0x33:
            self._send(self.rom, then="func")
            self._recv(0, None)
        elif cmd == 0xCC:
            self._func()
        elif cmd == 0x55:
            self.state = "match"
            self._recv(64, self._match)
        else:
            self.state = "idle"

    def _match(self, bits):
        ok = self._bytes(bits) == self.rom
        self.log.append(("match", ok))
        if ok:
            self._func()
        else:
            self.state = "idle"

    def _func(self):
        self.state = "func"
        self._recv(8, self._func_cmd)

    def _scratchpad(self):
        return bytes(self.sp) + bytes([crc8(self.sp)])

    def _func_cmd(self, bits):
        cmd = self._bytes(bits)[0]
        self.log.append(("func", cmd))
        if cmd == 0xBE:
            self._send(self._scratchpad())
        elif cmd == 0x4E:
            self.state = "write_sp"
            self._recv(24, self._write_sp)
        elif cmd == 0x44:
            self.state = "convert"
            self.conv_end = self.now + self.conv
            self.at(self.conv_end, self._conv_done)
        else:
            self.state = "idle"

    def _conv_done(self):
        self.sp[0], self.sp[1] = self.temp_after & 0xFF, self.temp_after >> 8
        self.log.append(("convert_done", self.now))

    def _write_sp(self, bits):
        th, tl, cfg = self._bytes(bits)
        self.sp[2], self.sp[3], self.sp[4] = th, tl, (cfg & 0x60) | 0x1F
        self.log.append(("write_sp", (th, tl, cfg)))
        self.state = "idle"

    # ---------------------------------------------------------------- link layer
    def at(self, cycle, fn):
        self.actions.append((cycle, fn))
        self.actions.sort(key=lambda a: a[0])

    def next_deadline(self):
        return self.actions[0][0] if self.actions else None

    def advance(self, now):
        self.now = now
        while self.actions and self.actions[0][0] <= now:
            _, fn = self.actions.pop(0)
            fn()

    def _set_pull(self, v):
        self.pull = v

    def on_edge(self, now, level):
        """The resolved line changed to `level` at cycle `now`."""
        self.now = now
        if level == self.line:
            return
        self.line = level
        if not level:
            if self.ignore_fall:            # our own presence pulse
                self.ignore_fall = False
                return
            self._fall(now)
        else:
            if self.ignore_rise:
                self.ignore_rise = False
                return
            self._rise(now)

    def _fall(self, now):
        if self.t_rise is not None and now - self.t_rise < self.cyc(1.0):
            self.errors.append((now, f"recovery {self.us(now - self.t_rise):.3f} us < 1 us"))
        if self.prev_slot is not None and now - self.prev_slot < self.cyc(60.0):
            self.errors.append((now, f"slot {self.us(now - self.prev_slot):.3f} us < 60 us"))
        if self.t_release is not None:
            if now - self.t_release < self.cyc(480.0):
                self.errors.append((now, f"tRSTH {self.us(now - self.t_release):.3f} us "
                                         "< 480 us"))
            self.t_release = None
        self.t_fall = self.prev_slot = now
        if not self.present:
            return
        st = self.state
        if st == "send":
            b = self.tx_bits.pop(0)
            if b == 0:
                self.pull = True
                self.at(now + self.rdv, lambda: self._set_pull(False))
            if not self.tx_bits:
                if self.after_send == "func":
                    self._func()
                else:
                    self.state = "idle"
        elif st == "convert":
            if now < self.conv_end:
                self.pull = True
                self.at(now + self.rdv, lambda: self._set_pull(False))
        elif self.rx_need:
            vals = []
            for s in self.samples:
                self.at(now + s, lambda v=vals: v.append(self.line))
            self.at(now + max(self.samples), lambda v=vals, t=now: self._sampled(t, v))

    def _sampled(self, t, vals):
        self.slot_samples.append((t, list(vals)))
        if len(set(vals)) != 1:
            self.errors.append((t, f"write slot not stable over the sampling window: {vals}"))
        if not self.rx_need:
            return
        self.rx_bits.append(vals[0])
        if len(self.rx_bits) == self.rx_need:
            done, bits = self.rx_done, self.rx_bits
            self._recv(0, None)
            done(bits)

    def _rise(self, now):
        low = now - self.t_fall
        self.t_rise = now
        if low >= self.cyc(480.0):
            # reset: everything in progress is dropped
            self.actions = [a for a in self.actions if a[1].__name__ == "_conv_done"]
            self.pull = False
            self._recv(0, None)
            self.prev_slot = None
            self.t_release = now
            if low > self.cyc(960.0):
                self.errors.append((now, f"reset low {self.us(low):.1f} us > 960 us"))
            self.log.append(("reset", self.present))
            if self.present:
                self.state = "rom"
                self._recv(8, self._rom_cmd)

                def pd_start():
                    self.pull, self.ignore_fall = True, self.line == 1

                def pd_end():
                    self.pull, self.ignore_rise = False, True
                self.at(now + self.pdh, pd_start)
                self.at(now + self.pdh + self.pdl, pd_end)
        elif low >= self.cyc(120.0):
            self.errors.append((now, f"low {self.us(low):.1f} us: neither slot nor reset"))


class OneWireBench:
    """cocotb: wires a Ds18b20 to the chip's open-drain pad (uio_out/uio_oe bit `bit`) and
    writes the resolved line (pull-up: high unless someone pulls) to uio_in[bit].
    ``edges``: (cycle, line, chip_pulls, device_pulls) at every change; ``hard_ones``: cycles
    where the pad drove a 1 (not open-drain)."""

    def __init__(self, dut, bit, dev, clk_ns):
        from .pins import Pin
        self.dut, self.dev, self.clk_ns = dut, dev, clk_ns
        self.out, self.oe, self.inp = (Pin((dut.uio_out, bit)), Pin((dut.uio_oe, bit)),
                                       Pin((dut.uio_in, bit)))
        self.edges, self.hard_ones = [], []
        self._task = None

    def _cycle(self):
        from cocotb.utils import get_sim_time
        return int(get_sim_time("ns")) // self.clk_ns

    def _chip_pulls(self, c):
        oe, out = self.oe.read(), self.out.read()
        if oe == 1 and out != 0:
            self.hard_ones.append(c)
        return oe == 1 and out == 0

    def _update(self):
        c = self._cycle()
        chip = self._chip_pulls(c)
        line = 0 if (chip or self.dev.pull) else 1
        if line != self.dev.line:
            self.dev.on_edge(c, line)
            line = 0 if (chip or self.dev.pull) else 1      # device answers at once
        self.inp.write(line)
        row = (c, line, int(chip), int(self.dev.pull))
        if not self.edges or self.edges[-1][1:] != row[1:]:
            if self.edges and self.edges[-1][0] == c:
                self.edges[-1] = row
            else:
                self.edges.append(row)

    async def _run(self):
        from cocotb.triggers import First, Timer
        self.dev.now = self._cycle()
        self._update()
        while True:
            dl = self.dev.next_deadline()
            trig = [self.oe.change(), self.out.change()]
            if dl is not None:
                trig.append(Timer(max(1, dl - self._cycle()) * self.clk_ns, unit="ns"))
            await First(*trig)
            self.dev.advance(self._cycle())
            self._update()

    def start(self):
        import cocotb
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        self._task.cancel()
