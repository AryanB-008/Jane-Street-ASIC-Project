/* 1-Wire bus master on one timed port. Overview and timing in include/onewire.h. */
#include "onewire.h"

/* Cycles between reading NOW and the first scheduled event (room for the stores). */
#define LEAD 160u

#define SUB_READ   2u        /* sub-bit sampled as a read slot's data (12.5 us) */
#define SUB_LAST  13u        /* last sub-bit: line must be released (high) by then */
#define WORD_1   0x3FFEu     /* write 1 / read: sub-bit 0 low, 1..13 released */
#define WORD_0   0x2000u     /* write 0: sub-bits 0..12 low, 13 released */

static inline uint32_t later(uint32_t a, uint32_t b) { return (int32_t)(a - b) >= 0 ? a : b; }

static inline uint32_t line(const ow_t *b) { return (mt_gpio_read() >> b->pin) & 1u; }

void ow_apply(ow_t *b) {
    /* open-drain, rests released (high), LSB first, in pin = out pin, 14 sub-bits a slot */
    mt_port_setup(b->port, MT_CFG_PINS(b->pin, b->pin, MT_PIN_NONE) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH | MT_CFG_OPEN_DRAIN, b->q, 14);
    b->t = mt_now();
    b->t_release = b->t_pd_fall = b->t_pd_rise = 0;
}

void ow_init(ow_t *b, unsigned port, unsigned pin) {
    b->port = port;
    b->pin = pin;
    b->q = 300;              /* 5 us */
    b->t_rstl = 30000;       /* 500 us */
    b->t_rsth = 30000;       /* 500 us */
    b->t_pd_arm = 300;       /* 5 us */
    b->pd_window = 13;       /* 65 us: presence must start by 70 us after the release */
    b->pd_max = 60;          /* 300 us (spec: presence low 60..240 us) */
    ow_apply(b);
}

static int late(const ow_t *b) { return (mt_port_status(b->port) & MT_STATUS_LATE) != 0; }

int ow_reset(ow_t *b) {
    unsigned k = b->port;
    if (!mt_reached(b->t - LEAD))
        mt_wait_until(b->t - LEAD);
    if (!line(b))
        return OW_ERR_BUS;                    /* someone holds the line low */
    uint32_t t0 = later(b->t, mt_now() + LEAD);
    mt_port_clear_flags(k);
    uint32_t rel = t0 + b->t_rstl;
    MT_PORT_OUT_VAL(k) = 0;                   /* pull low at t0 ... */
    MT_PORT_OUT_AT(k) = t0;
    MT_PORT_OUT_VAL(k) = 1;                   /* ... release at rel (this store waits for t0) */
    MT_PORT_OUT_AT(k) = rel;
    b->t_release = rel;
    b->t = rel + b->t_rsth;
    b->t_pd_fall = b->t_pd_rise = 0;
    mt_wait_until(rel + b->t_pd_arm);
    if (late(b))
        return OW_ERR_LATE;
    if (!line(b))
        return OW_ERR_BUS;                    /* not released: short to ground */
    MT_PORT_WAIT(k) = MT_WAIT_LOW | b->pd_window << 16;
    uint32_t e = MT_PORT_EVENT(k);
    if (mt_port_timed_out(k))
        return OW_NO_DEVICE;
    b->t_pd_fall = e;
    MT_PORT_WAIT(k) = MT_WAIT_HIGH | b->pd_max << 16;
    e = MT_PORT_EVENT(k);
    if (mt_port_timed_out(k))
        return OW_ERR_BUS;                    /* held low far too long */
    b->t_pd_rise = e;
    return OW_OK;
}

int32_t ow_slots(ow_t *b, uint32_t bits, unsigned n) {
    unsigned k = b->port;
    uint32_t slot = (b->q << 4) - (b->q << 1);       /* 14 q, without a multiply */
    uint32_t t = later(b->t, mt_now() + LEAD);
    mt_port_clear_flags(k);
    mt_port_start_at(k, t);
    mt_port_put(k, (bits & 1u) ? WORD_1 : WORD_0);
    uint32_t got = 0, bad = 0;
    for (unsigned i = 0; i < n; i++) {
        if (i + 1 < n)                               /* keep one slot queued: no gaps */
            mt_port_put(k, ((bits >> (i + 1)) & 1u) ? WORD_1 : WORD_0);
        uint32_t r = mt_port_get(k);                 /* this slot's 14 samples */
        got |= ((r >> SUB_READ) & 1u) << i;
        bad |= ~r >> SUB_LAST;
        t += slot;
    }
    b->t = t;
    if (late(b))
        return OW_ERR_LATE;
    if (bad & 1u)
        return OW_ERR_BUS;
    return (int32_t)got;
}

int ow_write_byte(ow_t *b, unsigned v) {
    int32_t r = ow_slots(b, v & 0xFFu, 8);
    if (r < 0)
        return (int)r;
    return (uint32_t)r == (v & 0xFFu) ? OW_OK : OW_ERR_BUS;   /* read back what we wrote */
}

int ow_read_byte(ow_t *b) { return (int)ow_slots(b, 0xFFu, 8); }

int ow_read_bit(ow_t *b) { return (int)ow_slots(b, 1u, 1); }

int ow_read(ow_t *b, uint8_t *buf, unsigned n) {
    for (unsigned i = 0; i < n; i++) {
        int v = ow_read_byte(b);
        if (v < 0)
            return v;
        buf[i] = (uint8_t)v;
    }
    return OW_OK;
}

int ow_write(ow_t *b, const uint8_t *buf, unsigned n) {
    for (unsigned i = 0; i < n; i++) {
        int r = ow_write_byte(b, buf[i]);
        if (r)
            return r;
    }
    return OW_OK;
}

int ow_read_rom(ow_t *b, uint8_t rom[8]) {
    int r = ow_reset(b);
    if (!r)
        r = ow_write_byte(b, OW_READ_ROM);
    if (!r)
        r = ow_read(b, rom, 8);
    if (!r && ow_crc8(rom, 7) != rom[7])
        r = OW_ERR_CRC;
    return r;
}

int ow_select(ow_t *b, const uint8_t *rom) {
    int r = ow_reset(b);
    if (r)
        return r;
    if (!rom)
        return ow_write_byte(b, OW_SKIP_ROM);
    r = ow_write_byte(b, OW_MATCH_ROM);
    return r ? r : ow_write(b, rom, 8);
}

uint8_t ow_crc8(const uint8_t *buf, unsigned n) {
    unsigned crc = 0;
    for (unsigned i = 0; i < n; i++) {
        crc ^= buf[i];
        for (unsigned j = 0; j < 8; j++)
            crc = (crc & 1u) ? (crc >> 1) ^ 0x8Cu : crc >> 1;   /* 0x31 reflected */
    }
    return (uint8_t)crc;
}

uint8_t ow_crc8_hw(unsigned port, const uint8_t *buf, unsigned n) {
    /* no pins: the port shifts each byte LSB first and its CRC unit eats the bits */
    mt_port_setup(port, MT_CFG_PINS(MT_PIN_NONE, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST,
                  2, 8);
    mt_crc_config(port, 8, 0x31, 1, 1, 0);
    for (unsigned i = 0; i < n; i++)
        mt_port_put(port, buf[i]);
    while (mt_port_busy(port))
        ;
    uint8_t c = (uint8_t)mt_crc_value(port);
    mt_port_disable(port);
    return c;
}
