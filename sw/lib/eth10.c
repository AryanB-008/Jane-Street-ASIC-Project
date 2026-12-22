/* 10BASE-T transmitter and receiver on timed ports. Overview and timing in include/eth10.h. */
#include "eth10.h"

/* Cycles between reading NOW and a scheduled start: room for the stores that set it up (12
 * instructions in send_words()). */
#define LEAD 100u
#define TP_IDL 0x3Fu             /* end-of-frame mark: 6 half-bits high */
/* STATUS: words in the TX and RX FIFO */
#define ST_TXFIFO 0x7u
#define ST_RXFIFO (7u << 3)
/* Port registers, for port base addresses (&MT_PORT_CFG(k)) kept in registers */
#define P_TX(b)     ((b)[0x0C / 4])
#define P_RX(b)     ((b)[0x10 / 4])
#define P_STATUS(b) ((b)[0x14 / 4])
#define P_START(b)  ((b)[0x18 / 4])
#define P_WAIT(b)   ((b)[0x24 / 4])

typedef uint16_t __attribute__((may_alias)) u16a;    /* halfword view of a byte buffer */

static inline uint32_t later(uint32_t a, uint32_t b) { return (int32_t)(a - b) >= 0 ? a : b; }

/* 16 data bits -> 32 half-bits, first bit in bit 0. The data bits are spread to the even
 * positions; adding 01 to each pair gives 0 -> 01 (high, low) and 1 -> 10 (low, high), read
 * from the low bit up. Always inlined: the send loop has no time for a call. */
static inline __attribute__((always_inline)) uint32_t manchester(uint32_t s) {
    s = (s | s << 8) & 0x00FF00FFu;
    s = (s | s << 4) & 0x0F0F0F0Fu;
    s = (s | s << 2) & 0x33333333u;
    s = (s | s << 1) & 0x55555555u;
    return s + 0x55555555u;
}

static void ports_on(const eth10_t *e) {
    mt_port_setup(e->kp, e->cfg_p, e->period, 32);
    mt_port_setup(e->kn, e->cfg_n, e->period, 32);
}

void eth10_init(eth10_t *e, unsigned kp, unsigned kn, unsigned pin_p, unsigned pin_n) {
    e->kp = kp;
    e->kn = kn;
    e->cfg_p = MT_CFG_PINS(pin_p, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST;
    e->cfg_n = MT_CFG_PINS(pin_n, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST;
    e->period = 3;
    e->gap = 594;
    e->link = 960000;
    /* TD- follows GPIO_OUT while its port computes an FCS: keep it a low output */
    const uint32_t pins = 1u << pin_p | 1u << pin_n;
    mt_gpio_clear(pins);
    mt_gpio_oe_set(pins >> 7);
    ports_on(e);
    e->t_free = mt_now();
    e->t_link = e->t_free + e->link;
}

/* CRC-32 (reflected, no final inversion) of n bytes from the state `crc`: port kn shifts them,
 * on no pin, into its CRC unit. Leaves the port that way: ports_on() afterwards. */
static uint32_t crc32(const eth10_t *e, const uint8_t *b, unsigned n, uint32_t crc) {
    const unsigned k = e->kn;
    mt_port_setup(k, MT_CFG_PINS(MT_PIN_NONE, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST, 2, 16);
    MT_PORT_CRC_CFG(k) = 31u | 1u << 5 | 1u << 7;    /* 32 bits, reflected, fed by TX bits */
    MT_PORT_CRC_POLY(k) = 0xEDB88320u;
    MT_PORT_CRC_VALUE(k) = crc;
    for (; n > 1; n -= 2, b += 2)
        mt_port_put(k, *(const u16a *)b);
    while (mt_port_busy(k))
        ;
    if (n) {
        MT_PORT_WIDTH(k) = 8;
        mt_port_put(k, *b);
        while (mt_port_busy(k))
            ;
    }
    crc = mt_crc_value(k);
    MT_PORT_CRC_CFG(k) = 0;
    return crc;
}

unsigned eth10_finish(eth10_t *e, uint8_t *buf, unsigned len) {
    while (len < ETH10_MIN)
        buf[len++] = 0;
    uint32_t fcs = ~crc32(e, buf, len, ~0u);
    ports_on(e);
    for (unsigned i = 0; i < 4; i++) {
        buf[len++] = (uint8_t)fcs;
        fcs >>= 8;
    }
    return len;
}

/* Start the ports a (TD+) and b (TD-) and put preamble, SFD and the halfwords p..end-1 into their
 * FIFOs; returns the code of the halfword at `end` (the odd last byte, if there is one). A
 * function of its own, never inlined, so that its timing does not depend on the caller: it
 * needs LEAD to the first word, and the loop, all in registers, takes 19 instructions = 76
 * of the 96 cycles a word lasts. */
static __attribute__((noinline)) uint32_t send_words(volatile uint32_t *a, volatile uint32_t *b,
                                                     const u16a *p, const u16a *end, eth10_t *e) {
    uint32_t w = 0x66666666u;                       /* 0x55 0x55 */
    const uint32_t t = later(e->t_free, mt_now() + LEAD);
    P_START(a) = t;
    P_START(b) = t;
    for (unsigned i = 0; i < 3; i++) {
        P_TX(a) = w;
        P_TX(b) = ~w;
    }
    e->t_start = t;
    w = 0xA6666666u;                                /* 0x55 0xD5 */
    do {
        P_TX(a) = w;                                /* waits while the FIFO is full */
        P_TX(b) = ~w;
        w = manchester(*p++);
    } while (p <= end);
    return w;
}

int eth10_tx(eth10_t *e, const uint8_t *buf, unsigned total) {
    const unsigned kp = e->kp, kn = e->kn;
    mt_port_clear_flags(kp);
    mt_port_clear_flags(kn);
    const uint32_t w = send_words(&MT_PORT_CFG(kp), &MT_PORT_CFG(kn), (const u16a *)buf,
                                  (const u16a *)buf + total / 2, e);
    /* Four words (384 cycles) are now queued: time to work out the last one. */
    const uint32_t te = e->t_start + (total / 2 + 4) * e->period * 32u;
    uint32_t hi = TP_IDL, lo = 0, tail = te;
    if (total & 1u) {                               /* it starts with the last data byte */
        lo = ~w & 0xFFFFu;
        hi = (w & 0xFFFFu) | TP_IDL << 16;
        tail += 16u * e->period;
    }
    e->t_free = tail + e->gap;
    e->t_link = tail + e->link;
    /* The last word gets the exact cycle at which the words before it must end: if they end
     * later (the start was late, or a FIFO ran dry somewhere) the port sets LATE. START_AT
     * acts on the next word to start, so first let the FIFO drain (one word, 96 cycles, is
     * then still shifting). kn is always fed after kp: when it is empty, both are. */
    while (MT_PORT_STATUS(kn) & ST_TXFIFO)
        ;
    mt_port_start_at(kp, te);
    mt_port_start_at(kn, te);
    mt_port_put(kp, hi);
    mt_port_put(kn, lo);
    while (mt_port_busy(kn))
        ;
    if (!mt_port_late(kp) && !mt_port_late(kn))
        return ETH10_OK;
    e->t_free = mt_now() + e->gap;
    return ETH10_ERR_LATE;
}

int eth10_send(eth10_t *e, uint8_t *buf, unsigned len) {
    if (len < 14 || len > ETH10_MAX)
        return ETH10_ERR_LEN;
    return eth10_tx(e, buf, eth10_finish(e, buf, len));
}

/* One link pulse: TD+ high for two half-bits (100 ns), at t_link or as soon as possible. */
static void link_pulse(eth10_t *e) {
    const uint32_t t = later(e->t_link, mt_now() + LEAD);
    mt_port_start_at(e->kp, t);
    mt_port_put(e->kp, 3);
    while (mt_port_busy(e->kp))
        ;
    e->t_free = t + e->gap;
    e->t_link = t + e->link;
}

void eth10_idle(eth10_t *e, uint32_t until) {
    while ((int32_t)(until - e->t_link) > 0)
        link_pulse(e);
    mt_wait_until(until);
}

int eth10_poll(eth10_t *e) {
    const uint32_t late = mt_now() - e->t_link;     /* negative: not due yet */
    if ((int32_t)late < 0)
        return 0;
    link_pulse(e);
    return late > e->link / 2 ? ETH10_ERR_LATE : 1;
}

/* ------------------------------------------------------------------------------ receiver */

#define RX_PERIOD 6u             /* one sample per bit */
#define RX_LOCK (40u * 6u)       /* cycles from the edge we lock on to the first word */

void eth10_rx_init(eth10_t *e, unsigned ks, unsigned pin_rd) {
    e->ks = ks;
    e->pin_rd = pin_rd;
    MT_PORT_PERIOD(ks) = RX_PERIOD;                 /* unit of the watcher's timeout */
    mt_port_sniff_start(ks, pin_rd);
}

/* Receive words of 32 bits until the line goes quiet or the buffer is full; returns the end of
 * the data. Ports a and b take turns, a first at cycle t, each word started by START_AT, so the
 * grid can move by a cycle between two words in either direction. The loop has 48
 * instructions of time per word and needs at most 44. */
static __attribute__((noinline)) uint32_t *sample_words(volatile uint32_t *a, volatile uint32_t *b,
                                                        volatile uint32_t *s, uint32_t t,
                                                        uint32_t *p, const uint32_t *end) {
    int run = 0;
    P_START(a) = t;
    P_TX(a) = 0;
    t += 32 * RX_PERIOD;
    P_START(b) = t;
    P_TX(b) = 0;
    P_WAIT(s) = MT_WAIT_RISE | 3u << 16;
    for (;;) {
        *p++ = P_RX(a);
        /* Inside a frame there is a rising edge at least every 12 cycles (none in 18: it is
         * over), and the 4 edges we take out of the capture FIFO are replaced within 24. */
        if ((P_STATUS(s) & (MT_STATUS_TIMEOUT | 4u << 3)) != 4u << 3 || p == end)
            return p;
        P_WAIT(s) = MT_WAIT_RISE | 3u << 16;
        /* One captured edge per word, the newest. Bit i is sampled in cycle t + 6 i + 3, so
         * that its edges belong to cycles t + 2 (mod 3). x is twice the distance (the edge's
         * level bit is shifted out), folded to 0..15 with its remainder mod 3 kept (256, 16
         * and 4 are 1 mod 3): 0 = the edge is there, 2 = a cycle early, 1 = a cycle late. */
        (void)P_RX(s);
        (void)P_RX(s);
        (void)P_RX(s);
        uint32_t x = (t + 2 - P_RX(s)) << 1;
        x = (x >> 8) + (x & 255);
        x = (x >> 4) + (x & 15);
        x = (x >> 2) + (x & 3);
        run += (int)(0x49249249u >> (2 * x) & 3) - 1;       /* 2 - 1, 1 - 1 or 0 - 1 */
        /* Move the grid when the edges have said so twice more often one way. */
        t += 32 * RX_PERIOD;
        if (run == 2) {
            run = 0;
            t++;
        } else if (run == -2) {
            run = 0;
            t--;
        }
        P_START(a) = t;
        P_TX(a) = 0;
        volatile uint32_t *const c = a;
        a = b;
        b = c;
    }
}

/* The bit after the first two 1s in a row (the end of the SFD), 0 if there are none. */
static unsigned after_sfd(const uint32_t *w) {
    for (unsigned i = 1, prev = w[0] & 1u; i < 64; i++) {
        unsigned v = w[i / 32] >> i % 32 & 1u;
        if (v & prev)
            return i + 1;
        prev = v;
    }
    return 0;
}

/* Ports kp and kn as samplers (their pins stay low: GPIO_OUT). */
static void ports_rx(const eth10_t *e) {
    const uint32_t cfg = MT_CFG_PINS(MT_PIN_NONE, e->pin_rd, MT_PIN_NONE) | MT_CFG_LSB_FIRST;
    mt_port_setup(e->kp, cfg, RX_PERIOD, 32);
    mt_port_setup(e->kn, cfg, RX_PERIOD, 32);
}

int eth10_recv(eth10_t *e, uint8_t *buf, unsigned size, uint32_t until) {
    /* The first edge of a frame leaves 240 cycles = 60 instructions to start the sampling (the
     * preamble lasts 384): everything that can be ready is. */
    volatile uint32_t *const pa = &MT_PORT_CFG(e->kp), *const pb = &MT_PORT_CFG(e->kn),
                      *const ps = &MT_PORT_CFG(e->ks);
    uint32_t *const w = (uint32_t *)buf, *const last = w + size / 4;
    uint32_t lock;
    ports_rx(e);
    do {
        /* quiet line (inside a frame this never finds the capture FIFO empty) */
        while (P_STATUS(ps) & ST_RXFIFO)
            (void)P_RX(ps);
        for (;;) {
            const int link_first = (int32_t)(until - e->t_link) > 0;
            const uint32_t t = link_first ? e->t_link : until;
            while (!(P_STATUS(ps) & ST_RXFIFO) && !mt_reached(t))
                ;
            if (P_STATUS(ps) & ST_RXFIFO)
                break;
            ports_on(e);
            if (!link_first)
                return 0;
            link_pulse(e);
            ports_rx(e);
        }
        /* first edge; a frame has four more within 24 cycles, a link pulse has one */
        (void)P_RX(ps);
        mt_delay(24);
    } while ((P_STATUS(ps) & ST_RXFIFO) != 4u << 3);
    /* Lock on the third edge. The preamble has edges only in the middle of its bits; every bit is
     * sampled one cycle after the cycle that sees its middle: 17 to 33 ns after the edge. */
    (void)P_RX(ps);
    lock = P_RX(ps);
    uint32_t *const end = sample_words(pa, pb, ps, mt_sniff_time(lock, mt_now()) + RX_LOCK - 2, w,
                                       last);
    while (mt_port_busy(e->kp) || mt_port_busy(e->kn))
        ;
    const int late = mt_port_late(e->kp) || mt_port_late(e->kn);
    while (mt_port_rx_count(e->kp))
        (void)mt_port_get(e->kp);
    while (mt_port_rx_count(e->kn))
        (void)mt_port_get(e->kn);
    int r = ETH10_ERR_FCS;
    unsigned bit = after_sfd(w);
    const uint32_t *q = w + bit / 32;
    const unsigned n = (unsigned)(end - q) * 4;
    if (bit && n >= ETH10_MIN + 4) {
        bit %= 32;
        for (uint32_t *o = w; q < end; q++) {
            uint32_t v = q[0] >> bit;
            if (bit && q + 1 < end)
                v |= q[1] << (32 - bit);
            *o++ = v;
        }
        /* The frame ended within the last 12 bytes. Where exactly, its FCS tells: the CRC over
         * data and FCS is this constant. */
        unsigned len = n > ETH10_MIN + 4 + 12 ? n - 12 : ETH10_MIN + 4;
        uint32_t crc = crc32(e, buf, len, ~0u);
        while (crc != 0xDEBB20E3u && len < n)
            crc = crc32(e, buf + len++, 1, crc);
        if (crc == 0xDEBB20E3u)
            r = (int)len - 4;
    }
    ports_on(e);
    return late ? ETH10_ERR_LATE : r;
}

/* ---------------------------------------------------------------------------- UDP / IPv4 */

/* Ones' complement sum of n bytes (n may be odd), added to `sum`. Works on halfwords as they
 * are in memory: the result, stored the same way, is right in either byte order. */
static uint32_t sum16(const uint8_t *b, unsigned n, uint32_t sum) {
    for (; n > 1; n -= 2, b += 2)
        sum += *(const u16a *)b;
    return n ? sum + *b : sum;
}

static uint32_t fold(uint32_t sum) {
    while (sum >> 16)
        sum = (sum & 0xFFFFu) + (sum >> 16);
    return ~sum & 0xFFFFu;
}

static inline uint32_t be16(uint32_t v) { return (v >> 8 & 0xFFu) | (v & 0xFFu) << 8; }

unsigned eth10_udp(uint8_t *buf, const eth10_udp_t *u, unsigned n) {
    static uint16_t id;
    u16a *const h = (u16a *)buf;                    /* h[i]: bytes 2i, 2i + 1 of the frame */
    const uint8_t *const a = (const uint8_t *)u;    /* 12 bytes of MACs, 8 bytes of IPs */
    for (unsigned i = 0; i < 12; i++)
        buf[i] = a[i];
    h[6] = be16(0x0800);                            /* IPv4 */
    h[7] = be16(0x4500);                            /* version 4, 20-byte header */
    h[8] = be16(20 + 8 + n);
    h[9] = be16(id++);
    h[10] = be16(0x4000);                           /* do not fragment */
    h[11] = be16(64 << 8 | 17);                     /* TTL 64, UDP */
    h[12] = 0;
    for (unsigned i = 0; i < 8; i++)
        buf[26 + i] = a[12 + i];
    h[12] = fold(sum16(buf + 14, 20, 0));
    h[17] = be16(u->src_port);
    h[18] = be16(u->dst_port);
    h[19] = be16(8 + n);
    h[20] = 0;
    /* UDP checksum: pseudo header (addresses, protocol, UDP length), UDP header, payload */
    uint32_t c = fold(sum16(buf + 26, 16 + n, be16(17) + h[19]));
    h[20] = c ? c : 0xFFFFu;
    return ETH10_UDP_DATA + n;
}
