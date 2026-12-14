/* PS/2 host (keyboard / mouse port) on two timed ports. Plain C over metronome.h.
 *
 * Bus: CLK and DATA, both open-drain with pull-ups (uio pins). The DEVICE makes the clock
 * (10..16.7 kHz, each half 30..50 us); the host may only hold CLK low (inhibit / request).
 * Frames are 11 bits: start 0, 8 data bits LSB first, odd parity, stop 1.
 *   device -> host: the device changes DATA while CLK is high; the host reads it on each
 *                   falling CLK edge.
 *   host -> device: the host holds CLK low >= 100 us, pulls DATA low (request to send =
 *                   start bit), releases CLK; the device then clocks: after each falling
 *                   edge the host puts the next bit on DATA (8 data, parity, then releases
 *                   DATA for the stop bit); the device reads on rising edges, then pulls DATA
 *                   low for one more clock: the ACK.
 *
 * Ports (no shifting: the clock is not ours):
 *   clock port kc: out = in = CLK, open-drain, released. Its WAIT watcher gives the exact
 *       cycle of every falling CLK edge (EVENT_TIME); timeouts count in PERIOD = 6000 cycles
 *       (100 us at 60 MHz). OUT_AT holds CLK low on exact cycles (inhibit, request to send).
 *   data port kd: out = in = DATA, open-drain. OUT_AT puts each host bit on DATA a fixed
 *       delay (`hold`, 5 us) after the falling edge it answers, independent of how fast the
 *       C code got there; DATA is read from GPIO_IN right after each falling edge (it is
 *       stable for the whole low half, >= 30 us).
 * The C code has one falling edge (>= 60 us = 3600 cycles) to handle each bit: plenty.
 */
#ifndef PS2_H
#define PS2_H

#include <stdint.h>
#include "metronome.h"

typedef struct {
    unsigned kc, kd, clk_pin, data_pin;
    uint32_t inhibit;          /* host CLK low before the request, default 6600 (110 us) */
    uint32_t rts;              /* DATA low -> CLK released, default 600 (10 us) */
    uint32_t hold;             /* falling CLK -> new host bit on DATA, default 300 (5 us) */
    uint32_t t_first, t_last;  /* first and last falling CLK edge of the last frame */
} ps2_t;

/* errors (negative; bytes are 0..255) */
enum {
    PS2_OK = 0,
    PS2_TIMEOUT = -1,          /* no frame started / the device stopped clocking */
    PS2_ERR_FRAME = -2,        /* start bit 1 or stop bit 0 */
    PS2_ERR_PARITY = -3,
    PS2_ERR_NOACK = -4,        /* the device did not ACK our byte */
    PS2_ERR_LATE = -5,         /* a scheduled edge was missed (should not happen) */
    PS2_ERR_RESP = -6,         /* ps2_command(): unexpected answer */
};

/* Ports kc, kd; CLK and DATA pins (uio pins: open-drain). Both lines released. */
void ps2_init(ps2_t *p, unsigned kc, unsigned kd, unsigned clk_pin, unsigned data_pin);
/* Receive one byte; waits up to timeout_100us * 100 us for the frame to start (0 = forever).
 * Each next bit must come within 300 us. */
int ps2_read(ps2_t *p, unsigned timeout_100us);
/* Send one byte with the request-to-send sequence; returns PS2_OK once the device ACKed. */
int ps2_write(ps2_t *p, uint8_t b);
/* Send `cmd`; read the answer (timeout as ps2_read). Resends while the device answers 0xFE
 * (up to 3 times). Returns the answer byte (0xFA = ACK) or an error. */
int ps2_command(ps2_t *p, uint8_t cmd, unsigned timeout_100us);
/* Hold CLK low (the device must not send) / release it. */
void ps2_inhibit(ps2_t *p);
void ps2_release(ps2_t *p);

#endif
