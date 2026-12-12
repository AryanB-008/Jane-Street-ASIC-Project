/* NEC infrared remote: send and receive at once, on two threads.
 *   thread 0 (main): transmitter, port 0, IR LED on uo_out[2] (38 kHz carrier, duty 1/3).
 *                    Sends n_tx frames (tx_addr[i], tx_cmd[i]), then n_rep repeat codes
 *                    (each 108 ms after the previous start), then waits for the receiver.
 *   thread 1:        receiver, port 1 in edge-capture mode on rx_pin (default uio[4], an IR
 *                    receiver module's demodulated, active-low output). Every decoded
 *                    frame / repeat code goes into the ev_* arrays.
 * With an IR receiver module that sees the LED, the chip receives its own frames (the test
 * bench's IR model does exactly that); a remote control's frames are received the same way.
 * Times are parameters (`unit`, `pc`) so a test can also run the same program scaled down.
 * The host may change the settings below after loading and before starting. Thread 1 never
 * ends: halt it over the debug port before reading the results (DMEM is only readable while
 * no thread runs). */
#include "nec_ir.h"

#define MAX_TX 8u
#define MAX_EV 16u

volatile uint32_t unit = NEC_UNIT_60MHZ, pc = NEC_CARRIER_60MHZ;
volatile uint32_t rx_pin = MT_PIN_UIO(4);
volatile uint32_t n_tx = 1, n_rep = 1;
volatile uint32_t tx_addr[MAX_TX] = {0x04}, tx_cmd[MAX_TX] = {0x08};
volatile uint32_t n_expect = 2;              /* main ends when this many events are in */
volatile uint32_t max_wait = 0;              /* or this many cycles after sending (0: never) */

volatile int32_t tx_result[MAX_TX + 4];      /* 0 = on time */
volatile uint32_t tx_start[MAX_TX + 4];      /* NOW of each frame / repeat leader */
volatile uint32_t rx_ready, n_ev, n_bad;
volatile int32_t ev_kind[MAX_EV];            /* NEC_FRAME / NEC_REPEAT */
volatile uint32_t ev_raw[MAX_EV], ev_addr[MAX_EV], ev_cmd[MAX_EV], ev_valid[MAX_EV];
volatile uint32_t ev_time[MAX_EV];           /* leader's falling edge (NOW) */
volatile uint32_t done;                      /* 0x600D at the end */

#define RX_PORT 1u

static void receiver(void) {
    nec_rx_t r;
    nec_rx_init(&r, unit);
    mt_port_sniff_start(RX_PORT, rx_pin);
    rx_ready = 1;
    for (;;) {
        uint32_t w = mt_port_sniff_read(RX_PORT);
        int e = nec_rx_edge(&r, mt_sniff_level(w), mt_sniff_time(w, mt_now()));
        if (e == NEC_BAD) {
            n_bad++;
        } else if (e != NEC_NONE) {
            unsigned i = n_ev;
            if (i < MAX_EV) {
                ev_kind[i] = e;
                ev_time[i] = r.t_frame;
                if (e == NEC_FRAME) {
                    ev_raw[i] = r.raw;
                    ev_addr[i] = r.addr;
                    ev_cmd[i] = r.cmd;
                    ev_valid[i] = (unsigned)r.valid | r.extended << 1;
                }
                n_ev = i + 1u;
            }
        }
    }
}

int main(void) {
    mt_thread_start(1, receiver);
    while (!rx_ready)
        ;
    nec_tx_t x;
    nec_tx_init(&x, 0, MT_PIN_UO(2), unit, pc);
    unsigned k = 0;
    for (unsigned i = 0; i < n_tx && i < MAX_TX; i++, k++) {
        tx_result[k] = nec_send(&x, tx_addr[i], tx_cmd[i]);
        tx_start[k] = x.frame_start;
    }
    for (unsigned i = 0; i < n_rep && k < MAX_TX + 4u; i++, k++) {
        tx_result[k] = nec_send_repeat(&x);
        tx_start[k] = x.frame_start;
    }
    nec_tx_flush(&x);
    uint32_t t0 = mt_now();
    while (n_ev < n_expect && !(max_wait && mt_now() - t0 >= max_wait))
        ;
    done = 0x600D;
    return 0;
}
