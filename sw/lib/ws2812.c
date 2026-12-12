/* WS2812 LED chain on one timed port. Overview and timing in include/ws2812.h. */
#include "ws2812.h"

/* Cycles between reading NOW and the frame start: room for the stores that set it up and
 * for the first FIFO words (the FIFO holds 4 words = 4 bytes, 2400 cycles of line time). */
#define LEAD 160u

static inline uint32_t later(uint32_t a, uint32_t b) { return (int32_t)(a - b) >= 0 ? a : b; }

void ws2812_apply(ws2812_t *w) {
    /* push-pull, MSB first, rests low, 24 sub-bits per word */
    mt_port_setup(w->port, MT_CFG_PINS(w->pin, MT_PIN_NONE, MT_PIN_NONE), w->period, 24);
    w->t_free = mt_now();
}

void ws2812_init(ws2812_t *w, unsigned port, unsigned pin) {
    w->port = port;
    w->pin = pin;
    w->period = 25;                 /* 60 MHz: 0.417 / 0.833 / 1.250 us */
    w->reset_cycles = 4800;         /* 80 us low */
    ws2812_apply(w);
}

/* One colour byte -> 24 sub-bits: 1 -> 110, 0 -> 100, MSB first. */
static uint32_t encode(unsigned b) {
    uint32_t x = 0;
    for (unsigned i = 0; i < 8; i++) {
        x = (x << 3) | ((b & 0x80u) ? 6u : 4u);
        b <<= 1;
    }
    return x;
}

int ws2812_show(ws2812_t *w, const uint8_t *grb, unsigned n) {
    unsigned k = w->port;
    uint32_t first = encode(grb[0]);      /* (encoding a byte takes ~200 cycles) */
    uint32_t t = later(w->t_free, mt_now() + LEAD);
    w->t_start = t;
    if (!n)
        return WS2812_OK;
    mt_port_clear_flags(k);
    mt_port_start_at(k, t);
    mt_port_put(k, first);
    for (unsigned i = 1; i < n; i++)
        mt_port_put(k, encode(grb[i]));   /* waits while the FIFO is full */
    /* With no gap, the last sub-bit ends exactly at te; a gap (the FIFO ran dry) makes the
     * frame end later, so the port is still busy at te. (Checked a few cycles after te, so
     * a gap of only a few cycles is not seen here; the tests check every edge.) */
    uint32_t te = t + n * 24u * w->period;
    mt_wait_until(te);
    int r = mt_port_busy(k) ? WS2812_ERR_UNDERRUN : WS2812_OK;
    if (mt_port_late(k))
        r = WS2812_ERR_LATE;
    while (mt_port_busy(k))
        ;
    w->t_free = later(te, mt_now()) + w->reset_cycles;
    return r;
}
