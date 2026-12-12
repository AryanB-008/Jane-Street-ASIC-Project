/* WS2812 demo: a chain of up to 16 LEDs on uo_out[4], driven by timed port 0.
 *
 * Sends `frames` frames; frame f sets LED i to colour rgb[f][i] (0xRRGGBB), converted to
 * the LEDs' G, R, B byte order. Between frames the line stays low for the reset time, so
 * each frame is latched. The host may patch n_leds, frames, period, reset_cycles and rgb
 * before starting the program. Results: res[f] (WS2812_OK or an error), t_start[f] (cycle
 * of the frame's first edge as the port scheduled it), done = 1.
 */
#include "metronome.h"
#include "ws2812.h"

#define MAX_LEDS 16
#define MAX_FRAMES 4

volatile uint32_t n_leds = 5, frames = 2;
volatile uint32_t period = 25, reset_cycles = 4800;
volatile uint32_t out_pin = MT_PIN_UO(4);
volatile uint32_t rgb[MAX_FRAMES][MAX_LEDS] = {
    { 0xFF0000, 0x00FF00, 0x0000FF, 0xFFFFFF, 0x123456 },
    { 0x000000, 0x800001, 0x7F55AA, 0x0F0F0F, 0xA5C3E1 },
};
volatile int32_t res[MAX_FRAMES];
volatile uint32_t t_start[MAX_FRAMES];
volatile uint32_t done;

int main(void) {
    ws2812_t w;
    uint8_t grb[3 * MAX_LEDS];
    ws2812_init(&w, 0, out_pin);
    w.period = period;
    w.reset_cycles = reset_cycles;
    ws2812_apply(&w);
    unsigned n = n_leds > MAX_LEDS ? MAX_LEDS : n_leds;
    for (unsigned f = 0; f < frames && f < MAX_FRAMES; f++) {
        for (unsigned i = 0; i < n; i++) {
            uint32_t c = rgb[f][i];
            grb[3 * i] = (uint8_t)(c >> 8);        /* green */
            grb[3 * i + 1] = (uint8_t)(c >> 16);   /* red */
            grb[3 * i + 2] = (uint8_t)c;           /* blue */
        }
        res[f] = ws2812_show(&w, grb, 3 * n);
        t_start[f] = w.t_start;
    }
    mt_wait_until(w.t_free);     /* last frame latched */
    done = 1;
    return 0;
}
