/* WS2812 ("NeoPixel") LED chain output on one timed port. Plain C over metronome.h.
 *
 * Each data bit is three port bits of `period` cycles (sub-bits), sent MSB first:
 *     data 0 -> 1 0 0   high for 1 sub-bit  (T0H)
 *     data 1 -> 1 1 0   high for 2 sub-bits (T1H)
 * so the bit time is 3 sub-bits. At 60 MHz the preset period is 25 cycles:
 *     T0H = 25 cycles = 0.417 us (datasheet 0.40 us +-150 ns)
 *     T1H = 50 cycles = 0.833 us (datasheet 0.80 us +-150 ns)
 *     bit = 75 cycles = 1.250 us (datasheet 1.25 us +-600 ns), i.e. 800 kHz.
 * One port word = one colour byte = 8 data bits = 24 sub-bits (WIDTH 24). The port starts
 * the next queued word right after the last sub-bit, so as long as the CPU keeps the FIFO
 * from running dry (one word every 600 cycles) every bit of a frame is exactly 75 cycles.
 * The out pin rests low between frames; a frame is latched by the LEDs after the line has
 * been low for the reset time (preset 80 us; datasheet >= 50 us). ws2812_show() starts a
 * frame no earlier than that after the previous one.
 */
#ifndef WS2812_H
#define WS2812_H

#include <stdint.h>
#include "metronome.h"

#define WS2812_OK            0
#define WS2812_ERR_UNDERRUN (-1)   /* the FIFO ran dry inside the frame (a gap on the line) */
#define WS2812_ERR_LATE     (-2)   /* the frame did not start on the cycle it was given */

typedef struct {
    unsigned port, pin;     /* timed port 0..3, GPIO pin (push-pull; any output pin) */
    uint32_t period;        /* cycles per sub-bit (bit time = 3 * period) */
    uint32_t reset_cycles;  /* low time after a frame before the next one may start */
    uint32_t t_free;        /* earliest start of the next frame */
    uint32_t t_start;       /* first cycle of the last frame */
} ws2812_t;

/* Port setup with the 60 MHz presets (fields can be changed, then ws2812_apply()). */
void ws2812_init(ws2812_t *w, unsigned port, unsigned pin);
void ws2812_apply(ws2812_t *w);

/* Send n bytes (3 per LED, in the LEDs' own order: G, R, B) as one frame and wait until the
 * last bit has left the pin. Returns WS2812_OK or a negative error. */
int ws2812_show(ws2812_t *w, const uint8_t *grb, unsigned n);

#endif
