/* PS/2 host on two timed ports. Overview and timing in include/ps2.h. */
#include "ps2.h"

#define LEAD 200u            /* cycles between reading NOW and the first scheduled edge */
#define UNIT 6000u           /* WAIT timeout unit on the clock port: 100 us at 60 MHz */

void ps2_init(ps2_t *p, unsigned kc, unsigned kd, unsigned clk_pin, unsigned data_pin) {
    const uint32_t od = MT_CFG_IDLE_HIGH | MT_CFG_OPEN_DRAIN;
    p->kc = kc;
    p->kd = kd;
    p->clk_pin = clk_pin;
    p->data_pin = data_pin;
    p->inhibit = 6600;
    p->rts = 600;
    p->hold = 300;
    p->t_first = p->t_last = 0;
    mt_port_setup(kc, MT_CFG_PINS(clk_pin, clk_pin, MT_PIN_NONE) | od, UNIT, 1);
    mt_port_setup(kd, MT_CFG_PINS(data_pin, data_pin, MT_PIN_NONE) | od, UNIT, 1);
}

static inline unsigned data(const ps2_t *p) { return (MT_GPIO_IN >> p->data_pin) & 1u; }

/* Wait for a falling CLK edge (timeout in 100 us units, 0 = none). 0 and its exact cycle in
 * *t, or -1 on timeout. */
static inline int fall(const ps2_t *p, unsigned timeout, uint32_t *t) {
    MT_PORT_WAIT(p->kc) = MT_WAIT_FALL | timeout << 16;
    *t = MT_PORT_EVENT(p->kc);
    return (MT_PORT_STATUS(p->kc) & MT_STATUS_TIMEOUT) ? -1 : 0;
}

static unsigned odd_parity(unsigned v) {
    v ^= v >> 4;
    v ^= v >> 2;
    v ^= v >> 1;
    return (v & 1u) ^ 1u;
}

int ps2_read(ps2_t *p, unsigned timeout_100us) {
    uint32_t e;
    if (fall(p, timeout_100us, &e))
        return PS2_TIMEOUT;
    p->t_first = e;
    unsigned w = data(p);                        /* start bit */
    for (unsigned i = 1; i < 11; i++) {
        if (fall(p, 3, &e))
            return PS2_TIMEOUT;
        w |= data(p) << i;
    }
    p->t_last = e;
    if ((w & 1u) || !(w >> 10))
        return PS2_ERR_FRAME;
    unsigned b = (w >> 1) & 0xFFu;
    if (((w >> 9) & 1u) != odd_parity(b))
        return PS2_ERR_PARITY;
    return (int)b;
}

static void out_at(unsigned k, unsigned level, uint32_t t) {
    MT_PORT_OUT_VAL(k) = level;
    MT_PORT_OUT_AT(k) = t;
}

void ps2_inhibit(ps2_t *p) { out_at(p->kc, 0, mt_now() + LEAD); }
void ps2_release(ps2_t *p) { out_at(p->kc, 1, mt_now() + LEAD); }

static int late(const ps2_t *p) {
    uint32_t s = MT_PORT_STATUS(p->kc) | MT_PORT_STATUS(p->kd);
    mt_port_clear_flags(p->kc);
    mt_port_clear_flags(p->kd);
    return (s & MT_STATUS_LATE) != 0;
}

int ps2_write(ps2_t *p, uint8_t b) {
    unsigned kc = p->kc, kd = p->kd;
    uint32_t bits = b | odd_parity(b) << 8 | 1u << 9, e;
    (void)late(p);
    /* never cut into a device clock pulse (e.g. right after reading a byte, the 11th clock
     * may still be low): wait until CLK is high */
    MT_PORT_WAIT(kc) = MT_WAIT_HIGH | 3u << 16;
    (void)MT_PORT_EVENT(kc);
    uint32_t t0 = mt_now() + LEAD, t_rel = t0 + p->inhibit + p->rts;
    out_at(kc, 0, t0);                           /* inhibit: CLK low >= 100 us */
    out_at(kd, 0, t0 + p->inhibit);              /* request to send (start bit) */
    out_at(kc, 1, t_rel);                        /* release CLK */
    mt_wait_until(t_rel);                        /* our own CLK edges are past */
    int r = PS2_OK;
    for (unsigned i = 0; i < 10; i++) {          /* 8 data, parity, stop (release) */
        /* the device has 15 ms to start clocking, then 300 us per bit */
        if (fall(p, i ? 3u : 150u, &e)) {
            r = PS2_TIMEOUT;
            break;
        }
        if (i == 0)
            p->t_first = e;
        out_at(kd, (bits >> i) & 1u, e + p->hold);
    }
    if (r == PS2_OK) {
        if (fall(p, 3, &e))                      /* 11th clock: the device's ACK */
            r = PS2_TIMEOUT;
        else if (data(p))
            r = PS2_ERR_NOACK;
        p->t_last = e;
    }
    if (r != PS2_OK) {                           /* give the lines back */
        out_at(kd, 1, mt_now() + LEAD);
        return r;
    }
    /* the device releases CLK and DATA after the ACK clock */
    MT_PORT_WAIT(kc) = MT_WAIT_HIGH | 3u << 16;
    (void)MT_PORT_EVENT(kc);
    MT_PORT_WAIT(kd) = MT_WAIT_HIGH | 3u << 16;
    (void)MT_PORT_EVENT(kd);
    if (late(p))
        return PS2_ERR_LATE;
    return PS2_OK;
}

int ps2_command(ps2_t *p, uint8_t cmd, unsigned timeout_100us) {
    for (unsigned tries = 0; tries < 4; tries++) {
        int r = ps2_write(p, cmd);
        if (r < 0)
            return r;
        int a = ps2_read(p, timeout_100us);
        if (a != 0xFE)
            return a;                            /* 0xFE: the device asks us to resend */
    }
    return PS2_ERR_RESP;
}
