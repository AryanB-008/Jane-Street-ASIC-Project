"""Reference model of the Metronome CRC unit (Plan 2, Task 7; RTL: src/mt_crc.v).

Registers (each write takes effect at the end of the cycle):
  cfg    [4:0] width-1 (w = 1..32), [5] reflected (LSB-first), [8:7] feed select
         (0 off, 1 TX, 2 RX; only stored). Bit 6 is reserved and reads as 0.
  poly   polynomial without the x^w term: normal form in normal mode; in reflected mode it is
         already bit-reversed over w bits (0xEDB88320 for CRC-32), the hardware does not
         reverse it (the C API mt_crc_config does, from the normal form)
  value  running CRC (write = init), always read masked to the current w. The register is
         masked to w when written or stepped; a CFG write alone does not touch it, so after
         widening, bits left from before can show again: software writes VALUE after CFG.

One message bit:
  normal:    fb = value[w-1] ^ bit; value' = ((value << 1) ^ (fb ? poly : 0)) & mask(w)
  reflected: fb = value[0] ^ bit;   value' = ((value >> 1) ^ (fb ? poly : 0)) & mask(w)
The final XOR (and any output reflection) is done by software.
"""
from dataclasses import dataclass

M32 = 0xFFFF_FFFF
CFG_MASK = 0x1BF          # bit 6 reserved


def mask(w):
    return (1 << w) - 1


def reflect(x, w):
    """Bit-reverse the low w bits of x."""
    return int(format(x & mask(w), f"0{w}b")[::-1], 2)


class Crc:
    def __init__(self):
        self.reset()

    def reset(self):
        self.cfg = 0
        self.poly = 0
        self._val = 0

    # --- configuration fields
    @property
    def width(self):
        return (self.cfg & 0x1F) + 1

    @property
    def reflected(self):
        return bool(self.cfg >> 5 & 1)

    @property
    def feed(self):
        return self.cfg >> 7 & 3

    @property
    def value(self):
        return self._val & mask(self.width)

    # --- register writes / one message bit (each call is one cycle with only that event)
    def write_cfg(self, v):
        self.cfg = v & CFG_MASK

    def write_poly(self, v):
        self.poly = v & M32

    def write_value(self, v):
        self._val = v & mask(self.width)

    def next_value(self, bit):
        w, v = self.width, self.value
        if self.reflected:
            fb = (v ^ bit) & 1
            n = (v >> 1) ^ (self.poly if fb else 0)
        else:
            fb = (v >> (w - 1) ^ bit) & 1
            n = (v << 1) ^ (self.poly if fb else 0)
        return n & mask(w)

    def feed_bit(self, bit):
        self._val = self.next_value(bit & 1)

    def cycle(self, cfg=None, poly=None, value=None, bit=None):
        """One clock cycle with any mix of events, as the RTL sees them: all writes and the bit
        use the state from before the cycle; a value write wins over a bit."""
        m = mask(self.width)
        nv = self._val
        if value is not None:
            nv = value & m
        elif bit is not None:
            nv = self.next_value(bit & 1)
        if cfg is not None:
            self.cfg = cfg & CFG_MASK
        if poly is not None:
            self.poly = poly & M32
        self._val = nv


def crc_bits(bits, width, poly, init=0, reflected=False):
    """Run a whole bit sequence (in transmission order) through a fresh unit; returns the
    register value before the final XOR. poly is the POLY register value: normal form, or
    already reflected over width bits when reflected (see poly_reg)."""
    c = Crc()
    c.write_cfg((width - 1) | (int(reflected) << 5))
    c.write_poly(poly)
    c.write_value(init)
    for b in bits:
        c.feed_bit(b)
    return c.value


def poly_reg(poly, width, reflected):
    """POLY register value for a normal-form polynomial (what mt_crc_config writes)."""
    return reflect(poly, width) if reflected else poly & mask(width)


def bytes_to_bits(data, lsb_first):
    """Bits of a byte string in transmission order."""
    out = []
    for byte in data:
        order = range(8) if lsb_first else range(7, -1, -1)
        out.extend(byte >> i & 1 for i in order)
    return out


@dataclass(frozen=True)
class CrcSpec:
    """A standard CRC in this unit's scheme. In reflected mode the register already holds the
    CRC in reflected (LSB-first) form, which is the order the standard reflected CRCs
    use, so the result is value ^ xorout."""
    name: str
    width: int
    poly: int             # normal form (as published)
    init: int             # register init as written to VALUE (reflected form if reflected)
    reflected: bool
    xorout: int
    check: int            # published CRC of b"123456789"

    def cfg(self):
        return (self.width - 1) | (int(self.reflected) << 5)

    def poly_reg(self):
        """Value for the POLY register (reflected over w bits for reflected CRCs)."""
        return poly_reg(self.poly, self.width, self.reflected)

    def bits(self, data):
        return bytes_to_bits(data, lsb_first=self.reflected)

    def compute(self, data):
        return crc_bits(self.bits(data), self.width, self.poly_reg(), self.init,
                        self.reflected) ^ self.xorout


# Standard CRCs (parameters and check values from the Williams/reveng catalogue). For the
# reflected ones the init value is reflected too (all of them use 0 or all ones, which are
# symmetric).
CATALOG = {
    "CRC-5/USB":     CrcSpec("CRC-5/USB", 5, 0x05, 0x1F, True, 0x1F, 0x19),
    "CRC-8/SMBUS":   CrcSpec("CRC-8/SMBUS", 8, 0x07, 0x00, False, 0x00, 0xF4),
    "CRC-15/CAN":    CrcSpec("CRC-15/CAN", 15, 0x4599, 0x0000, False, 0x0000, 0x059E),
    "CRC-16/USB":    CrcSpec("CRC-16/USB", 16, 0x8005, 0xFFFF, True, 0xFFFF, 0xB4C8),
    "CRC-16/XMODEM": CrcSpec("CRC-16/XMODEM", 16, 0x1021, 0x0000, False, 0x0000, 0x31C3),
    "CRC-32":        CrcSpec("CRC-32", 32, 0x04C11DB7, 0xFFFF_FFFF, True, 0xFFFF_FFFF,
                             0xCBF43926),
}

CHECK_MESSAGE = b"123456789"
