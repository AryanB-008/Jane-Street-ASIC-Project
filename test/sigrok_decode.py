"""Independent protocol checking with sigrok (Plan 2, Task 1).

Record pins cycle by cycle, write a VCD, and let sigrok's own protocol decoders (not our code)
say which bytes are on the wire. Works from cocotb tests and from plain Python.

    rec = PinRecorder(clock_period_ns=10)       # 1 cycle = 10 ns (100 MHz)
    rec.record(cycle, {"tx": 1})                # every cycle, or only when something changes
    rec.write_vcd("uart.vcd")
    decode_uart("uart.vcd", tx="tx", bit_cycles=868)   # -> {"tx": [UartByte(...), ...]}

Times returned by the decoders are VCD timestamps, which for a PinRecorder file are clock
cycles (one VCD time unit = one clock period).

sigrok-cli is looked up in $SIGROK_CLI, then PATH (`source scripts/env.sh` puts the wrapper
from scripts/setup-tools.sh there), then <repo>/tools/bin.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from typing import NamedTuple

__all__ = [
    "PinRecorder", "Annotation", "UartByte", "SpiWord", "I2cEvent", "DecodeError",
    "find_sigrok_cli", "sigrok_available", "decode", "decode_uart", "decode_spi", "decode_i2c",
]


class DecodeError(RuntimeError):
    """sigrok failed, or the decoder reported a protocol error (frame error, ...)."""


# --------------------------------------------------------------------------------------------
# Recording and VCD writing
# --------------------------------------------------------------------------------------------

_UNITS = [("s", 10**15), ("ms", 10**12), ("us", 10**9), ("ns", 10**6), ("ps", 10**3), ("fs", 1)]


def _timescale(period_ns) -> str:
    """VCD timescale string for one clock period, e.g. 10 -> '10 ns', 20.833 -> '20833 ps'."""
    fs = Fraction(str(period_ns)) * 10**6
    if fs <= 0 or fs.denominator != 1:
        raise ValueError(f"clock period {period_ns} ns must be a positive multiple of 1 fs")
    fs = int(fs)
    for unit, scale in _UNITS:
        if fs % scale == 0:
            return f"{fs // scale} {unit}"
    raise AssertionError("unreachable")


def _vcd_id(i: int) -> str:
    chars = [chr(c) for c in range(33, 127)]
    s = ""
    while True:
        s += chars[i % len(chars)]
        i //= len(chars)
        if i == 0:
            return s


class PinRecorder:
    """Records named 1-bit signals per clock cycle and writes a VCD containing only changes.

    record(cycle, {name: value}) may be called every cycle or only on changes; cycles must not
    go backwards. A signal keeps its last value until recorded again. Values are 0/1 (anything
    truthy is 1) or 'x'/'z'. Signal names must be valid VCD identifiers (no spaces).
    """

    def __init__(self, names=None, clock_period_ns=10.0):
        self.clock_period_ns = clock_period_ns
        self.timescale = _timescale(clock_period_ns)
        self._changes: dict[str, list[tuple[int, str]]] = {}
        self._first = None
        self._last = None
        for n in names or ():
            self._add(n)

    def _add(self, name):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\[\]]*", name):
            raise ValueError(f"bad signal name {name!r}")
        self._changes.setdefault(name, [])

    @staticmethod
    def _norm(v) -> str:
        if isinstance(v, str):
            v = v.lower()
            if v in ("0", "1", "x", "z"):
                return v
            raise ValueError(f"bad value {v!r}")
        return "1" if v else "0"

    def record(self, cycle: int, values: dict):
        cycle = int(cycle)
        if self._last is not None and cycle < self._last:
            raise ValueError(f"cycle {cycle} is before the last recorded cycle {self._last}")
        if self._first is None:
            self._first = cycle
        self._last = cycle
        for name, v in values.items():
            self._add(name)
            v = self._norm(v)
            ch = self._changes[name]
            if ch and ch[-1][0] == cycle:
                ch.pop()           # same cycle recorded twice: last write wins
            if not ch or ch[-1][1] != v:
                ch.append((cycle, v))

    @property
    def names(self):
        return list(self._changes)

    def changes(self, name):
        """[(cycle, value)] for every change of `name` (values as '0'/'1'/'x'/'z')."""
        return list(self._changes[name])

    def value(self, name, cycle):
        """The recorded value of `name` at `cycle` ('x' before its first record)."""
        v = "x"
        for c, val in self._changes[name]:
            if c > cycle:
                break
            v = val
        return v

    def write_vcd(self, path, end_cycle=None, scope="top"):
        """Write the VCD. The trace ends at end_cycle (default: last recorded cycle + 1)."""
        if self._first is None:
            raise ValueError("nothing recorded")
        end = self._last + 1 if end_cycle is None else int(end_cycle)
        ids = {n: _vcd_id(i) for i, n in enumerate(self._changes)}
        events: dict[int, list[str]] = {}
        for n, ch in self._changes.items():
            for c, v in ch:
                events.setdefault(c, []).append(v + ids[n])
        # Every signal gets a value at the first cycle (x if it was first recorded later).
        first = events.setdefault(self._first, [])
        have = {e[1:] for e in first}
        first[:0] = ["x" + ids[n] for n in self._changes if ids[n] not in have]
        with open(path, "w") as f:
            f.write(f"$timescale {self.timescale} $end\n$scope module {scope} $end\n")
            for n in self._changes:
                f.write(f"$var wire 1 {ids[n]} {n} $end\n")
            f.write("$upscope $end\n$enddefinitions $end\n")
            for c in sorted(events):
                f.write(f"#{c}\n")
                f.write("\n".join(events[c]) + "\n")
            if end > max(events):
                f.write(f"#{end}\n")
        return path


# --------------------------------------------------------------------------------------------
# Running sigrok
# --------------------------------------------------------------------------------------------

def find_sigrok_cli():
    """Path of a runnable sigrok-cli, or None."""
    cand = [os.environ.get("SIGROK_CLI"), shutil.which("sigrok-cli"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "bin",
                         "sigrok-cli")]
    for c in cand:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    return None


def sigrok_available(decoders=("uart", "spi", "i2c")) -> bool:
    """True if sigrok-cli runs and lists every decoder in `decoders`."""
    exe = find_sigrok_cli()
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    listed = set(re.findall(r"^\s{2}(\S+)\s", out, re.M))
    return all(d in listed for d in decoders)


def vcd_samplerate(vcd_path) -> float:
    """Samples per second of a VCD (one sample per timescale unit, as sigrok reads it)."""
    with open(vcd_path) as f:
        head = f.read(4096)
    m = re.search(r"\$timescale\s+(\d+)\s*([munpf]?s)\s+\$end", head)
    if not m:
        raise DecodeError(f"{vcd_path}: no $timescale")
    scale = dict(_UNITS)[m.group(2)]
    return 1e15 / (int(m.group(1)) * scale)


class Annotation(NamedTuple):
    start: int      # first sample (VCD time unit; a clock cycle for PinRecorder files)
    end: int        # sample after the last one
    text: str


_ANN_RE = re.compile(r"^(\d+)-(\d+) (\S+): (.*)$")


def decode(vcd_path, decoder, channels: dict, options: dict | None = None,
           annotation: str | None = None, timeout=120, stack: str | None = None) -> list[Annotation]:
    """Run one sigrok decoder on a VCD and return its annotations of one class.

    channels: decoder channel -> VCD signal name, e.g. {"tx": "uart_tx"}.
    options: decoder options, e.g. {"baudrate": 115200}.
    stack: a second decoder (with its options) fed by the first, e.g.
    "usb_packet:signalling=low-speed"; the annotations are then the second one's.
    annotation: annotation class (see `sigrok-cli -P <decoder> --show`); None shows all
    classes (sigrok-cli does not say which class a line belongs to, so one class per call is
    safer when texts could collide).
    """
    exe = find_sigrok_cli()
    if not exe:
        raise DecodeError("sigrok-cli not found (run scripts/setup-tools.sh, source scripts/env.sh)")
    pd = decoder + "".join(f":{k}={v}" for k, v in channels.items())
    pd += "".join(f":{k}={v}" for k, v in (options or {}).items())
    if stack:
        pd += "," + stack
        decoder = stack.split(":")[0]
    cmd = [exe, "-I", "vcd:skip=0", "-i", str(vcd_path), "-P", pd,
           "-A", decoder if annotation is None else f"{decoder}={annotation}",
           "--protocol-decoder-samplenum"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    # One unrelated bundled decoder (tenma-72-7745) fails to load under the AppImage's Python
    # 3.5 and says so on stderr; that is harmless. Any other "srd:"/"sr:" error is not.
    errs = [ln for ln in p.stderr.splitlines()
            if ln.strip() and "tenma" not in ln and "SyntaxError: invalid syntax" not in ln
            and "Inexact rounding of samplerate" not in ln]
    if p.returncode != 0 or errs:
        raise DecodeError(f"sigrok-cli failed ({p.returncode}): {' '.join(cmd)}\n"
                          + "\n".join(errs))
    anns = []
    for ln in p.stdout.splitlines():
        m = _ANN_RE.match(ln)
        if not m:
            raise DecodeError(f"unexpected sigrok output line: {ln!r}")
        anns.append(Annotation(int(m.group(1)), int(m.group(2)), m.group(4)))
    return anns


def _decode_parallel(calls):
    """Run several decode(*args) at once (each is a separate sigrok-cli process)."""
    if len(calls) == 1:
        return [decode(*calls[0])]
    with ThreadPoolExecutor(max_workers=len(calls)) as ex:
        return list(ex.map(lambda c: decode(*c), calls))


# --------------------------------------------------------------------------------------------
# UART
# --------------------------------------------------------------------------------------------

class UartByte(NamedTuple):
    start: int      # first data bit, as sigrok places it (within +-1 sample of the true edge)
    value: int


def decode_uart(vcd_path, rx=None, tx=None, *, baud=None, bit_cycles=None, data_bits=8,
                parity="none", stop_bits=1.0, bit_order="lsb-first", strict=True):
    """Decode UART on one or two lines. Give the bit time as `baud` (bits per second) or
    `bit_cycles` (VCD samples per bit). Returns {"rx": [UartByte], "tx": [UartByte]} for the
    lines given. strict: raise DecodeError on any decoder warning (frame or parity error)."""
    if (baud is None) == (bit_cycles is None):
        raise ValueError("give exactly one of baud, bit_cycles")
    if baud is None:
        baud = vcd_samplerate(vcd_path) / bit_cycles
    lines = {d: s for d, s in (("rx", rx), ("tx", tx)) if s is not None}
    if not lines:
        raise ValueError("give rx and/or tx")
    opts = {"baudrate": int(round(baud)), "data_bits": data_bits, "parity": parity,
            "stop_bits": f"{float(stop_bits):.1f}", "bit_order": bit_order, "format": "hex"}
    calls = []
    for d, sig in lines.items():
        calls += [(vcd_path, "uart", {d: sig}, opts, f"{d}-{c}")
                  for c in ("data", "warnings", "parity-err")]
    res = iter(_decode_parallel(calls))
    out = {}
    for d, sig in lines.items():
        data, warn, perr = next(res), next(res), next(res)
        if strict and (warn or perr):
            raise DecodeError(f"UART {d} on {sig}: " + "; ".join(
                f"{a.text} at {a.start}" for a in sorted(warn + perr)))
        out[d] = [UartByte(a.start, int(a.text, 16)) for a in data]
    return out


# --------------------------------------------------------------------------------------------
# SPI
# --------------------------------------------------------------------------------------------

class SpiWord(NamedTuple):
    start: int
    mosi: int | None
    miso: int | None


def decode_spi(vcd_path, clk, mosi=None, miso=None, cs=None, *, mode=0, cpol=None, cpha=None,
               bitorder="msb-first", wordsize=8, cs_polarity="active-low", strict=True):
    """Decode SPI. Returns a list of transfers, each a list of SpiWord(start, mosi, miso)
    (mosi/miso is None for a line not given). With `cs`, one transfer per chip-select frame
    (only whole words inside a frame are decoded); without it, everything is one transfer.
    mode 0..3 sets CPOL/CPHA (or give cpol/cpha). strict: raise on decoder warnings."""
    if mosi is None and miso is None:
        raise ValueError("give mosi and/or miso")
    cpol = (mode >> 1) & 1 if cpol is None else cpol
    cpha = mode & 1 if cpha is None else cpha
    ch = {"clk": clk}
    for k, v in (("mosi", mosi), ("miso", miso), ("cs", cs)):
        if v is not None:
            ch[k] = v
    opts = {"cpol": cpol, "cpha": cpha, "bitorder": bitorder, "wordsize": wordsize}
    if cs is not None:
        opts["cs_polarity"] = cs_polarity
    lines = [ln for ln in ("mosi", "miso") if ln in ch]
    calls = [(vcd_path, "spi", ch, opts, f"{ln}-data") for ln in lines]
    calls.append((vcd_path, "spi", ch, opts, "warnings"))
    if cs is not None:
        calls.append((vcd_path, "spi", ch, opts, f"{lines[0]}-transfer"))
    res = _decode_parallel(calls)
    words: dict[int, dict] = {}
    for ln, anns in zip(lines, res):
        for a in anns:
            words.setdefault(a.start, {})[ln] = int(a.text, 16)
    bad = res[len(lines)]
    if strict and bad:
        raise DecodeError("SPI: " + "; ".join(f"{a.text} at {a.start}" for a in bad))
    ws = [SpiWord(s, w.get("mosi"), w.get("miso")) for s, w in sorted(words.items())]
    if cs is None:
        return [ws] if ws else []
    frames = res[-1]
    transfers = [[w for w in ws if f.start <= w.start < f.end] for f in frames]
    # A frame still open at the end of the trace has no transfer annotation; keep its words.
    last_end = frames[-1].end if frames else -1
    tail = [w for w in ws if w.start >= last_end]
    if tail:
        transfers.append(tail)
    return transfers


# --------------------------------------------------------------------------------------------
# I2C
# --------------------------------------------------------------------------------------------

class I2cEvent(NamedTuple):
    start: int
    kind: str           # start, repeat-start, stop, address-read, address-write,
    value: int | None   # data-read, data-write, ack, nack; value for address/data


_I2C_TEXT = [  # (regex on the long annotation text, kind) in sigrok 0.7.2 / libsigrokdecode 0.5.3
    (r"Start repeat", "repeat-start"),
    (r"Start", "start"),
    (r"Stop", "stop"),
    (r"ACK", "ack"),
    (r"NACK", "nack"),
    (r"Address read: ([0-9A-Fa-f]+)", "address-read"),
    (r"Address write: ([0-9A-Fa-f]+)", "address-write"),
    (r"Data read: ([0-9A-Fa-f]+)", "data-read"),
    (r"Data write: ([0-9A-Fa-f]+)", "data-write"),
]


def decode_i2c(vcd_path, scl, sda, *, strict=True):
    """Decode I2C into a list of I2cEvent in time order. Addresses are 7-bit (unshifted).
    strict: raise DecodeError on decoder warnings."""
    ch = {"scl": scl, "sda": sda}
    opts = {"address_format": "shifted"}  # sigrok: "shifted" = 7-bit address
    classes = "start:repeat-start:stop:ack:nack:address-read:address-write:data-read:data-write"
    anns, bad = _decode_parallel([(vcd_path, "i2c", ch, opts, classes),
                                  (vcd_path, "i2c", ch, opts, "warnings")])
    events = []
    # sigrok prints the R/W bit as its own "Read"/"Write" annotation in the address classes,
    # and not always in time order.
    for a in sorted(anns):
        if a.text in ("Read", "Write"):
            continue
        for rx, kind in _I2C_TEXT:
            m = re.fullmatch(rx, a.text)
            if m:
                events.append(I2cEvent(a.start, kind, int(m.group(1), 16) if m.groups() else None))
                break
        else:
            raise DecodeError(f"unknown I2C annotation {a.text!r} at {a.start}")
    if strict and bad:
        raise DecodeError("I2C: " + "; ".join(f"{a.text} at {a.start}" for a in bad))
    return events
