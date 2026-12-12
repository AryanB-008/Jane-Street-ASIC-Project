/* SWD host on a timed port. Overview in include/swd.h. */
#include "swd.h"

#define DRIVE   1u
#define RELEASE 0u

/* n (1..32) SWCLK cycles, SWDIO driven from `out` (DRIVE) or released (RELEASE: open-drain
 * port sending ones); returns the n bits sampled. Direction and WIDTH change only while the
 * port is idle, i.e. while SWCLK is stopped low. */
static uint32_t bits(swd_t *s, unsigned drive, uint32_t out, unsigned n) {
    unsigned k = s->port;
    if (drive != s->drive || n != s->width) {
        while (mt_port_busy(k))
            ;
        if (drive != s->drive) {
            MT_PORT_CFG(k) = s->cfg | (drive ? 0u : MT_CFG_OPEN_DRAIN) | 1u << 31;
            s->drive = drive;
        }
        if (n != s->width) {
            MT_PORT_WIDTH(k) = n;
            s->width = n;
        }
    }
    mt_port_put(k, drive ? out : ~0u);
    return mt_port_get(k);
}

static unsigned parity(uint32_t x) {
    x ^= x >> 16;
    x ^= x >> 8;
    x ^= x >> 4;
    x ^= x >> 2;
    x ^= x >> 1;
    return x & 1u;
}

void swd_init(swd_t *s, unsigned port, unsigned swclk_pin, unsigned swdio_pin,
              uint32_t period) {
    s->port = port;
    s->cfg = MT_CFG_PINS(swdio_pin, swdio_pin, swclk_pin) | MT_CFG_LSB_FIRST |
             MT_CFG_IDLE_HIGH | MT_CFG_CLK_OUT;
    s->width = 8;
    s->drive = DRIVE;
    s->retries = 16;
    s->waits = 0;
    s->last_ack = 0;
    mt_port_setup(port, s->cfg, period, 8);
}

static void idle(swd_t *s) { bits(s, DRIVE, 0, 8); }

void swd_line_reset(swd_t *s) {
    bits(s, DRIVE, ~0u, 32);
    bits(s, DRIVE, ~0u, 32);
    idle(s);
}

void swd_jtag_to_swd(swd_t *s) {
    bits(s, DRIVE, ~0u, 32);
    bits(s, DRIVE, ~0u, 32);
    bits(s, DRIVE, 0xE79Eu, 16);
    swd_line_reset(s);
}

static int xfer(swd_t *s, unsigned ap, unsigned addr, unsigned rnw, uint32_t *data) {
    unsigned a = (ap & 1u) | (rnw & 1u) << 1 | ((addr >> 2) & 3u) << 2;   /* APnDP RnW A2 A3 */
    uint32_t req = 1u | a << 1 | parity(a) << 5 | 1u << 7;                /* start .. park */
    for (unsigned tries = 0;; tries++) {
        bits(s, DRIVE, req, 8);
        unsigned ack = (bits(s, RELEASE, 0, 4) >> 1) & 7u;   /* turnaround, ACK[0..2] */
        s->last_ack = ack;
        if (ack == 1u) {
            if (rnw) {
                uint32_t d = bits(s, RELEASE, 0, 32);
                uint32_t p = bits(s, RELEASE, 0, 2) & 1u;    /* parity, turnaround */
                idle(s);
                if (p != parity(d))
                    return SWD_ERR_PARITY;
                *data = d;
            } else {
                bits(s, RELEASE, 0, 1);                       /* turnaround */
                bits(s, DRIVE, *data, 32);
                bits(s, DRIVE, parity(*data), 9);             /* parity, 8 idle cycles */
            }
            return SWD_OK;
        }
        bits(s, RELEASE, 0, 1);                               /* turnaround */
        idle(s);
        if (ack == 2u) {
            s->waits++;
            if (tries < s->retries)
                continue;
            return SWD_ERR_WAIT;
        }
        return ack == 4u ? SWD_ERR_FAULT : SWD_ERR_NOACK;
    }
}

int swd_read(swd_t *s, unsigned ap, unsigned addr, uint32_t *value) {
    return xfer(s, ap, addr, 1, value);
}

int swd_write(swd_t *s, unsigned ap, unsigned addr, uint32_t value) {
    return xfer(s, ap, addr, 0, &value);
}
