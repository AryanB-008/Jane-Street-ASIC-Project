/* DMX512 demo: three packets on uo_out[1] (port 0), real E1.11 timing at 60 MHz.
 *   packet 1: start code 0x00 and all 512 slots: slot i = (i * mul + seed) & 0xFF
 *   packet 2: start code `sc2`, the first `n_short` slots of packet 1 reversed
 *   packet 3: start code 0x00, `n_short` slots counting down from 255
 * Packets 2 and 3 are short (< 1204 us from BREAK to BREAK), so the driver pads with mark.
 * The host may change the settings below after loading and before starting. */
#include "dmx.h"

volatile uint32_t seed = 0x5A, mul = 7;
volatile uint32_t sc2 = 0x17;              /* ASCII text packet start code */
volatile uint32_t n_short = 16;            /* <= 64; < 17 so the packet needs padding */
volatile uint32_t break_cycles = 7200, mab_cycles = 720;   /* 120 us, 12 us */
volatile int32_t result[3];                /* dmx_send() return codes (0) */
volatile uint32_t t_break[3];              /* NOW of each BREAK (host compares with the pad) */
volatile uint32_t done;                    /* 0x600D at the end */
uint8_t slots[DMX_MAX_SLOTS];

int main(void) {
    dmx_t d;
    dmx_init(&d, 0, MT_PIN_UO(1));
    d.break_cycles = break_cycles;
    d.mab_cycles = mab_cycles;
    for (unsigned i = 0; i < DMX_MAX_SLOTS; i++)
        slots[i] = (uint8_t)(i * mul + seed);
    result[0] = dmx_send(&d, 0, slots, DMX_MAX_SLOTS);
    t_break[0] = d.last_break;
    unsigned n = n_short;
    uint8_t s[64];
    for (unsigned i = 0; i < n; i++)
        s[i] = slots[n - 1u - i];
    result[1] = dmx_send(&d, sc2, s, n);
    t_break[1] = d.last_break;
    for (unsigned i = 0; i < n; i++)
        s[i] = (uint8_t)(255u - i);
    result[2] = dmx_send(&d, 0, s, n);
    t_break[2] = d.last_break;
    dmx_flush(&d);
    done = 0x600D;
    return 0;
}
