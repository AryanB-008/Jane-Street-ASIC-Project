/* DMX512 transmitter on one timed port. Overview and timing in include/dmx.h. */
#include "dmx.h"

/* Cycles between reading NOW and the BREAK: room for the stores that schedule it. */
#define LEAD 200u

void dmx_apply(dmx_t *d) {
    mt_port_setup(d->port, MT_CFG_PINS(d->pin, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH, d->bit_cycles, 11);
    d->last_break = mt_now() - d->mbb_cycles;   /* the line has been idle (mark) long enough */
}

void dmx_init(dmx_t *d, unsigned port, unsigned pin) {
    d->port = port;
    d->pin = pin;
    d->bit_cycles = 240;
    d->break_cycles = 7200;
    d->mab_cycles = 720;
    d->mbb_cycles = 72300;
    d->sent = 0;
    dmx_apply(d);
}

void dmx_flush(dmx_t *d) {
    while (mt_port_busy(d->port))
        ;
}

/* slot word, LSB first: start bit 0, 8 data bits, 2 stop bits 1 */
static inline uint32_t slot(unsigned v) { return (v & 0xFFu) << 1 | 3u << 9; }

int dmx_send(dmx_t *d, unsigned start_code, const uint8_t *slots, unsigned n) {
    unsigned k = d->port;
    if (n > DMX_MAX_SLOTS)
        return DMX_ERR_SIZE;
    dmx_flush(d);                                  /* the previous packet has left the pin */
    uint32_t t0 = mt_now() + LEAD, earliest = d->last_break + d->mbb_cycles;
    if ((int32_t)(earliest - t0) > 0)
        t0 = earliest;
    uint32_t t1 = t0 + d->break_cycles, t2 = t1 + d->mab_cycles;
    mt_port_out_at(k, 0, t0);                      /* BREAK */
    mt_port_out_at(k, 1, t1);                      /* MAB (blocks until t0: one pending) */
    mt_port_start_at(k, t2);                       /* start code exactly at the end of MAB */
    mt_port_put(k, slot(start_code));
    for (unsigned i = 0; i < n; i++)
        mt_port_put(k, slot(slots[i]));            /* blocks while the FIFO is full */
    d->last_break = t0;
    d->last_mab = t2;
    d->sent++;
    if (mt_port_late(k)) {
        mt_port_clear_flags(k);
        return DMX_ERR_LATE;
    }
    return DMX_OK;
}
