/* JTAG (IEEE 1149.1) controller on two timed ports. Plain C over metronome.h.
 *
 *   port_a : TCK (clock-out pin), TDI (out pin), TDO (in pin); SPI mode 0, LSB first.
 *   port_b : TMS (out pin) only; no clock, no input.
 * Both ports shift the same number of bits per word with the same period P and are started
 * with START_AT on the same cycle, so TMS and TDI change together on every TCK falling edge
 * (exact to the cycle, however fast the C code runs). Bit i of a word:
 *   TDI/TMS change at t0 + i*P (TCK falls there), TCK rises at t0 + i*P + P/2 (the TAP samples
 *   TDI and TMS), the port samples TDO just before that rising edge (TDO changed on the
 *   previous falling edge, as 1149.1 says). TDO passes the 2-flop input synchronizer, so
 *   P >= 8 (TCK <= 7.5 MHz at 60 MHz) leaves room for the TAP's TDO delay.
 * Between calls TCK stops low (1149.1 allows TCK to stop in any state); each word starts a
 * fresh pair of transfers JTAG_LEAD cycles after the call reads NOW.
 *
 * The TAP state is tracked in software from the TMS bits sent; jtag_goto() finds the shortest
 * TMS path to any of the 16 states. Scans of any length are cut into words of up to 32 bits.
 */
#ifndef JTAG_H
#define JTAG_H

#include <stdint.h>
#include "metronome.h"

#define JTAG_LEAD 96u    /* cycles from reading NOW to the first bit of a word */

enum jtag_state {
    JTAG_RESET = 0, JTAG_IDLE, JTAG_SELECT_DR, JTAG_CAPTURE_DR, JTAG_SHIFT_DR, JTAG_EXIT1_DR,
    JTAG_PAUSE_DR, JTAG_EXIT2_DR, JTAG_UPDATE_DR, JTAG_SELECT_IR, JTAG_CAPTURE_IR,
    JTAG_SHIFT_IR, JTAG_EXIT1_IR, JTAG_PAUSE_IR, JTAG_EXIT2_IR, JTAG_UPDATE_IR
};

typedef struct {
    unsigned port_a, port_b;      /* TCK/TDI/TDO port, TMS port */
    uint32_t period;              /* clock cycles per TCK period */
    unsigned width;               /* current WIDTH of both ports */
    unsigned state;               /* tracked TAP state (enum jtag_state) */
    uint32_t t_free;              /* first cycle after the last queued word */
    unsigned late;                /* 1 if a word started late (C code too slow): an error */
} jtag_t;

/* Configure both ports (TDO pin: an input; a uio pin is left as input). The TAP state is
 * unknown until jtag_reset(). */
void jtag_init(jtag_t *j, unsigned port_a, unsigned port_b, unsigned tck_pin, unsigned tdi_pin,
               unsigned tdo_pin, unsigned tms_pin, uint32_t period);
/* n (1..32) TCK cycles: TMS and TDI bit i from bit i of tms / tdi; returns the TDO bits. */
uint32_t jtag_clock(jtag_t *j, uint32_t tms, uint32_t tdi, unsigned n);
/* Five TCKs with TMS = 1: Test-Logic-Reset from any state. */
void jtag_reset(jtag_t *j);
/* Shortest TMS path from the tracked state to `state` (no clocks if already there). */
void jtag_goto(jtag_t *j, unsigned state);
/* IR (ir = 1) or DR scan of n bits (any n >= 1): goes to Shift-IR/DR, shifts tdi (LSB of
 * word 0 first; 0 = all ones) while storing TDO in tdo (if not 0; ceil(n/32) words), leaves
 * Shift on the last bit and then goes to `end` (e.g. JTAG_IDLE, JTAG_PAUSE_DR).
 * Returns 0, or -1 if any word started late. */
int jtag_scan(jtag_t *j, int ir, const uint32_t *tdi, uint32_t *tdo, unsigned n, unsigned end);

#endif
