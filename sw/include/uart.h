/* UART on timed ports (Plan 2, Task 4). Plain C over metronome.h; no UART hardware.
 *
 * One UART uses two ports:
 *   - TX port: out pin = TX, word = start bit + data + parity + stop bits, LSB first, idle high.
 *     Back-to-back bytes leave with no gap (the port starts the next queued word at once).
 *   - RX port: out pin = none, in pin = RX. The port's WAIT watcher records the exact cycle E
 *     of the start bit's falling edge; START_AT(E + P) plus a dummy TX word then make the port
 *     sample every data bit (and the stop bit) in the middle: bit i at E + (i+1)*P + P/2.
 *
 * Bit period P is in clock cycles (uart_period(baud) converts). Limits:
 *   TX: any P from 2 to 65535.
 *   RX: after the start edge the C code must write START_AT before E + P. That takes about
 *       25 cycles (36 with a timeout), so P >= UART_RX_MIN_PERIOD. If the code is later than
 *       that (P too small, or the thread was busy elsewhere when the edge came), the byte is
 *       reported as UART_ERR_LATE and the receiver resynchronizes.
 *   RX in the caller's thread: between two back-to-back bytes the caller has about 1.5 bit
 *       times from uart_getc() returning to its next uart_getc() call (the watcher for the
 *       next start bit is armed before uart_getc() returns, so the edge is never missed,
 *       but START_AT must still come within one bit of it). An echo loop needs P >= ~200.
 *   RX in a background thread (uart_rx_thread_start): a second hardware thread does nothing
 *       but receive into a 16-entry buffer, so it is always ready for the next start bit;
 *       uart_getc() then just takes bytes from the buffer. Back-to-back bytes work down to
 *       P of about 53 (tests: test/test_protocols.py, model/tests/test_protocols_iss.py).
 */
#ifndef UART_H
#define UART_H

#include <stdint.h>
#include "metronome.h"

#define UART_RX_MIN_PERIOD 40u
#define UART_RX_BUF 16u        /* background receive buffer (power of 2) */

enum { UART_PARITY_NONE = 0, UART_PARITY_EVEN = 1, UART_PARITY_ODD = 2 };

/* uart_getc*() errors (negative; data bytes are 0..511) */
enum {
    UART_TIMEOUT = -1,       /* no start bit within the timeout */
    UART_ERR_FRAMING = -2,   /* stop bit was low */
    UART_ERR_PARITY = -3,    /* parity bit wrong */
    UART_ERR_LATE = -4,      /* software armed the sampling too late (P too small) */
};

typedef struct {
    unsigned tx_port, rx_port;      /* MT_PIN_NONE as a port number = direction unused */
    unsigned tx_pin, rx_pin;
    uint32_t period;                /* clock cycles per bit */
    unsigned data_bits;             /* 5..9 */
    unsigned parity;                /* UART_PARITY_* */
    unsigned stop_bits;             /* 1 or 2 */
    unsigned rx_armed;              /* internal: start-bit watcher armed on a high line */
    volatile uint32_t *rx_regs;     /* internal: RX port registers */
    uint32_t tx_ones;               /* internal: stop bits of a TX word */
    uint32_t rx_stop_mask;          /* internal: stop bit of an RX word */
    uint32_t data_mask;             /* internal */
    volatile uint32_t *tx_reg;      /* internal: TX port's TX register */
    unsigned rx_thread;             /* internal: receiving thread, or MT_NUM_THREADS = none */
    volatile unsigned rx_head, rx_tail, rx_overruns;   /* background buffer */
    volatile uint32_t rx_buf[UART_RX_BUF];
} uart_t;

/* Clock cycles per bit for a baud rate (rounded). 115200 baud -> 521. */
static inline uint32_t uart_period(uint32_t baud) { return (MT_F_CLK + baud / 2u) / baud; }

/* 8N1 on the given ports and pins. tx_port or rx_port = MT_PIN_NONE leaves that side out.
 * tx_port and rx_port must differ. */
void uart_init(uart_t *u, unsigned tx_port, unsigned tx_pin, unsigned rx_port, unsigned rx_pin,
               uint32_t period_cycles);
/* Change the frame format (call after uart_init, while the line is idle). */
void uart_set_format(uart_t *u, unsigned data_bits, unsigned parity, unsigned stop_bits);

void uart_putc(uart_t *u, unsigned c);       /* queues one character (waits if 4 are queued) */
void uart_puts(uart_t *u, const char *s);
void uart_write(uart_t *u, const uint8_t *buf, unsigned n);
void uart_flush(uart_t *u);                  /* waits until the last stop bit has been sent */

/* Receive in hardware thread h (not the caller's, not running) from now on: that thread
 * loops on the RX side, uart_getc*() read its buffer. `u` must stay valid (global or static).
 * Bytes that arrive while the buffer is full are dropped and counted in rx_overruns. */
void uart_rx_thread_start(uart_t *u, unsigned h);

/* Next received character (0..2^data_bits-1) or a negative UART_ERR_*; blocks forever. */
int uart_getc(uart_t *u);
/* Same, but gives up with UART_TIMEOUT if no start bit comes within timeout_bits bit periods
 * (1..65535). */
int uart_getc_timeout(uart_t *u, unsigned timeout_bits);

#endif
