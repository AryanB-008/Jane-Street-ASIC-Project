/* NEC infrared remote protocol: transmit (38 kHz carrier) and receive (demodulated input),
 * on timed ports. Plain C over metronome.h; no IR hardware.
 *
 * NEC frame (unit U = 562.5 us; "burst" = carrier on, "space" = carrier off):
 *   leader burst 16U (9 ms), space 8U (4.5 ms), 32 bits LSB first, final burst 1U.
 *   bit 0 = burst 1U + space 1U (1.125 ms), bit 1 = burst 1U + space 3U (2.25 ms).
 *   The 32 bits are address, ~address, command, ~command (extended NEC: a 16-bit address,
 *   no inverse). A held key sends a repeat code every 108 ms (from frame start to repeat
 *   start): burst 16U, space 4U (2.25 ms), burst 1U.
 *
 * Transmit (one port): out pin -> IR LED driver; PERIOD = Pc (a third of a carrier period),
 * WIDTH = 3, word 0b001 sent LSB first = one carrier period: on for Pc, off for 2 Pc (duty
 * 1/3, as IR LEDs are usually driven). 60 MHz / (3 * 526) = 38.02 kHz. Each burst is
 * START_AT(t) + n words: the burst begins on cycle t exactly, and the line is off (idle 0)
 * when the FIFO runs out. So every burst START is cycle exact on the U grid; its length is
 * a whole number of carrier periods: floor(k*U / (3 Pc)) (21 for 1U = 552 us, 342 for 16U =
 * 8.99 ms), as with a real NEC encoder chip.
 *
 * Receive (one port, edge capture): the in pin comes from an IR receiver module (TSOP-style:
 * demodulates the carrier, output LOW while a burst is seen). The port's sniffer (CFG[30])
 * records every edge with its exact cycle; nec_rx_edge() classifies the mark/space lengths
 * (receivers stretch bursts by a carrier period or two, so the limits are wide: mark
 * 0.5..2 U, bit space 0.4..2 U = 0, 2..4 U = 1, leader 12..20 U, leader space 6..10 U
 * frame / 3..5 U repeat).
 */
#ifndef NEC_IR_H
#define NEC_IR_H

#include <stdint.h>
#include "metronome.h"

#define NEC_UNIT_60MHZ    33750u   /* 562.5 us */
#define NEC_CARRIER_60MHZ 526u     /* a third of a 38.02 kHz carrier period */

typedef struct {
    unsigned port, pin;
    uint32_t unit, pc;            /* cycles per U, cycles per third of a carrier period */
    unsigned n_bit, n_lead;       /* carrier periods in a 1U burst and in the 16U leader */
    uint32_t frame_start;         /* start of the last frame or repeat code (108 ms timing) */
    uint32_t next_free;           /* end of the last scheduled burst */
} nec_tx_t;

enum { NEC_OK = 0, NEC_ERR_LATE = -1 };

void nec_tx_init(nec_tx_t *x, unsigned port, unsigned pin, uint32_t unit, uint32_t pc);
/* Standard frame: 8-bit address and command with their inverses; addr > 0xFF sends extended
 * NEC (16-bit address, no inverse). Starts as soon as possible (>= 108 ms after the previous
 * frame start). Returns when the last burst is queued. */
int nec_send(nec_tx_t *x, unsigned addr, unsigned cmd);
int nec_send_raw(nec_tx_t *x, uint32_t bits);   /* any 32 bits, LSB first */
/* Repeat code exactly 108 ms (192 U) after the previous frame / repeat code started. */
int nec_send_repeat(nec_tx_t *x);
void nec_tx_flush(nec_tx_t *x);

/* ---------------------------------------------------------------- receive */
enum { NEC_NONE = 0, NEC_FRAME = 1, NEC_REPEAT = 2, NEC_BAD = -2 };

typedef struct {
    uint32_t mark_min, mark_max, lead_min, lead_max, sp_frame_min, sp_frame_max,
             sp_rep_min, sp_rep_max, sp0_min, sp01, sp1_max;
    unsigned state, nbits;
    uint32_t bits, t_last, t_lead;
    unsigned last_level;
    /* result of the last NEC_FRAME */
    uint32_t raw;                 /* 32 bits as received, bit 0 first */
    uint32_t t_frame;             /* leader's falling edge (last NEC_FRAME / NEC_REPEAT) */
    unsigned addr, cmd;           /* decoded (addr 16 bits if extended) */
    int valid;                    /* command inverse checks out (and address, if 8-bit) */
    unsigned extended;            /* address inverse did not match: 16-bit address */
} nec_rx_t;

void nec_rx_init(nec_rx_t *r, uint32_t unit);
/* Feed one edge of the demodulated (active-low) line: the new level and its cycle. Returns
 * NEC_FRAME (fields above), NEC_REPEAT, NEC_BAD (a frame broke off: timing out of limits)
 * or NEC_NONE. */
int nec_rx_edge(nec_rx_t *r, unsigned level, uint32_t t);

#endif
