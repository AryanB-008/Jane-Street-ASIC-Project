"""10BASE-T receiver model (IEEE 802.3 clauses 3, 4, 7 and 14) with timing checks.

Written from the standard, not from the driver: it only sees the edges of TD+ and TD-.

    rx = Eth10Receiver(ns_per_cycle=1000 / 60)
    rx.edge(cycle, p, n)          whenever TD+ or TD- changes (first call: the idle levels)
    r = rx.decode(end_cycle)      r.frames, r.pulses, r.errors
or in cocotb: rx = Eth10Receiver(...).start(td_p=(dut.uo_out, 0), td_n=(dut.uo_out, 1), cycle_ns=10)

Line states: TD+ high / TD- low = positive, the reverse = negative, both low = idle. Both high
is always an error. Everything between two idle periods is one burst: a link pulse or a frame.

Checks (each adds (time_ns, text) to `errors`):
- link pulse: positive only, 100 ns +-`tol_ns`; after 8..24 ms (`link_ms`) of silence; silence
  is never longer than 24 ms;
- frame, clock recovery: the receiver keeps its own estimate of the middle of the bit and
  moves it to every mid-bit edge it finds. Every bit must have an edge within +-`tol_ns` of
  the expected middle, and any other edge must lie within `tol_ns` of a bit boundary. The mean
  bit time over the frame must be 100 ns +-100 ppm (plus what the edge tolerance allows);
- TD+ and TD- complementary from the first edge to the end of the frame, i.e. never idle and
  never both high, not even for one cycle;
- 7 bytes 0x55, SFD 0xD5, whole bytes, 64..1518 bytes, FCS (zlib.crc32);
- end of frame: after the last data bit the line stays positive so that it is positive for
  250..450 ns after its last crossing, then idle;
- gap: >= 9.6 us from the end of the last data bit to the start of the next preamble.

parse_udp() takes the bytes of a frame apart (Ethernet II, IPv4, UDP) and checks lengths and both checksums.
"""
import zlib
from dataclasses import dataclass, field

BIT = 100.0                  # ns


@dataclass
class Frame:
    t_start: float           # ns, first edge (start of the first preamble bit)
    t_end: float = 0.0       # end of the last data bit
    t_idle: float = 0.0      # end of the end-of-frame mark
    preamble: bytes = b""    # including the SFD
    data: bytes = b""        # destination address .. FCS
    fcs_ok: bool = False
    gap_ns: float = None     # t_end of the frame before -> t_start (None: first frame)
    idle_gap_ns: float = None    # t_idle of the frame before -> t_start
    idl_ns: float = 0.0      # end-of-frame mark after the last data bit
    max_dev_ns: float = 0.0  # largest distance of an edge from its expected place
    bit_ns: float = 0.0      # mean bit time


@dataclass
class Result:
    frames: list = field(default_factory=list)
    pulses: list = field(default_factory=list)       # (t_ns, width_ns, silence before it in ns)
    errors: list = field(default_factory=list)

    @property
    def texts(self):
        return [t for _, t in self.errors]


class Eth10Receiver:
    def __init__(self, ns_per_cycle=1000 / 60, tol_ns=5.0, link_ms=(8.0, 24.0)):
        self.ns, self.tol, self.link_ms = ns_per_cycle, tol_ns, link_ms
        self.edges = []                  # (t_ns, p, n)

    # ---- input
    def edge(self, cycle, p, n):
        s = (int(p), int(n))
        if not self.edges or self.edges[-1][1:] != s:
            self.edges.append((cycle * self.ns, *s))

    def start(self, td_p, td_n, cycle_ns=10):
        """cocotb: follow two pins ((handle, bit)); one chip cycle takes cycle_ns of sim time."""
        import cocotb
        from cocotb.triggers import First
        from cocotb.utils import get_sim_time
        from .pins import pin
        a, b = pin(td_p), pin(td_n)

        async def run():
            trig = [a.change()] if a.handle is b.handle else [a.change(), b.change()]
            while True:
                p, n = a.read(), b.read()
                if p is not None and n is not None:
                    self.edge(int(get_sim_time("ns")) / cycle_ns, p, n)
                await (trig[0] if len(trig) == 1 else First(*trig))
        self._task = cocotb.start_soon(run())
        return self

    # ---- decoding
    def decode(self, end_cycle):
        r = Result()
        end = end_cycle * self.ns
        segs = [(t, self.edges[i + 1][0] if i + 1 < len(self.edges) else end, p - n, p & n)
                for i, (t, p, n) in enumerate(self.edges)]
        bursts, cur = [], []
        for t0, t1, lv, both in segs:
            if both:
                r.errors.append((t0, "TD+ and TD- both high for %.1f ns" % (t1 - t0)))
                lv = 0
            if lv == 0:
                if cur:
                    bursts.append(cur)
                cur = []
            else:
                cur.append((t0, t1, lv))
        if cur:
            r.errors.append((cur[0][0], "burst not finished at the end of the trace"))
        last_active = None               # end of the last burst
        prev = None                      # frame before
        for b in bursts:
            t0, t1 = b[0][0], b[-1][1]
            silence = None if last_active is None else t0 - last_active
            if silence is not None and silence > self.link_ms[1] * 1e6 + self.tol:
                r.errors.append((t0, "line silent for %.3f ms" % (silence / 1e6)))
            if len(b) == 1 and b[0][2] == 1 and t1 - t0 < 2.5 * BIT:       # link pulse
                w = t1 - t0
                if abs(w - BIT) > self.tol:
                    r.errors.append((t0, "link pulse %.1f ns wide" % w))
                if silence is not None and silence < self.link_ms[0] * 1e6 - self.tol:
                    r.errors.append((t0, "link pulse %.3f ms after the last activity"
                                     % (silence / 1e6)))
                r.pulses.append((t0, w, silence))
            else:
                f = self._frame(b, r.errors)
                if prev is not None:
                    f.gap_ns = f.t_start - prev.t_end
                    f.idle_gap_ns = f.t_start - prev.t_idle
                    if f.gap_ns < 96 * BIT - 0.5:
                        r.errors.append((t0, "gap between frames %.1f ns" % f.gap_ns))
                r.frames.append(f)
                prev = f
            last_active = t1
        if last_active is not None and end - last_active > self.link_ms[1] * 1e6 + self.tol:
            r.errors.append((end, "line silent for %.3f ms at the end" % ((end - last_active) / 1e6)))
        r.errors.sort(key=lambda e: e[0])
        return r

    def _frame(self, b, errors):
        f = Frame(t_start=b[0][0])

        def err(t, text):
            errors.append((t, text))
        f.t_idle = b[-1][1]
        f.t_end = f.t_idle
        # crossings inside the burst: (time, new level)
        x = [(s[0], s[2]) for s in b[1:]]
        if len(x) < 8:
            err(f.t_start, "burst with %d edges is neither a link pulse nor a frame" % len(x))
            return f
        # The preamble 1010... has edges only in the middle of its bits, 100 ns apart: the
        # first crossing is the middle of the first bit.
        mid, i, bits, devs = x[0][0], 0, [], []
        first_mid = last_mid = mid
        while True:
            # the edge in the middle of the bit at `mid`
            while i < len(x) and x[i][0] < mid - BIT / 4:        # edges before it: boundary
                d = x[i][0] - (mid - BIT / 2)
                devs.append(abs(d))
                if abs(d) > self.tol:
                    err(x[i][0], "bit %d: edge %.1f ns off the bit boundary" % (len(bits), d))
                i += 1
            if i == len(x) or x[i][0] > mid + BIT / 4:
                break                                             # no mid-bit edge
            d = x[i][0] - mid
            devs.append(abs(d))
            if abs(d) > self.tol:
                err(x[i][0], "bit %d: mid-bit edge %.1f ns off" % (len(bits), d))
            bits.append(1 if x[i][1] == 1 else 0)
            last_mid = x[i][0]
            mid = last_mid + BIT                                  # follow the transmitter
            i += 1
        f.max_dev_ns = max(devs)
        f.t_end = last_mid + BIT / 2
        if len(bits) > 1:
            f.bit_ns = (last_mid - first_mid) / (len(bits) - 1)
            allowed = BIT * 1e-4 + 2 * self.tol / (len(bits) - 1)
            if abs(f.bit_ns - BIT) > allowed:
                err(f.t_start, "bit time %.4f ns" % f.bit_ns)
        # what follows must be the end-of-frame mark: positive to the end of the burst
        f.idl_ns = f.t_idle - f.t_end
        if i != len(x) or b[-1][2] != 1:
            err(mid, "no mid-bit edge at bit %d" % len(bits))
        elif not 250 - self.tol <= f.t_idle - x[-1][0] <= 450 + self.tol:
            err(f.t_end, "end-of-frame mark: positive for %.1f ns after the last crossing"
                % (f.t_idle - x[-1][0]))
        if abs((x[0][0] - f.t_start) - BIT / 2) > self.tol or b[0][2] != -1:
            err(f.t_start, "first half-bit is not 50 ns negative")
        # bits -> bytes: preamble until the first two equal bits (11 = end of the SFD)
        sfd = next((k for k in range(1, len(bits)) if bits[k] == bits[k - 1]), None)
        if sfd is None or bits[sfd] != 1:
            err(f.t_start, "no start-of-frame delimiter")
            return f

        def to_bytes(v):
            return bytes(sum(bit << k for k, bit in enumerate(v[j:j + 8]))
                         for j in range(0, len(v) - len(v) % 8, 8))
        f.preamble = to_bytes(bits[:sfd + 1])
        if sfd + 1 != 64 or f.preamble != b"\x55" * 7 + b"\xd5":
            err(f.t_start, "preamble + SFD is %d bits: %s" % (sfd + 1, f.preamble.hex()))
        rest = bits[sfd + 1:]
        if len(rest) % 8:
            err(f.t_end, "%d bits after the last whole byte" % (len(rest) % 8))
        f.data = to_bytes(rest)
        if not 64 <= len(f.data) <= 1518:
            err(f.t_start, "frame of %d bytes" % len(f.data))
        f.fcs_ok = (len(f.data) >= 4 and
                    zlib.crc32(f.data[:-4]).to_bytes(4, "little") == f.data[-4:])
        if not f.fcs_ok:
            err(f.t_end, "wrong FCS")
        return f


# ------------------------------------------------------------------------- packet contents

def inet_sum(b):
    """RFC 1071 sum of big-endian 16-bit words, folded (0xFFFF for a valid header)."""
    if len(b) % 2:
        b += b"\0"
    s = sum(int.from_bytes(b[i:i + 2], "big") for i in range(0, len(b), 2))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return s


def parse_udp(frame):
    """frame: destination address .. FCS. Returns a dict; raises ValueError if anything in the
    Ethernet II, IPv4 or UDP header is wrong."""
    def need(ok, text):
        if not ok:
            raise ValueError(text)
    body = frame[:-4]
    need(body[12:14] == b"\x08\x00", "EtherType %s is not IPv4" % body[12:14].hex())
    ip = body[14:]
    need(ip[0] == 0x45, "IP version/header length 0x%02x" % ip[0])
    need(inet_sum(ip[:20]) == 0xFFFF, "IP header checksum")
    total = int.from_bytes(ip[2:4], "big")
    need(28 <= total <= len(ip), "IP total length %d of %d" % (total, len(ip)))
    need(not any(ip[total:]), "padding is not zero")
    need(int.from_bytes(ip[6:8], "big") & 0x3FFF == 0, "IP fragment")
    need(ip[8] > 0, "TTL 0")
    need(ip[9] == 17, "IP protocol %d is not UDP" % ip[9])
    udp = ip[20:total]
    n = int.from_bytes(udp[4:6], "big")
    need(n == len(udp), "UDP length %d, IP says %d" % (n, len(udp)))
    if udp[6:8] != b"\0\0":              # 0 = sender did not compute one
        pseudo = ip[12:20] + bytes([0, 17]) + udp[4:6]
        need(inet_sum(pseudo + udp) == 0xFFFF, "UDP checksum")
    return dict(dst=body[:6], src=body[6:12], src_ip=ip[12:16], dst_ip=ip[16:20], ttl=ip[8],
                ident=int.from_bytes(ip[4:6], "big"),
                src_port=int.from_bytes(udp[:2], "big"), dst_port=int.from_bytes(udp[2:4], "big"),
                udp_checksum=udp[6:8] != b"\0\0", payload=udp[8:])


def write_pcap(path, frames):
    """Frames (bytes with FCS) as a pcap file, for tcpdump or Wireshark. The FCS is left out,
    as in a capture on a PC."""
    with open(path, "wb") as f:
        f.write(b"".join(v.to_bytes(n, "little") for v, n in
                         ((0xA1B2C3D4, 4), (2, 2), (4, 2), (0, 4), (0, 4), (65535, 4), (1, 4))))
        for i, d in enumerate(frames):
            d = d[:-4]
            f.write(b"".join(v.to_bytes(4, "little") for v in (0, i, len(d), len(d))) + d)
    return path


# --------------------------------------------------------- reference line signal (for tests)

def line_signal(data, preamble=b"\x55" * 7 + b"\xd5", idl_ns=300.0):
    """The standard's signal for `data` (already with FCS): [(t_ns, p, n)] from t = 0, ending
    with idle. For testing receivers; independent of the driver."""
    out, t = [], 0.0
    for byte in preamble + data:
        for k in range(8):
            one = byte >> k & 1
            out += [(t, 1 - one, one), (t + BIT / 2, one, 1 - one)]
            t += BIT
    out += [(t, 1, 0), (t + idl_ns, 0, 0)]
    # keep real changes only
    res, last = [], (0, 0)
    for t, p, n in out:
        if (p, n) != last:
            res.append((t, p, n))
            last = (p, n)
    return res
