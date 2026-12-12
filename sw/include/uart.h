/* UART on timed ports (Plan 2, Task 4). Plain C over metronome.h; no UART hardware.
 *
 * One UART uses two ports:
 *   - TX port: out pin = TX, word = start bit + data + parity + stop bits, LSB first, idle high.
 *     Back-to-back bytes leave with no gap (the port starts the next queued word at once).
 *   - RX port: out pin = none, in pin = RX. The port's WAIT watcher, armed with start on event
 *     (MT_WAIT_START), catches the start bit's falling edge at cycle E and makes the port
 *     itself start the receive at E + P (a dummy TX word, queued in advance and held by the
 *     port until the edge, clocks it): every data bit (and the stop bit) is sampled in the
 *     middle, bit i at E + (i+1)*P + P/2, with no software in the timing path.
 *
 * Bit period P is in clock cycles (uart_period(baud) converts). Limits:
 *   TX: any P from 2 to 65535.
 *   RX: the only software deadline is re-arming the watcher for the next frame (two stores
 *       right after the RX word arrives at the stop-bit sample) before the next start edge,
 *       half a bit later; an edge up to a few cycles before the store is still caught.
 *   RX in the caller's thread: uart_getc() re-arms before it returns, but it must be called
 *       again before the next frame's stop bit (the port receives one frame per arm), so the
 *       caller's work per byte must take less than about one frame. An echo loop works
 *       back to back down to P = UART_RX_MIN_PERIOD (tests: test/test_protocols.py,
 *       model/tests/test_protocols_iss.py). (Before start on event, C code had to write
 *       START_AT within P of the edge: an echo loop needed P >= ~200.)
 *   RX in a background thread (uart_rx_thread_start): a second hardware thread does nothing
 *       but receive into a 16-entry buffer; uart_getc() then just takes bytes from the buffer,
 *       so the caller may be busy for up to 16 frames.
 *   uart_getc_timeout() uses STATUS[10] (watcher still armed) to add the timeout without
 *   losing an edge.
 */
#ifndef UART_H
#define UART_H

#include <stdint.h>
#include "metronome.h"

#define UART_RX_MIN_PERIOD 22u   /* in-thread echo, 8N1, back to back (measured on the ISS) */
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
