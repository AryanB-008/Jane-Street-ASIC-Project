/* SPI controller on a timed port (Plan 2, Task 5). Plain C over metronome.h.
 *
 * One port does SCK (its clock-out pin, CPOL/CPHA from the mode), MOSI (out pin) and MISO
 * (in pin), 8-bit words, MSB first. Bit period P cycles: SCK = 60 MHz / P. Words queued in
 * the port's FIFO go out back to back, so a transfer has no gaps between bytes as long as
 * this code keeps the FIFO fed (it does down to P = 4 when nothing else is running).
 * MISO passes the 2-flop input synchronizer, so the port sees it 2 cycles late; the sample
 * point is P/2 cycles after the data edge, so P >= 8 leaves margin for the device's output
 * delay (the tests run P = 8..16).
 *
 * Chip select, either
 *   - a GPIO pin (cs_port = MT_PIN_NONE): spi_select() / spi_deselect() write the GPIO
 *     register (read-modify-write: do not share GPIO_OUT with another thread without care);
 *   - or a second port's OUT_AT (cs_port = 0..3): spi_select() makes CS# fall at an exact
 *     cycle T = now + SPI_CS_LEAD, and the first bit starts exactly one bit period after T
 *     (START_AT), provided the first word is queued by then (spi_transfer() right after
 *     spi_select() always is); CS# rises P/2 + 4 cycles after the port goes idle.
 */
#ifndef SPI_H
#define SPI_H

#include <stdint.h>
#include "metronome.h"

#define SPI_CS_LEAD 256u      /* cycles from spi_select() to CS# falling, with cs_port */

typedef struct {
    unsigned port;          /* SCK/MOSI/MISO port */
    unsigned sck_pin, mosi_pin, miso_pin, cs_pin;
    unsigned cs_port;       /* MT_PIN_NONE: CS# by GPIO; else the port that drives CS# */
    unsigned mode;          /* 0..3: CPOL = mode >> 1, CPHA = mode & 1 */
    uint32_t period;        /* clock cycles per bit (2..65535) */
} spi_t;

/* Configure the port(s) and park CS# high. cs_pin must be an output-capable pin (0..14);
 * miso_pin may be MT_PIN_NONE (write-only devices). */
void spi_init(spi_t *s, unsigned port, unsigned sck_pin, unsigned mosi_pin, unsigned miso_pin,
              unsigned cs_pin, unsigned cs_port, unsigned mode, uint32_t period_cycles);
void spi_set_mode(spi_t *s, unsigned mode, uint32_t period_cycles);

void spi_select(spi_t *s);       /* CS# low */
void spi_deselect(spi_t *s);     /* waits for the last bit, then CS# high */

/* Full duplex: sends n bytes of tx (0xFF each if tx is 0) and stores what came back in rx
 * (if rx is not 0). Does not touch CS#. */
void spi_transfer(spi_t *s, const uint8_t *tx, uint8_t *rx, unsigned n);
/* One byte out, one byte back. */
uint8_t spi_xfer_byte(spi_t *s, uint8_t b);

#endif
