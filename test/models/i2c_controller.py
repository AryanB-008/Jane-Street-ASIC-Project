"""I2C controller (far end of the chip's I2C target, Plan 3 Task 3) with clock-stretching
support, as a plain-Python cycle stepper shared by the ISS tests and cocotb.

    c = I2cController(script, low=40, high=40, hold=8)
    each cycle: scl_low, sda_low = c.step(scl_bus, sda_bus)
(the bus levels the controller sees at its pads this cycle; the return value is what it
drives from the next cycle: True = pull low, False = release).

script: list of ("start",), ("write", byte), ("read", ack), ("stop",); "start" after another
"start" without a "stop" is a repeated START. After a write, `acks` gets True (ACK) / False
(NACK); after a read, `data` gets the byte. Clock stretching: after releasing SCL the
controller waits until the bus shows SCL high before it counts the high time (`stretched`
counts the extra cycles). SDA changes `hold` cycles after SCL falls; it is sampled in the
middle of the high time. `log` records (cycle, event) for the checks."""


class I2cController:
    def __init__(self, script, low=40, high=40, hold=8, t_buf=60):
        self.script = list(script)
        self.low, self.high, self.hold, self.t_buf = low, high, hold, t_buf
        self.scl_low = self.sda_low = False
        self.acks, self.data, self.log = [], [], []
        self.stretched = 0
        self.max_stretch = 0
        self.done = False
        self.cycle = 0
        self.bus = (1, 1)
        self._gen = self._run()

    def step(self, scl, sda):
        self.bus = (scl, sda)
        try:
            next(self._gen)
        except StopIteration:
            self.done = True
        self.cycle += 1
        return self.scl_low, self.sda_low

    # ---------------------------------------------------------------- helpers (generators)
    def _wait(self, n):
        for _ in range(n):
            yield

    def _scl_high(self):
        """Release SCL, wait for the bus to show it high (stretching), keep it high, sampling
        SDA in the middle. Returns the sampled SDA level (also checks for a stuck bus)."""
        self.scl_low = False
        yield
        n = 0
        while self.bus[0] == 0:
            n += 1
            if n > 1_000_000:
                raise RuntimeError("SCL held low forever")
            yield
        if n:
            self.stretched += n
            self.max_stretch = max(self.max_stretch, n)
            self.log.append((self.cycle, f"stretch {n}"))
        yield from self._wait(self.high // 2)
        v = self.bus[1]
        yield from self._wait(self.high - self.high // 2)
        return v

    def _bit(self, b):
        """SCL is low on entry and on exit."""
        yield from self._wait(self.hold)
        self.sda_low = not b
        yield from self._wait(self.low - self.hold)
        v = yield from self._scl_high()
        self.scl_low = True
        return v

    def _run(self):
        yield from self._wait(10)
        in_xfer = False
        for item in self.script:
            op = item[0]
            if op == "start":
                if in_xfer:                       # repeated START from SCL low
                    yield from self._wait(self.hold)
                    self.sda_low = False
                    yield from self._wait(self.low - self.hold)
                    yield from self._scl_high()
                else:
                    yield from self._wait(self.t_buf)
                self.log.append((self.cycle, "start"))
                self.sda_low = True
                yield from self._wait(self.high)
                self.scl_low = True
                in_xfer = True
            elif op == "write":
                byte = item[1]
                for i in range(8):
                    yield from self._bit((byte >> (7 - i)) & 1)
                ack = yield from self._bit(1)
                self.acks.append(ack == 0)
                self.log.append((self.cycle, f"write {byte:02x} {'ack' if ack == 0 else 'nack'}"))
            elif op == "read":
                v = 0
                for i in range(8):
                    v = (v << 1) | (yield from self._bit(1))
                yield from self._bit(0 if item[1] else 1)
                self.data.append(v)
                self.log.append((self.cycle, f"read {v:02x}"))
            elif op == "stop":
                yield from self._wait(self.hold)
                self.sda_low = True
                yield from self._wait(self.low - self.hold)
                yield from self._scl_high()
                self.sda_low = False
                self.log.append((self.cycle, "stop"))
                in_xfer = False
                yield from self._wait(self.t_buf)
        self.done = True


def regfile_script(addr, ops):
    """I2C transactions for register-file operations: ("w", ptr, [bytes]) writes from ptr;
    ("r", ptr, n) sets the pointer, repeated START, reads n bytes; ("rc", n) reads n bytes from
    the current pointer; ("probe", other_addr) an address nobody answers."""
    s = []
    for op in ops:
        if op[0] == "w":
            s += [("start",), ("write", addr << 1), ("write", op[1])]
            s += [("write", b) for b in op[2]] + [("stop",)]
        elif op[0] == "r":
            s += [("start",), ("write", addr << 1), ("write", op[1]), ("start",),
                  ("write", addr << 1 | 1)]
            s += [("read", i + 1 < op[2]) for i in range(op[2])] + [("stop",)]
        elif op[0] == "rc":
            s += [("start",), ("write", addr << 1 | 1)]
            s += [("read", i + 1 < op[1]) for i in range(op[1])] + [("stop",)]
        elif op[0] == "probe":
            s += [("start",), ("write", op[1] << 1), ("stop",)]
    return s


def regfile_model(ops, init):
    """Expected read data (in order), final registers, number of STOPs."""
    regs, ptr, out = list(init), 0, []
    for op in ops:
        if op[0] == "w":
            ptr = op[1] & 15
            for b in op[2]:
                regs[ptr] = b
                ptr = (ptr + 1) & 15
        elif op[0] in ("r", "rc"):
            if op[0] == "r":
                ptr = op[1] & 15
            for _ in range(op[2] if op[0] == "r" else op[1]):
                out.append(regs[ptr])
                ptr = (ptr + 1) & 15
    return out, regs, len(ops)
