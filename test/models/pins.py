"""Pin helpers shared by the far-end device models.

A model pin is either a whole 1-bit signal handle (e.g. ``dut.spi_sck``) or one bit of a
vector, given as ``(handle, bit)`` (e.g. ``(dut.uo_out, 3)``), so the models can be wired to
the chip's ``uo_out`` / ``uio_out`` / ``uio_oe`` / ``ui_in`` buses directly. Bit numbers count
from the LSB of a ``[N-1:0]`` vector.

Writes to single bits of a vector go through a per-signal shadow value, so two models that
write different bits of the same vector (``ui_in``) in the same time step never undo each
other (a plain read-modify-write would, because cocotb applies writes later in the step).

Two-state simulators (Verilator) store a written 'z' or 'x' as 0. So that "released" (z)
stays visible to the other models and the checks there, ``raw()`` reports the 'z'/'x' a model
last wrote through a Pin while the simulator still shows the 0 it turned into. Only bench
inputs are written this way (never chip outputs), so the result is what Icarus would show.
"""
import cocotb
from cocotb.triggers import First
from cocotb.types import Logic, LogicArray

_shadows = {}   # id(handle) -> list of chars, MSB first, for handles written bit-wise
_released = {}  # (id(handle), bit) -> 'z' or 'x' last written there (two-state simulators)


def two_state():
    """True on a simulator without x/z (Verilator)."""
    return "verilator" in (getattr(cocotb, "SIM_NAME", "") or "").lower()


class Pin:
    def __init__(self, spec):
        if isinstance(spec, Pin):
            self.handle, self.bit = spec.handle, spec.bit
        elif isinstance(spec, tuple):
            self.handle, self.bit = spec
        else:
            self.handle, self.bit = spec, None

    def __repr__(self):
        name = getattr(self.handle, "_name", "?")
        return f"Pin({name}{'' if self.bit is None else f'[{self.bit}]'})"

    def raw(self):
        """The pin's level as a character: '0', '1', 'x' or 'z' (lower case)."""
        s = str(self.handle.value).lower()
        c = s[-1] if self.bit is None else s[-1 - self.bit]
        if c == "0" and _released:
            return _released.get((id(self.handle), self.bit), c)
        return c

    def read(self):
        """1 or 0; None when the pin is x or z."""
        c = self.raw()
        return int(c) if c in "01" else None

    def write(self, v):
        """Drive 0, 1, or 'z' / 'x' (str)."""
        c = str(v).lower() if isinstance(v, str) else str(int(v))
        if two_state():
            if c in "xz":
                _released[(id(self.handle), self.bit)] = c
            else:
                _released.pop((id(self.handle), self.bit), None)
        if self.bit is None:
            self.handle.value = Logic(c)
            return
        key = id(self.handle)
        sh = _shadows.get(key)
        if sh is None:
            sh = [ch if ch in "01" else "0" for ch in str(self.handle.value).lower()]
            _shadows[key] = sh
        sh[len(sh) - 1 - self.bit] = c
        self.handle.value = LogicArray("".join(sh))

    def change(self):
        """A trigger that fires when this pin's signal (the whole vector) changes."""
        return self.handle.value_change


def pin(spec):
    return spec if isinstance(spec, Pin) else Pin(spec)


async def wait_change(*pins):
    """Wait until any of the given pins' signals changes value (a vector counts as changed
    when any bit changes; callers compare old and new levels themselves)."""
    seen, trigs = set(), []
    for p in pins:
        if id(p.handle) not in seen:
            seen.add(id(p.handle))
            trigs.append(p.change())
    await (trigs[0] if len(trigs) == 1 else First(*trigs))
