"""JTAG (IEEE 1149.1) scan chain model (cocotb).

    chain = JtagChain(tck, tms, tdi, tdo, [JtagTap(4, 0x4BA00477, idcode_ir=0xE),
                                           JtagTap(5, 0x2BA01477, idcode_ir=0x01)])
    chain.start()

Devices are listed from TDI to TDO: the host's TDI enters taps[0], taps[-1] drives TDO.
Every TAP has the 16-state controller, an instruction register of `ir_len` bits, a 1-bit
BYPASS register and a 32-bit IDCODE register:
- Test-Logic-Reset loads the IDCODE instruction (so the DR is IDCODE, as 1149.1 asks of a
  device with an IDCODE register); all-ones is BYPASS; any other instruction selects BYPASS.
- Capture-IR loads 0b...01 (bits 1:0 = 01, the rest 0); Capture-DR loads the IDCODE or 0
  (BYPASS). Update-IR makes the shifted instruction current.
- Rising TCK: TMS and TDI are sampled, shift registers shift (toward TDO), the state moves.
  Falling TCK: TDO shows bit 0 of the register being shifted (Shift-IR / Shift-DR), else it
  is `tdo_idle` (1; a real part would float TDO).
No clock of its own: any TCK rate works; TCK may stop at any level.
Logs for checks: `states` (state after every rising edge, chain-wide; all TAPs move together),
`scans` [(kind 'IR'/'DR', bits in as a string, bits out as a string)] in TDI order (first bit
first), `errors`.
"""
import cocotb

from .pins import pin, wait_change

STATES = ["TLR", "RTI", "SELDR", "CAPDR", "SHDR", "EX1DR", "PAUDR", "EX2DR", "UPDDR",
          "SELIR", "CAPIR", "SHIR", "EX1IR", "PAUIR", "EX2IR", "UPDIR"]
_NEXT = {  # state: (next with TMS=0, next with TMS=1)
    "TLR": ("RTI", "TLR"), "RTI": ("RTI", "SELDR"), "SELDR": ("CAPDR", "SELIR"),
    "CAPDR": ("SHDR", "EX1DR"), "SHDR": ("SHDR", "EX1DR"), "EX1DR": ("PAUDR", "UPDDR"),
    "PAUDR": ("PAUDR", "EX2DR"), "EX2DR": ("SHDR", "UPDDR"), "UPDDR": ("RTI", "SELDR"),
    "SELIR": ("CAPIR", "TLR"), "CAPIR": ("SHIR", "EX1IR"), "SHIR": ("SHIR", "EX1IR"),
    "EX1IR": ("PAUIR", "UPDIR"), "PAUIR": ("PAUIR", "EX2IR"), "EX2IR": ("SHIR", "UPDIR"),
    "UPDIR": ("RTI", "SELDR"),
}


def next_state(state, tms):
    return _NEXT[state][tms]


class JtagTap:
    def __init__(self, ir_len, idcode, idcode_ir):
        assert idcode & 1, "an IDCODE has bit 0 = 1"
        self.ir_len, self.idcode, self.idcode_ir = ir_len, idcode, idcode_ir
        self.bypass_ir = (1 << ir_len) - 1
        self.reset()

    def reset(self):
        self.ir = self.idcode_ir
        self.ir_sr = 0
        self.dr_sr = 0
        self.dr_len = 32

    def _dr_is_idcode(self):
        return self.ir == self.idcode_ir

    def capture(self, state):
        if state == "CAPIR":
            self.ir_sr = 0b01
        elif state == "CAPDR":
            if self._dr_is_idcode():
                self.dr_sr, self.dr_len = self.idcode, 32
            else:
                self.dr_sr, self.dr_len = 0, 1

    def shift(self, state, tdi):
        """One shift (rising edge in Shift-IR/DR); returns nothing (TDO was set at the fall)."""
        if state == "SHIR":
            self.ir_sr = (self.ir_sr >> 1) | (tdi << (self.ir_len - 1))
        else:
            self.dr_sr = (self.dr_sr >> 1) | (tdi << (self.dr_len - 1))

    def tdo_bit(self, state):
        if state == "SHIR":
            return self.ir_sr & 1
        if state == "SHDR":
            return self.dr_sr & 1
        return None


class JtagChain:
    def __init__(self, tck, tms, tdi, tdo, taps, tdo_idle=1):
        self.tck, self.tms, self.tdi, self.tdo = pin(tck), pin(tms), pin(tdi), pin(tdo)
        self.taps = list(taps)
        self.tdo_idle = tdo_idle
        self.state = "TLR"
        self.states = []
        self.scans = []
        self.errors = []
        self._outs = [tdo_idle] * len(self.taps)   # each TAP's TDO, set at the falling edge
        self._cur = None
        self._task = None
        self.tdo.write(tdo_idle)

    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _rise(self):
        tms, tdi = self.tms.read(), self.tdi.read()
        if tms is None or tdi is None:
            self.errors.append(f"TMS/TDI not 0/1 at a rising TCK in {self.state}")
            tms, tdi = tms or 0, tdi or 0
        st = self.state
        if st in ("SHIR", "SHDR"):
            ins = [tdi] + self._outs[:-1]            # what each TAP sees on its TDI
            for t, b in zip(self.taps, ins):
                t.shift(st, b)
            if self._cur is not None:
                self._cur[1].append(tdi)
                self._cur[2].append(self._outs[-1])
        nxt = next_state(st, tms)
        if nxt in ("SHIR", "SHDR") and st not in ("SHIR", "SHDR"):
            self._cur = ("IR" if nxt == "SHIR" else "DR", [], [])
        if st in ("SHIR", "SHDR") and nxt not in ("SHIR", "SHDR") and self._cur is not None:
            k, i, o = self._cur
            self.scans.append((k, "".join(map(str, i)), "".join(map(str, o))))
            self._cur = None
        if nxt == "TLR":
            for t in self.taps:
                t.reset()
        if nxt in ("CAPIR", "CAPDR"):
            for t in self.taps:
                t.capture(nxt)
        if nxt == "UPDIR":
            for t in self.taps:
                t.ir = t.ir_sr
        self.state = nxt
        self.states.append(nxt)

    def _fall(self):
        for i, t in enumerate(self.taps):
            b = t.tdo_bit(self.state)
            self._outs[i] = self.tdo_idle if b is None else b
        self.tdo.write(self._outs[-1])

    async def _run(self):
        last = self.tck.read()
        while True:
            await wait_change(self.tck)
            v = self.tck.read()
            if v == last or v is None:
                last = v
                continue
            last = v
            if v == 1:
                self._rise()
            else:
                self._fall()
