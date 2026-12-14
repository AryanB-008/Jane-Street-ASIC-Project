/* NEC infrared remote: transmit and receive. Overview and timing in include/nec_ir.h. */
#include "nec_ir.h"

/* Cycles between reading NOW and the first burst. */
#define LEAD 400u

/* ------------------------------------------------------------------------------------ TX */

void nec_tx_init(nec_tx_t *x, unsigned port, unsigned pin, uint32_t unit, uint32_t pc) {
    x->port = port;
    x->pin = pin;
    x->unit = unit;
    x->pc = pc;
    uint32_t per = 3u * pc;
    x->n_bit = unit / per;
    x->n_lead = (unit << 4) / per;
    mt_port_setup(port, MT_CFG_PINS(pin, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST, pc, 3);
    x->next_free = mt_now();
    x->frame_start = x->next_free - 192u * unit;
}

void nec_tx_flush(nec_tx_t *x) {
    while (mt_port_busy(x->port))
        ;
}

/* n carrier periods from cycle t. The START_AT must only be armed once the previous burst's
 * words have all left the FIFO (an armed START_AT holds back any queued word). */
static void burst(nec_tx_t *x, uint32_t t, unsigned n) {
    unsigned k = x->port;
    while (MT_PORT_STATUS(k) & 7u)               /* TX FIFO level */
        ;
    MT_PORT_START_AT(k) = t;
    do
        MT_PORT_TX(k) = 1u;                      /* on Pc, off 2 Pc (blocks while full) */
    while (--n);
}

static int late(nec_tx_t *x) {
    if (mt_port_late(x->port)) {
        mt_port_clear_flags(x->port);
        return NEC_ERR_LATE;
    }
    return NEC_OK;
}

/* leader at t0, then `space` units of space */
static uint32_t leader(nec_tx_t *x, unsigned space) {
    uint32_t t0 = mt_now() + LEAD, earliest = x->frame_start + 192u * x->unit;
    if ((int32_t)(earliest - t0) > 0)
        t0 = earliest;
    if ((int32_t)(x->next_free - t0) > 0)
        t0 = x->next_free;
    x->frame_start = t0;
    burst(x, t0, x->n_lead);
    return t0 + (16u + space) * x->unit;
}

int nec_send_raw(nec_tx_t *x, uint32_t bits) {
    uint32_t u = x->unit, t = leader(x, 8);
    for (unsigned i = 0; i < 32; i++) {
        burst(x, t, x->n_bit);
        t += ((bits >> i) & 1u) ? 4u * u : 2u * u;
    }
    burst(x, t, x->n_bit);                       /* final burst */
    x->next_free = t + u;
    return late(x);
}

int nec_send(nec_tx_t *x, unsigned addr, unsigned cmd) {
    uint32_t a = addr > 0xFFu ? (addr & 0xFFFFu) : ((addr & 0xFFu) | (~addr & 0xFFu) << 8);
    return nec_send_raw(x, a | (cmd & 0xFFu) << 16 | (~cmd & 0xFFu) << 24);
}

int nec_send_repeat(nec_tx_t *x) {
    uint32_t t0 = x->frame_start + 192u * x->unit;
    if ((int32_t)(x->next_free - t0) > 0)
        t0 = x->next_free;                       /* (cannot happen with NEC timing) */
    if (!mt_reached(t0 - LEAD))
        mt_wait_until(t0 - LEAD);
    x->frame_start = t0;
    burst(x, t0, x->n_lead);
    uint32_t t = t0 + 20u * x->unit;
    burst(x, t, x->n_bit);
    x->next_free = t + x->unit;
    return late(x);
}

/* ------------------------------------------------------------------------------------ RX */

enum { S_IDLE, S_LEAD, S_BITS, S_RSTOP };

void nec_rx_init(nec_rx_t *r, uint32_t u) {
    r->mark_min = u >> 1;
    r->mark_max = u << 1;
    r->lead_min = 12u * u;
    r->lead_max = 20u * u;
    r->sp_frame_min = 6u * u;
    r->sp_frame_max = 10u * u;
    r->sp_rep_min = 3u * u;
    r->sp_rep_max = 5u * u;
    r->sp0_min = (2u * u) / 5u;
    r->sp01 = 2u * u;
    r->sp1_max = 4u * u;
    r->state = S_IDLE;
    r->last_level = 1;
    r->t_last = r->t_lead = r->t_frame = mt_now();
    r->nbits = 0;
    r->bits = 0;
}

static int in(uint32_t d, uint32_t lo, uint32_t hi) { return d >= lo && d <= hi; }

int nec_rx_edge(nec_rx_t *r, unsigned level, uint32_t t) {
    uint32_t d = t - r->t_last;                  /* how long the previous level lasted */
    unsigned st = r->state;
    r->t_last = t;
    if (level == r->last_level)
        return NEC_NONE;                         /* (cannot happen with edge capture) */
    r->last_level = level;
    if (level == 0) {                            /* a burst begins: d = the space before it */
        if (st == S_LEAD) {
            if (in(d, r->sp_frame_min, r->sp_frame_max)) {
                r->state = S_BITS;
                r->nbits = 0;
                r->bits = 0;
            } else if (in(d, r->sp_rep_min, r->sp_rep_max)) {
                r->state = S_RSTOP;
            } else {
                r->state = S_IDLE;
                return NEC_BAD;
            }
        } else if (st == S_BITS) {
            if (r->nbits >= 32u || !in(d, r->sp0_min, r->sp1_max)) {
                r->state = S_IDLE;
                return NEC_BAD;
            }
            r->bits |= (uint32_t)(d > r->sp01) << r->nbits;
            r->nbits++;
        }
        return NEC_NONE;
    }
    /* level 1: a burst ended, d = its length */
    if (in(d, r->lead_min, r->lead_max)) {       /* a leader starts a frame / repeat code */
        int bad = st == S_BITS || st == S_RSTOP;
        r->state = S_LEAD;
        r->t_lead = t - d;
        return bad ? NEC_BAD : NEC_NONE;
    }
    if (st == S_IDLE)
        return NEC_NONE;                         /* noise between frames */
    if (st == S_LEAD || !in(d, r->mark_min, r->mark_max)) {
        r->state = S_IDLE;
        return NEC_BAD;
    }
    r->t_frame = r->t_lead;
    if (st == S_RSTOP) {
        r->state = S_IDLE;
        return NEC_REPEAT;
    }
    if (r->nbits < 32u)
        return NEC_NONE;                         /* a bit's burst; its space comes next */
    /* the final burst: frame complete */
    r->state = S_IDLE;
    uint32_t b = r->bits;
    r->raw = b;
    unsigned a = b & 0xFFu, na = (b >> 8) & 0xFFu, c = (b >> 16) & 0xFFu,
             nc = (b >> 24) & 0xFFu;
    r->extended = (a ^ na) != 0xFFu;
    r->addr = r->extended ? (b & 0xFFFFu) : a;
    r->cmd = c;
    r->valid = (c ^ nc) == 0xFFu;
    return NEC_FRAME;
}
