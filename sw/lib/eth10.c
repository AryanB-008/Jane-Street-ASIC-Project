/* 10BASE-T transmitter on two timed ports. Overview and timing in include/eth10.h. */
#include "eth10.h"

/* Cycles between reading NOW and a scheduled start: room for the stores that set it up. */
#define LEAD 140u
#define TP_IDL 0x3Fu             /* end-of-frame mark: 6 half-bits high */
#define ST_FIFO 0x7u             /* STATUS: words in the TX FIFO */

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

unsigned eth10_finish(eth10_t *e, uint8_t *buf, unsigned len) {
    const unsigned k = e->kn;
    while (len < ETH10_MIN)
        buf[len++] = 0;
    /* CRC-32 of the frame: port kn shifts it, on no pin, into its CRC unit */
    mt_port_setup(k, MT_CFG_PINS(MT_PIN_NONE, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST, 2, 16);
    MT_PORT_CRC_CFG(k) = 31u | 1u << 5 | 1u << 7;    /* 32 bits, reflected, fed by TX bits */
    MT_PORT_CRC_POLY(k) = 0xEDB88320u;
    MT_PORT_CRC_VALUE(k) = ~0u;
    unsigned i = 0;
    for (; i + 1 < len; i += 2)
        mt_port_put(k, *(const u16a *)(buf + i));
    while (mt_port_busy(k))
        ;
    if (i < len) {
        MT_PORT_WIDTH(k) = 8;
        mt_port_put(k, buf[i]);
        while (mt_port_busy(k))
            ;
    }
    uint32_t fcs = ~mt_crc_value(k);
    MT_PORT_CRC_CFG(k) = 0;
    ports_on(e);
    for (i = 0; i < 4; i++) {
        buf[len++] = (uint8_t)fcs;
        fcs >>= 8;
    }
    return len;
}

/* Preamble, SFD and the halfwords p..end-1 into both FIFOs; returns the code of the halfword at
 * `end` (the odd last byte, if there is one). A function of its own, never inlined, so that
 * its loop keeps everything in registers whatever the caller does: 19 instructions = 76 of
 * the 96 cycles a word lasts. */
static __attribute__((noinline)) uint32_t send_words(volatile uint32_t *tp, volatile uint32_t *tn,
                                                     const u16a *p, const u16a *end) {
    uint32_t w = 0x66666666u;                       /* 0x55 0x55 */
    for (unsigned i = 0; i < 3; i++) {
        *tp = w;
        *tn = ~w;
    }
    w = 0xA6666666u;                                /* 0x55 0xD5 */
    do {
        *tp = w;                                    /* waits while the FIFO is full */
        *tn = ~w;
        w = manchester(*p++);
    } while (p <= end);
    return w;
}

int eth10_tx(eth10_t *e, const uint8_t *buf, unsigned total) {
    const unsigned kp = e->kp, kn = e->kn;
    mt_port_clear_flags(kp);
    mt_port_clear_flags(kn);
    const uint32_t t = later(e->t_free, mt_now() + LEAD);
    mt_port_start_at(kp, t);
    mt_port_start_at(kn, t);
    uint32_t w = send_words(&MT_PORT_TX(kp), &MT_PORT_TX(kn), (const u16a *)buf,
                            (const u16a *)buf + total / 2);
    /* Four words (384 cycles) are now queued: time to work out the last one. */
    uint32_t hi = TP_IDL, lo = 0, te = t + (total / 2 + 4) * e->period * 32u, tail = te;
    if (total & 1u) {                               /* it starts with the last data byte */
        lo = ~w & 0xFFFFu;
        hi = (w & 0xFFFFu) | TP_IDL << 16;
        tail += 16u * e->period;
    }
    e->t_start = t;
    e->t_free = tail + e->gap;
    e->t_link = tail + e->link;
    /* The last word gets the exact cycle at which the words before it must end: if they end
     * later (the start was late, or a FIFO ran dry somewhere) the port sets LATE. START_AT
     * acts on the next word to start, so first let the FIFO drain (one word, 96 cycles, is
     * then still shifting). kn is always fed after kp: when it is empty, both are. */
    while (MT_PORT_STATUS(kn) & ST_FIFO)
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
