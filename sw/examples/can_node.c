/* CAN node: TXD uio[7], RXD uio[6] of a 3.3 V CAN transceiver; ports 0 (sampling) and 1.
 * (TXD on a uio pin: it floats until the driver starts, and the transceiver's pull-up keeps
 * it recessive. A uo_out pin is 0 = dominant after reset and would block the bus.)
 *   thread 0 sends the frames in tx[] one after the other, each not before tx_at[i] cycles
 *            after the start, then waits until n_rx frames have been received
 *   thread 1 the CAN driver's receiver
 *   thread 2 takes received frames out of the driver's queue into rx[] (not before cycle
 *            rx_hold after the start, to let the queue fill up)
 *   thread 3 (only if `busy`) computes and toggles uo_out[0] all the time, to show that the
 *            bus timing does not depend on what other threads do
 * The host may change the settings below after loading; results stay in DMEM. */
#include "can.h"

#define MAX_TX 16u
#define MAX_RX 32u

volatile uint32_t period = 240;            /* cycles per bit: 250 kbit/s */
volatile uint32_t n_tx = 2, n_rx = 0, tries = 3, busy = 0, recover = 0;
volatile uint32_t rx_hold = 0;
can_frame_t tx[MAX_TX] = {
    { .id = 0x123, .dlc = 8, .data = { 1, 2, 3, 4, 5, 6, 7, 8 } },
    { .id = 0x18DAF110, .ext = 1, .dlc = 3, .data = { 0x02, 0x10, 0x03 } },
};
volatile uint32_t tx_at[MAX_TX];
volatile int32_t tx_res[MAX_TX];           /* what can_send returned */
can_frame_t rx[MAX_RX];
volatile uint32_t rx_n, work, done;        /* done = 0x600D at the end */

static void receiver(void) {
    mt_delay(rx_hold);
    for (;;)
        if (can_recv(&rx[rx_n & (MAX_RX - 1u)]))
            rx_n++;
}

static void load(void) {
    for (uint32_t s = 1;; s = s << 1 ^ (s >> 31 ? 0x04C11DB7u : 0)) {
        mt_gpio_set(1u);
        work += s;
        mt_gpio_clear(1u);
    }
}

int main(void) {
    can_init(0, 1, MT_PIN_UIO(7), MT_PIN_UIO(6), period, 1);
    mt_thread_start(2, receiver);
    if (busy)
        mt_thread_start(3, load);
    uint32_t t0 = mt_now();
    for (unsigned i = 0; i < n_tx && i < MAX_TX; i++) {
        mt_wait_until(t0 + tx_at[i]);
        tx_res[i] = can_send(&tx[i], tries);
        if (tx_res[i] == CAN_BUS_OFF && recover)
            can_recover();
    }
    while (rx_n < n_rx) { }
    done = 0x600D;
    return 0;
}
