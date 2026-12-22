"""A low-speed USB host (PC side), written from the USB 2.0 specification, not from the driver.

Works on line levels, one call per clock of the device's 60 MHz clock:
    host.tick(dp_dev, dm_dev, oe) -> (dp, dm)       levels the device's pins see this cycle
oe: bit 0 = the device drives D+, bit 1 = D-. An undriven bus is J (D- pulled up by the device's
resistor, D+ pulled down by the host); a device may take the two lines over a few clocks apart
only while it drives exactly that level. Protocol code is a generator that yields what to do:
    ("tx", bytes)   send sync + bytes + end of packet          ("idle", bits)
    ("rx", bits)    wait up to `bits` for a packet, gives bytes, or None on timeout
    ("reset", us)   both lines low (a real reset lasts 10 ms or more; the device may be busy
                    preparing a packet for 0.2 ms, so a much shorter one can go unnoticed)
`frame`: a keep-alive (both lines low for two bits, what a low-speed port gets instead of a
start-of-frame packet) at the first idle moment after every `frame` clocks; 60000 = 1 ms.
`clock` scales the host's bit time (1.0005 = 0.05% slow). `gap` is the idle time between two of
the host's packets, in bits, from the end of the previous packet's end-of-packet.
errors collects every rule the device broke. replies: turnaround in bits (end of the host's SE0
to the first K of the device) of every answer.
"""
SOF_BITS = 40.0                 # device clocks per bit at 60 MHz

OUT, IN, SETUP, DATA0, DATA1, ACK, NAK, STALL = 0xE1, 0x69, 0x2D, 0xC3, 0x4B, 0xD2, 0x5A, 0x1E


def crc5(v):
    c = 0x1F
    for i in range(11):
        c = (c >> 1) ^ (0x14 if (c ^ (v >> i)) & 1 else 0)
    return ~c & 0x1F


def crc16(data):
    c = 0xFFFF
    for b in data:
        for i in range(8):
            c = (c >> 1) ^ (0xA001 if (c ^ (b >> i)) & 1 else 0)
    return ~c & 0xFFFF


def token(pid, addr, ep):
    v = addr | ep << 7
    v |= crc5(v) << 11
    return bytes([pid, v & 255, v >> 8])


def data_packet(pid, data):
    return bytes([pid]) + bytes(data) + crc16(data).to_bytes(2, "little")


def levels(packet, stuff=True):
    """Bit-by-bit (dp, dm) of a packet: sync, bytes, end of packet (SE0 SE0 J)."""
    out, lvl, ones = [], 0, 0
    for b in bytes([0x80]) + packet:
        for i in range(8):
            bit = (b >> i) & 1
            lvl ^= 1 - bit
            ones = ones + 1 if bit else 0
            out.append((lvl, 1 - lvl))
            if ones == 6 and stuff:
                lvl ^= 1
                ones = 0
                out.append((lvl, 1 - lvl))
    return out + [(0, 0), (0, 0), (0, 1)]


class UsbHost:
    def __init__(self, script=None, clock=1.0, gap=3.0, phase=0.0, jitter=None, frame=0):
        self.bit = SOF_BITS * clock
        self.gap, self.phase, self.jitter = gap, phase, jitter
        self.frame, self.next_frame = frame, frame      # clocks between keep-alives (0 = none)
        self.keepalives = 0
        self.t = 0
        self.errors, self.replies, self.log = [], [], []
        self.gen = self.act = None
        self.done = False
        self.result = None
        self.wave = None                # host drives: list of (end time, dp, dm)
        self.free_at = 0.0              # when the bus last became idle (end of an SE0)
        self.prev = (0, 1)
        self.last_edge = 0
        if script:
            self.start(script)

    def start(self, script):
        self.gen, self.done = script, False
        self._next(None)

    def _next(self, value):
        try:
            self.act = self.gen.send(value)
        except StopIteration as e:
            self.act, self.done, self.result = None, True, e.value
            return
        kind, arg = self.act
        if kind == "tx":
            t = max(self.t + self.phase, self.free_at + self.gap * self.bit)
            self.wave = [(t, None, None)]
            # a frame starts between transactions: only before a token
            if self.frame and self.t >= self.next_frame and isinstance(arg, (bytes, bytearray)) \
                    and arg[0] in (OUT, IN, SETUP):
                self.next_frame = self.t + self.frame
                self.keepalives += 1
                self.wave += [(t + 2 * self.bit, 0, 0), (t + 3 * self.bit, 0, 1)]
                t += (3 + self.gap) * self.bit
                self.wave.append((t, None, None))
            lv = levels(arg) if isinstance(arg, (bytes, bytearray)) else arg
            for i, (p, m) in enumerate(lv):
                j = self.jitter() if self.jitter else 0.0
                self.wave.append((t + (i + 1) * self.bit + j, p, m))
            self.tx_free = t + (len(lv) - 1) * self.bit
            self.log.append((t, "host", bytes(arg) if isinstance(arg, (bytes, bytearray)) else None))
        elif kind == "idle":
            self.until = self.t + arg * self.bit
        elif kind == "reset":
            self.wave = [(self.t + arg * 60.0, 0, 0)]
            self.tx_free = self.wave[0][0]
        elif kind == "rx":
            self.until = self.free_at + arg * self.bit
            self.rx = None

    def tick(self, dp, dm, oe):
        """Device pad levels in this cycle -> bus levels in this cycle."""
        t, drive = self.t, None
        if oe in (1, 2):
            if (dp, dm)[oe - 1] != (0, 1)[oe - 1]:
                self.errors.append((t, "only one line driven, and not at its idle level"))
            oe = 0
        if self.wave:
            while self.wave and t >= self.wave[0][0]:
                self.wave.pop(0)
            if self.wave and self.wave[0][1] is not None:
                drive = self.wave[0][1:]
        if drive and oe:
            self.errors.append((t, "both ends drive the bus"))
        bus = drive or ((dp, dm) if oe else (0, 1))
        if self.act and self.act[0] == "rx":
            self._receive(bus, oe)
        elif oe and not drive:
            self.errors.append((t, "device drives the bus unasked"))
        self.prev = bus
        self.t += 1
        if self.act:
            k = self.act[0]
            if k in ("tx", "reset") and not self.wave:
                self.free_at = self.tx_free
                self._next(None)
            elif k == "idle" and self.t >= self.until:
                self._next(None)
        return bus

    # ---- receive: segments of constant level, measured in bits of 40 clocks ----------------
    def _receive(self, bus, oe):
        r = self.rx
        if r is None:
            if bus == (1, 0):
                self.replies.append((self.t - self.free_at) / SOF_BITS)
                self.rx = {"segs": [], "start": self.t, "lvl": bus, "t0": self.t}
            elif self.t > self.until:
                self._next(None)
            return
        if bus != r["lvl"]:
            r["segs"].append((r["lvl"], self.t - r["start"]))
            r["lvl"], r["start"] = bus, self.t
        if len(r["segs"]) and r["segs"][-1][0] == (0, 0) and bus == (0, 1):
            if oe:
                return
            idle = self.t - r["start"]          # J driven after SE0, then released
            if not 20 <= idle <= 60:
                self.errors.append((self.t, f"idle level driven for {idle} clocks"))
            self.free_at = float(r["start"])
            pkt = self._decode(r["segs"])
            self.log.append((r["t0"], "device", pkt))
            if not pkt:
                raise Failed(f"unreadable answer: {self.errors[-4:]}")
            self._next(pkt)
        elif not oe:
            self.errors.append((self.t, "device let go inside a packet"))
            self._next(None)

    def _decode(self, segs):
        """Checks every edge, then NRZI and stuffing -> bytes after the sync pattern."""
        t = 0
        bits = []
        for i, (lvl, n) in enumerate(segs):
            t += n
            if abs(n - round(n / SOF_BITS) * SOF_BITS) > 1.5 or n < 38:     # 25 ns
                self.errors.append((self.t, f"edge off the bit grid: {n} clocks at {lvl}"))
            k = max(1, round(n / SOF_BITS))
            if lvl == (0, 0):
                if k != 2 or i != len(segs) - 1:
                    self.errors.append((self.t, f"end of packet is {n} clocks"))
                break
            if lvl == (1, 1):
                self.errors.append((self.t, "both lines high"))
            bits += [0] + [1] * (k - 1)
        out, ones = [], 0
        for b in bits:
            if ones == 6:
                if b:
                    self.errors.append((self.t, "seven 1s in a row"))
                ones = 0
                continue
            out.append(b)
            ones = ones + 1 if b else 0
        if out[:8] != [0, 0, 0, 0, 0, 0, 0, 1] or len(out) % 8:
            self.errors.append((self.t, f"bad sync or length: {len(out)} bits"))
            return b""
        by = bytes(sum(out[i + k] << k for k in range(8)) for i in range(8, len(out), 8))
        if (by[0] ^ by[0] >> 4) & 15 != 15:
            self.errors.append((self.t, f"bad PID {by[0]:02x}"))
        if by[0] in (DATA0, DATA1) and crc16(by[1:-2]) != int.from_bytes(by[-2:], "little"):
            self.errors.append((self.t, "bad CRC16 from the device"))
        return by


# ---- transactions (USB 2.0 chapter 8). Timeout 18 bits, as a host does ---------------------
class Failed(Exception):
    pass


def tx_in(addr, ep, pid, tries=2000, ack=True):
    """IN transaction: retries on NAK, returns the data or "stall"."""
    for _ in range(tries):
        yield ("tx", token(IN, addr, ep))
        r = yield ("rx", 18)
        if r is None:
            raise Failed(f"no answer to IN {addr}.{ep}")
        if r[0] == NAK:
            yield ("idle", 30)
            continue
        if r[0] == STALL:
            return "stall"
        if r[0] != pid:
            raise Failed(f"wrong data toggle: {r.hex()}")
        if ack:
            yield ("tx", bytes([ACK]))
        return r[1:-2]
    raise Failed(f"only NAKs from {addr}.{ep}")


def tx_out(addr, ep, pid, data, tok=OUT, tries=200):
    for _ in range(tries):
        yield ("tx", token(tok, addr, ep))
        yield ("tx", data_packet(pid, data))
        r = yield ("rx", 18)
        if r is None:
            raise Failed(f"no answer to OUT/SETUP {addr}.{ep}")
        if r[0] == ACK:
            return "ack"
        if r[0] == STALL:
            return "stall"
        if tok == SETUP:
            raise Failed("SETUP not ACKed")
        yield ("idle", 30)
    raise Failed("only NAKs")


def control_in(addr, typ, req, value, index, length, maxp=8):
    yield from tx_out(addr, 0, DATA0, bytes([typ, req]) + value.to_bytes(2, "little") +
                      index.to_bytes(2, "little") + length.to_bytes(2, "little"), tok=SETUP)
    got, pid = b"", DATA1
    while len(got) < length:
        d = yield from tx_in(addr, 0, pid)
        if d == "stall":
            return "stall"
        got += d
        pid ^= DATA0 ^ DATA1
        if len(d) < maxp:
            break
    r = yield from tx_out(addr, 0, DATA1, b"")
    return got if r == "ack" else r


def control_out(addr, typ, req, value, index, data=b""):
    yield from tx_out(addr, 0, DATA0, bytes([typ, req]) + value.to_bytes(2, "little") +
                      index.to_bytes(2, "little") + len(data).to_bytes(2, "little"), tok=SETUP)
    pid = DATA1
    for i in range(0, len(data), 8):
        r = yield from tx_out(addr, 0, pid, data[i:i + 8])
        if r == "stall":
            return r
        pid ^= DATA0 ^ DATA1
    d = yield from tx_in(addr, 0, DATA1)
    return "ack" if d == b"" else d


def enumerate_device(addr=5, reset_us=20, part=0):
    """What a PC does when a device is plugged in; part 1 or 2: only the first or second half
    of the questions (0: all). Returns everything it read."""
    r = {}
    yield ("idle", 200)
    yield ("reset", reset_us)
    yield ("idle", 200)
    if part != 2:
        r["dev8"] = yield from control_in(0, 0x80, 6, 0x0100, 0, 8)
    r["set_address"] = yield from control_out(0, 0x00, 5, addr, 0)
    yield ("idle", 300)
    if part != 2:
        r["device"] = yield from control_in(addr, 0x80, 6, 0x0100, 0, 18)
        r["cfg9"] = yield from control_in(addr, 0x80, 6, 0x0200, 0, 9)
        r["config"] = yield from control_in(addr, 0x80, 6, 0x0200, 0, 255)
        r["langs"] = yield from control_in(addr, 0x80, 6, 0x0300, 0, 255)
        r["maker"] = yield from control_in(addr, 0x80, 6, 0x0301, 0x409, 255)
    if part != 1:
        r["product"] = yield from control_in(addr, 0x80, 6, 0x0302, 0x409, 255)
        r["qualifier"] = yield from control_in(addr, 0x80, 6, 0x0600, 0, 10)
        r["set_config"] = yield from control_out(addr, 0x00, 9, 1, 0)
        r["set_idle"] = yield from control_out(addr, 0x21, 10, 0, 0)
        r["report"] = yield from control_in(addr, 0x81, 6, 0x2200, 0, 63 + 64)
        r["leds"] = yield from control_out(addr, 0x21, 9, 0x0200, 0, b"\x02")
    return r


def linux_plug_in(addr=7):
    """The order in which the Linux hub and HID drivers talk to a new low-speed keyboard: a first
    8-byte look with wLength 64, a second reset, address, descriptors, strings, configuration."""
    r = {}
    yield ("idle", 200)
    yield ("reset", 400)
    yield ("idle", 200)
    r["first"] = yield from control_in(0, 0x80, 6, 0x0100, 0, 64)
    yield ("reset", 400)
    yield ("idle", 200)
    r["set_address"] = yield from control_out(0, 0x00, 5, addr, 0)
    yield ("idle", 300)
    r["device"] = yield from control_in(addr, 0x80, 6, 0x0100, 0, 18)
    r["cfg9"] = yield from control_in(addr, 0x80, 6, 0x0200, 0, 9)
    r["config"] = yield from control_in(addr, 0x80, 6, 0x0200, 0, int.from_bytes(r["cfg9"][2:4], "little"))
    r["langs"] = yield from control_in(addr, 0x80, 6, 0x0300, 0, 255)
    r["product"] = yield from control_in(addr, 0x80, 6, 0x0302, 0x409, 255)
    r["maker"] = yield from control_in(addr, 0x80, 6, 0x0301, 0x409, 255)
    r["set_config"] = yield from control_out(addr, 0x00, 9, 1, 0)
    r["set_idle"] = yield from control_out(addr, 0x21, 10, 0, 0)
    r["report"] = yield from control_in(addr, 0x81, 6, 0x2200, 0, r["config"][25])
    r["leds"] = yield from control_out(addr, 0x21, 9, 0x0200, 0, b"\x00")
    return r


def windows_plug_in(addr=3):
    """Windows: the device descriptor read is cut off by a reset after its first packet, the
    configuration is asked for with 255 bytes, and there are requests a USB 1.1 keyboard must
    refuse (device qualifier, Microsoft OS string)."""
    r = {}
    yield ("idle", 200)
    yield ("reset", 400)
    yield ("idle", 200)
    yield from tx_out(0, 0, DATA0, bytes([0x80, 6, 0, 1, 0, 0, 64, 0]), tok=SETUP)
    r["first"] = yield from tx_in(0, 0, DATA1)
    yield ("reset", 400)
    yield ("idle", 200)
    r["set_address"] = yield from control_out(0, 0x00, 5, addr, 0)
    yield ("idle", 300)
    r["device"] = yield from control_in(addr, 0x80, 6, 0x0100, 0, 18)
    r["config"] = yield from control_in(addr, 0x80, 6, 0x0200, 0, 255)
    r["os_string"] = yield from control_in(addr, 0x80, 6, 0x03EE, 0, 18)
    r["langs"] = yield from control_in(addr, 0x80, 6, 0x0300, 0, 255)
    r["product"] = yield from control_in(addr, 0x80, 6, 0x0302, 0x409, 255)
    r["qualifier"] = yield from control_in(addr, 0x80, 6, 0x0600, 0, 10)
    r["status"] = yield from control_in(addr, 0x80, 0, 0, 0, 2)
    r["set_config"] = yield from control_out(addr, 0x00, 9, 1, 0)
    r["set_idle"] = yield from control_out(addr, 0x21, 10, 0, 0)
    r["report"] = yield from control_in(addr, 0x81, 6, 0x2200, 0, 63 + 64)
    r["leds"] = yield from control_out(addr, 0x21, 9, 0x0200, 0, b"\x02")
    return r
