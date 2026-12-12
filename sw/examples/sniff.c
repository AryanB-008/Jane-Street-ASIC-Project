/* The chip watches its own bus (Plan 3, Task 2: edge capture).
 *
 *   thread 0 (main)  sends `text` over UART TX on uo_out[0] (port 0, 8N1, `period` cycles
 *                    per bit).
 *   thread 1         sniffer: port 1 captures every change of pin 0 (the UART TX line, read
 *                    back from the pin mux) with mt_port_sniff_start(); it moves each
 *                    captured word {level, NOW[30:0]} from the 4-deep RX FIFO into `edges`
 *                    in DMEM until the sender is done and the FIFO is empty. Then it
 *                    decodes the captured edges back into bytes (`decoded`), in C, from the
 *                    edge times alone.
 *
 * The test bench (test/test_sniff.py) compares `edges` with the recorded pad waveform and
 * decodes both with sigrok. The sniffer loop must keep up with the line: it empties the
 * 4-word FIFO in bursts of 5 instructions (20 cycles at one instruction per 4 cycles) per
 * word, so P >= 32 keeps up with any data (0x55 back to back: an edge every bit; tested in
 * model/tests/test_sniff.py); faster lines may overflow, which `overflowed` reports (no edge
 * is lost silently). `edges` holds 252 words: about 25 bytes of worst-case data. */
#include "metronome.h"
#include "uart.h"

#define SNIFF_PORT 1u
#define MAX_EDGES 256u

volatile uint32_t period = 64;                 /* host may change it before starting */
char text[32] = "Sniffed by Metronome!\r\n";
volatile uint32_t tx_done;                     /* sender finished (last stop bit out) */
volatile uint32_t sniff_ready;                 /* sniffer armed */
volatile uint32_t n_edges, overflowed, sniff_done;
volatile uint32_t t_ref;                       /* NOW after the last edge (extends times) */
uint32_t edges[MAX_EDGES];                     /* bit 31 level, bits 30..0 NOW[30:0] */
uint8_t decoded[32];
volatile uint32_t n_decoded, stop_errors;

/* Edge time extended to 32 bits (against t_ref, taken after the last edge). */
static uint32_t edge_time(unsigned i) { return mt_sniff_time(edges[i], t_ref); }

/* 8N1 decode from the edges alone, in one pass: a start bit is a falling edge; bit b is the
 * level of the last edge at or before start + (b + 1) * P + P / 2 (b = 8: the stop bit); the
 * next start bit is the first edge after the stop bit's middle. */
static void decode(unsigned n) {
    uint32_t p = period;
    unsigned nd = 0, i = 0;
    while (i < n && nd < sizeof decoded) {
        if (mt_sniff_level(edges[i])) {        /* rising edge: not a start bit */
            i++;
            continue;
        }
        uint32_t ts = edge_time(i) + p / 2u;
        unsigned v = 0, j = i;
        for (unsigned b = 0; b <= 8; b++) {
            ts += p;
            while (j + 1u < n && (int32_t)(edge_time(j + 1u) - ts) <= 0)
                j++;
            v |= mt_sniff_level(edges[j]) << b;
        }
        decoded[nd++] = (uint8_t)v;            /* bit 8 (stop) is dropped here */
        stop_errors += !(v >> 8);
        i = j + 1u;
    }
    n_decoded = nd;
}

static void sniffer(void) {
    mt_port_sniff_start(SNIFF_PORT, MT_PIN_UO(0));
    sniff_ready = 1;
    uint32_t *p = edges, *end = edges + MAX_EDGES - 4u;
    for (;;) {
        /* take every word the FIFO holds in one burst (5 instructions per word) */
        unsigned c = mt_port_rx_count(SNIFF_PORT);
        if (c) {
            do
                *p++ = mt_port_sniff_read(SNIFF_PORT);
            while (--c);
            if (p > end)
                break;                         /* buffer full */
        } else if (tx_done) {
            break;
        }
    }
    t_ref = mt_now();
    overflowed = mt_port_overflowed(SNIFF_PORT);
    mt_port_sniff_stop(SNIFF_PORT);
    unsigned n = (unsigned)(p - edges);
    n_edges = n;
    decode(n);
    sniff_done = 1;
}

int main(void) {
    mt_thread_start(1, sniffer);
    while (!sniff_ready)
        ;
    uart_t u;
    uart_init(&u, 0, MT_PIN_UO(0), MT_PIN_NONE, MT_PIN_NONE, period);
    uart_puts(&u, text);
    uart_flush(&u);
    tx_done = 1;
    while (!sniff_done)
        ;
    return 0;
}
