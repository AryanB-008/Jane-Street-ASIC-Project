/* I2C controller on two timed ports. Overview in include/i2c.h.
 *
 * Timeline of one byte that starts at cycle t (SCL is already low, held by the SCL port's
 * rest level), P = SCL period, Q = P/sub, d = sda_delay:
 *
 *   SCL port : shifts 9 clocks from t: each is `low` sub-bits 0 then the rest 1, so SCL falls
 *              at t + i*P and rises at t + i*P + low*Q. After the 9th clock its rest level (0)
 *              pulls SCL low again at t + 9P: that is the falling edge that ends the ACK bit.
 *   SDA port : START_AT t + d, shifts 9 bits (8 data MSB first, then the ACK bit) with
 *              period P, so bit i is on SDA from t + i*P + d, inside the SCL low phase:
 *                hold time  (SCL fall -> SDA change) = d
 *                setup time (SDA change -> SCL rise) = low*Q - d
 *              The port samples SDA at t + i*P + d + P/2, the middle of the SCL high phase
 *              (presets keep that point inside [low*Q, P) with margin for the input
 *              synchronizer). The 9th sample is the ACK (0) or NACK (1).
 *   Both ports are started with START_AT, so their relative phase is exact to the cycle no
 *   matter when the CPU queued the words (the CPU only has to be early; a late CPU is
 *   reported by the LATE flag and the call fails with I2C_ERR_LATE).
 *
 * Bus conditions, from OUT_AT (the pin rests at a level from an exact cycle on), tc = t_cond:
 *   START       : SDA 0 at t0 (SCL high), SCL 0 at t0 + tc.          (tHD;STA = tc)
 *   repeated S  : SCL 1 at ts (SDA released), SDA 0 at ts + tc, SCL 0 at ts + 2tc.
 *                                                                  (tSU;STA = tHD;STA = tc)
 *   STOP        : SDA 0 at ts (SCL low), SCL 1 at ts + tc, SDA 1 at ts + 2tc; the next START
 *                 is not before ts + 3tc.                          (tSU;STO = tBUF = tc)
 * Between bytes SCL is held low and SDA is released; a slow CPU only makes SCL low longer,
 * which I2C allows (only minimum low times exist).
 *
 * Reading back: the SCL port also samples SCL in the middle of every sub-bit; anything but the
 * pattern it sent means someone else held SCL low (clock stretching, which these ports cannot
 * follow mid-byte, or a stuck bus) -> I2C_ERR_BUS. A written byte that reads back different
 * on SDA means another driver (lost arbitration / stuck SDA) -> I2C_ERR_BUS.
 */
#include "metronome.h"
#include "i2c.h"

/* Cycles between reading NOW and the first scheduled event: enough for the stores that
 * schedule it (one instruction every 4 cycles per thread; frame() needs ~120). */
#define LEAD 160u

/* OUT_AT as two plain stores, always inlined: consecutive bus-condition edges are only
 * t_cond cycles apart, so the stores scheduling them must follow each other quickly. */
static inline __attribute__((always_inline)) void out_at(unsigned k, unsigned level,
                                                         uint32_t t) {
    MT_PORT_OUT_VAL(k) = level;
    MT_PORT_OUT_AT(k) = t;
}

static inline uint32_t later(uint32_t a, uint32_t b) { return (int32_t)(a - b) >= 0 ? a : b; }

void i2c_apply(i2c_t *b) {
    const uint32_t od = MT_CFG_IDLE_HIGH | MT_CFG_OPEN_DRAIN;
    mt_port_setup(b->port_scl, MT_CFG_PINS(b->scl_pin, b->scl_pin, MT_PIN_NONE) | od, b->q,
                  3 * b->sub);
    mt_port_setup(b->port_sda, MT_CFG_PINS(b->sda_pin, b->sda_pin, MT_PIN_NONE) | od,
                  b->period, 9);
    uint32_t clk = (1u << (b->sub - b->low)) - 1u, w = 0;   /* `low` zeros, then ones */
    for (unsigned i = 0; i < 3; i++)
        w = (w << b->sub) | clk;
    b->scl_word = w;
    b->byte_len = (b->period << 3) + b->period;
    b->t = b->sda_free = b->bus_free = mt_now();
    b->sda_held = b->in_xfer = 0;
}

void i2c_init(i2c_t *b, unsigned port_scl, unsigned port_sda, unsigned scl_pin,
              unsigned sda_pin, enum i2c_speed speed) {
    b->port_scl = port_scl;
    b->port_sda = port_sda;
    b->scl_pin = scl_pin;
    b->sda_pin = sda_pin;
    if (speed == I2C_100K) {
        /* 600 cycles = 10 us: low 5.0 us (>= 4.7), high 5.0 us (>= 4.0); SDA moves 2.5 us
         * after SCL falls (valid time <= 3.45 us) and 2.5 us before it rises (>= 250 ns);
         * START/STOP setup/hold and bus free 5.0 us (>= 4.7 / 4.0). */
        b->period = 600; b->sub = 2; b->q = 300; b->low = 1; b->sda_delay = 150; b->t_cond = 300;
    } else if (speed == I2C_400K) {
        /* 150 cycles = 2.5 us: low 100 = 1.67 us (>= 1.3), high 50 = 0.83 us (>= 0.6);
         * SDA moves 0.83 us after SCL falls (valid time <= 0.9 us), 0.83 us before it rises
         * (>= 100 ns); START/STOP setup/hold and bus free 1.67 us (>= 0.6 / 1.3). */
        b->period = 150; b->sub = 3; b->q = 50; b->low = 2; b->sda_delay = 50; b->t_cond = 100;
    } else {
        /* simulation: same shape as 400 kHz, 48 cycles per SCL period (1.25 MHz) */
        b->period = 48; b->sub = 3; b->q = 16; b->low = 2; b->sda_delay = 16; b->t_cond = 32;
    }
    i2c_apply(b);
}

/* Late flags of both ports: read and clear. */
static int late(i2c_t *b) {
    uint32_t s = mt_port_status(b->port_scl) | mt_port_status(b->port_sda);
    if (s & MT_STATUS_LATE) {
        mt_port_clear_flags(b->port_scl);
        mt_port_clear_flags(b->port_sda);
        return 1;
    }
    return 0;
}

/* One 9-bit frame on the bus. tx9: SDA levels, MSB first (8 data bits, then the ACK bit).
 * Returns the 9 sampled SDA bits, or < 0 on error. */
static int frame(i2c_t *b, uint32_t tx9) {
    unsigned a = b->port_scl, s = b->port_sda;
    uint32_t w = b->scl_word;
    uint32_t t = later(b->t, mt_now() + LEAD);
    mt_port_start_at(a, t);
    mt_port_put(a, w);
    mt_port_put(a, w);
    mt_port_put(a, w);
    mt_port_start_at(s, t + b->sda_delay);
    mt_port_put(s, tx9);
    if (b->sda_held) {             /* after (repeated) START the SDA rest level is 0 */
        out_at(s, 1, t + (b->period << 2));
        b->sda_held = 0;
    }
    uint32_t rx = mt_port_get(s);
    uint32_t c0 = mt_port_get(a), c1 = mt_port_get(a), c2 = mt_port_get(a);
    b->t = t + b->byte_len;
    b->sda_free = b->t + b->sda_delay;
    if (late(b))
        return I2C_ERR_LATE;
    if (c0 != w || c1 != w || c2 != w)
        return I2C_ERR_BUS;
    return (int)(rx & 0x1FFu);
}

int i2c_write_byte(i2c_t *b, uint8_t v) {
    int rx = frame(b, ((uint32_t)v << 1) | 1u);   /* ACK bit released for the slave */
    if (rx < 0)
        return rx;
    if (((unsigned)rx >> 1) != v)
        return I2C_ERR_BUS;
    return rx & 1;
}

int i2c_read_byte(i2c_t *b, int ack) {
    int rx = frame(b, 0x1FEu | (ack ? 0u : 1u));   /* data released, then our ACK/NACK */
    if (rx < 0)
        return rx;
    return (rx >> 1) & 0xFF;
}

int i2c_start(i2c_t *b) {
    unsigned a = b->port_scl, s = b->port_sda;
    uint32_t tc = b->t_cond;
    if (b->in_xfer) {                                  /* repeated START */
        uint32_t ts = later(later(b->t, b->sda_free), mt_now() + LEAD);
        out_at(a, 1, ts);                      /* SCL released, SDA is released */
        out_at(s, 0, ts + tc);                 /* SDA falls while SCL is high */
        out_at(a, 0, ts + 2 * tc);
        b->t = ts + 2 * tc;
    } else {
        if (!mt_reached(b->bus_free - LEAD))
            mt_wait_until(b->bus_free - LEAD);
        uint32_t in = mt_gpio_read();
        if (!((in >> b->scl_pin) & 1u) || !((in >> b->sda_pin) & 1u))
            return I2C_ERR_BUS;                        /* someone holds the bus */
        uint32_t t0 = later(b->bus_free, mt_now() + LEAD);
        out_at(s, 0, t0);                      /* SDA falls while SCL is high */
        out_at(a, 0, t0 + tc);
        b->t = t0 + tc;
        b->in_xfer = 1;
    }
    b->sda_held = 1;
    return I2C_OK;
}

int i2c_stop(i2c_t *b) {
    unsigned a = b->port_scl, s = b->port_sda;
    uint32_t tc = b->t_cond;
    uint32_t ts = later(later(b->t, b->sda_free), mt_now() + LEAD);
    out_at(s, 0, ts);                          /* SDA low while SCL is low */
    out_at(a, 1, ts + tc);                     /* SCL released */
    out_at(s, 1, ts + 2 * tc);                 /* SDA rises while SCL is high */
    b->bus_free = ts + 3 * tc;
    b->in_xfer = b->sda_held = 0;
    mt_wait_until(ts + 2 * tc + 8);                    /* + input synchronizer */
    if (late(b))
        return I2C_ERR_LATE;
    uint32_t in = mt_gpio_read();
    if (!((in >> b->scl_pin) & 1u) || !((in >> b->sda_pin) & 1u))
        return I2C_ERR_BUS;
    return I2C_OK;
}

static int end(i2c_t *b, int r) {
    int s = i2c_stop(b);
    return r ? r : s;
}

static int addr_byte(i2c_t *b, unsigned addr, unsigned rd) {
    int r = i2c_start(b);
    if (r)
        return r;
    r = i2c_write_byte(b, (uint8_t)(addr << 1 | rd));
    return r == 1 ? I2C_NACK_ADDR : r;
}

static int write_bytes(i2c_t *b, const uint8_t *data, unsigned n) {
    for (unsigned i = 0; i < n; i++) {
        int r = i2c_write_byte(b, data[i]);
        if (r)
            return r == 1 ? I2C_NACK_DATA : r;
    }
    return I2C_OK;
}

static int read_bytes(i2c_t *b, uint8_t *data, unsigned n) {
    for (unsigned i = 0; i < n; i++) {
        int v = i2c_read_byte(b, i + 1 < n);
        if (v < 0)
            return v;
        data[i] = (uint8_t)v;
    }
    return I2C_OK;
}

/* Every whole transfer: START, address (read if rd), nw bytes written, then (if r is given and
 * the address was a write) repeated START + address read, nr bytes read, STOP. One body for
 * the three calls keeps the code small (IMEM is 4 KB). */
static int xfer(i2c_t *b, unsigned addr, unsigned rd, const uint8_t *w, unsigned nw,
                uint8_t *r, unsigned nr) {
    int e = addr_byte(b, addr, rd);
    if (e == I2C_ERR_BUS && !b->in_xfer)
        return e;
    if (!e)
        e = write_bytes(b, w, nw);
    if (!e && r && !rd)
        e = addr_byte(b, addr, 1);       /* in a transfer: repeated START */
    if (!e)
        e = read_bytes(b, r, nr);
    return end(b, e);
}

int i2c_write(i2c_t *b, unsigned addr, const uint8_t *data, unsigned n) {
    return xfer(b, addr, 0, data, n, 0, 0);
}

int i2c_read(i2c_t *b, unsigned addr, uint8_t *data, unsigned n) {
    return xfer(b, addr, 1, 0, 0, data, n);
}

int i2c_write_read(i2c_t *b, unsigned addr, const uint8_t *w, unsigned nw, uint8_t *r,
                   unsigned nr) {
    return xfer(b, addr, 0, w, nw, r, nr);
}
