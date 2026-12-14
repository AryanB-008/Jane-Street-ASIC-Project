/* DMX512 transmitter (ANSI E1.11, the stage-lighting bus) on one timed port. Plain C over
 * metronome.h; no DMX hardware.
 *
 * A DMX packet on the line (idle = mark = high; an RS-485 driver turns it into a pair):
 *   BREAK (low, >= 92 us sent, >= 88 us received) -> MARK AFTER BREAK (high, >= 12 us sent,
 *   >= 8 us received) -> start code slot -> up to 512 data slots. Each slot is a UART frame at
 *   250 kbaud: start bit (low), 8 data bits LSB first, 2 stop bits (high) = 44 us. From one
 *   BREAK to the next must be >= 1204 us (receivers), so short packets are padded with mark.
 *
 * How the port does it: out pin = DMX TX, PERIOD = 240 cycles (4 us at 60 MHz), WIDTH = 11,
 * LSB first, idle high. OUT_AT(0, t0) starts the BREAK and OUT_AT(1, t0 + break) ends it on
 * exact cycles; START_AT(t0 + break + mab) makes the start-code slot begin exactly when the
 * MAB ends, and every slot after it follows with no gap (the port starts the next queued word
 * right after the last stop bit). The CPU only has to keep the 4-word TX FIFO from running dry:
 * one word per 2640 cycles. Timing is cycle exact, so the bit time is exactly 4.000 us.
 */
#ifndef DMX_H
#define DMX_H

#include <stdint.h>
#include "metronome.h"

#define DMX_MAX_SLOTS 512u

typedef struct {
    unsigned port, pin;
    uint32_t bit_cycles;      /* 240 = 4 us */
    uint32_t break_cycles;    /* default 7200 = 120 us */
    uint32_t mab_cycles;      /* default 720 = 12 us */
    uint32_t mbb_cycles;      /* minimum BREAK-to-BREAK, default 72300 (1205 us) */
    uint32_t last_break;      /* time of the last BREAK start */
    uint32_t last_mab;        /* time the last start-code slot began */
    unsigned sent;            /* packets sent */
} dmx_t;

enum { DMX_OK = 0, DMX_ERR_LATE = -1, DMX_ERR_SIZE = -2 };

/* Port `port`, TX on `pin`, 60 MHz defaults above (change the fields, then call dmx_apply()). */
void dmx_init(dmx_t *d, unsigned port, unsigned pin);
void dmx_apply(dmx_t *d);
/* One packet: BREAK, MAB, start code, n (<= 512) slots. Waits until the previous packet has
 * left the pin and the minimum BREAK-to-BREAK time allows the next BREAK; returns when the
 * last slot is queued (dmx_flush() waits until it has left the pin). DMX_ERR_LATE if a
 * scheduled edge could not be met (the CPU was late; should never happen). */
int dmx_send(dmx_t *d, unsigned start_code, const uint8_t *slots, unsigned n);
void dmx_flush(dmx_t *d);

#endif
