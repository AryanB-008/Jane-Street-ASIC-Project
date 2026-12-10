/* SPI controller on timed ports. See include/spi.h. */
#include "spi.h"

/* Port setup without a struct initializer (gcc would call memset, which this freestanding
 * runtime does not have). */
static void port_cfg(unsigned k, unsigned out, unsigned in, unsigned clk, uint32_t period,
                     unsigned width, unsigned idle, unsigned clk_out, unsigned cpol,
                     unsigned cpha) {
    mt_port_cfg_t c;
    c.out_pin = out;
    c.in_pin = in;
    c.clk_pin = clk;
    c.period = period;
    c.width = width;
    c.lsb_first = 0;
    c.idle_level = idle;
    c.clk_out = clk_out;
    c.cpol = cpol;
    c.cpha = cpha;
    c.open_drain = 0;
    mt_port_config(k, &c);
    mt_port_clear_flags(k);
}

static void cs_gpio(const spi_t *s, unsigned level) {
    uint32_t m = 1u << s->cs_pin;
    MT_GPIO_OUT = level ? (MT_GPIO_OUT | m) : (MT_GPIO_OUT & ~m);
}

void spi_set_mode(spi_t *s, unsigned mode, uint32_t period_cycles) {
    s->mode = mode & 3u;
    s->period = period_cycles;
    port_cfg(s->port, s->mosi_pin, s->miso_pin, s->sck_pin, period_cycles, 8, 0, 1,
             s->mode >> 1, s->mode & 1u);
}

void spi_init(spi_t *s, unsigned port, unsigned sck_pin, unsigned mosi_pin, unsigned miso_pin,
              unsigned cs_pin, unsigned cs_port, unsigned mode, uint32_t period_cycles) {
    s->port = port;
    s->sck_pin = sck_pin;
    s->mosi_pin = mosi_pin;
    s->miso_pin = miso_pin;
    s->cs_pin = cs_pin;
    s->cs_port = cs_port;
    if (cs_port == MT_PIN_NONE) {
        cs_gpio(s, 1);
        if (cs_pin >= 7u && cs_pin <= 14u)
            MT_GPIO_OE |= 1u << (cs_pin - 7u);
    } else {
        port_cfg(cs_port, cs_pin, MT_PIN_NONE, MT_PIN_NONE, 2, 1, 1, 0, 0, 0);
    }
    spi_set_mode(s, mode, period_cycles);
}

void spi_select(spi_t *s) {
    if (s->cs_port == MT_PIN_NONE) {
        cs_gpio(s, 0);
        return;
    }
    MT_PORT_OUT_VAL(s->cs_port) = 0;
    /* SPI_CS_LEAD cycles ahead: enough for the caller to reach spi_transfer() and queue the
     * first word before t + P, so the first bit is never late */
    uint32_t t = mt_now() + SPI_CS_LEAD;
    MT_PORT_OUT_AT(s->cs_port) = t;                  /* CS# falls at t */
    mt_port_start_at(s->port, t + s->period);       /* first bit one period later */
}

void spi_deselect(spi_t *s) {
    while (mt_port_busy(s->port))
        ;
    if (s->cs_port == MT_PIN_NONE) {
        cs_gpio(s, 1);
        return;
    }
    mt_port_out_at(s->cs_port, 1, mt_now() + s->period / 2u + 4u);
}

void spi_transfer(spi_t *s, const uint8_t *tx, uint8_t *rx, unsigned n) {
    unsigned k = s->port, sent = 0, got = 0;
    if (s->miso_pin == MT_PIN_NONE) {      /* nothing comes back: just queue the words */
        for (; sent < n; sent++)
            mt_port_put(k, tx ? tx[sent] : 0xFFu);
        return;
    }
    while (got < n) {
        /* keep at most 4 words in flight so the RX FIFO (depth 4) never overflows */
        while (sent < n && sent - got < 4u) {
            mt_port_put(k, tx ? tx[sent] : 0xFFu);
            sent++;
        }
        uint32_t b = mt_port_get(k);
        if (rx)
            rx[got] = (uint8_t)b;
        got++;
    }
}

uint8_t spi_xfer_byte(spi_t *s, uint8_t b) {
    uint8_t r;
    spi_transfer(s, &b, &r, 1);
    return r;
}
