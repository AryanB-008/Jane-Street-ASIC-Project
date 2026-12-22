/* 10BASE-T receiver: `want` frames on RD = uio[2] (the output of a line receiver behind the
 * transformer, steady when the line is idle). Ports 0 and 1 sample, port 2 captures edges.
 * With echo = 1 each good frame goes back to its sender (the two MAC addresses swapped) on
 * TD+ uo_out[0] / TD- uo_out[1]. Link pulses are sent all the time. The last frame stays in
 * `frame`; the host may change the settings after loading. */
#include "eth10.h"

volatile uint32_t want = 0xFFFFFFFF, echo = 0, link_cycles = 960000, timeout = 60000000;
volatile uint32_t good, bad, timeouts, echo_errors;
volatile int32_t result;                   /* of the last eth10_recv(): length or error */
uint8_t frame[ETH10_RX_BUF(ETH10_MAX)] ETH10_ALIGN;
volatile uint32_t count;                   /* frames received, good or bad; written last */
volatile uint32_t done;                    /* 0x600D at the end */

int main(void) {
    eth10_t e;
    eth10_init(&e, 0, 1, MT_PIN_UO(0), MT_PIN_UO(1));
    e.link = link_cycles;
    eth10_rx_init(&e, 2, MT_PIN_UIO(2));
    while (count < want) {
        int r = eth10_recv(&e, frame, sizeof frame, mt_now() + timeout);
        if (!r) {
            timeouts++;
            continue;
        }
        result = r;
        if (r < 0) {
            bad++;
        } else {
            good++;
            if (echo) {
                for (unsigned i = 0; i < 6; i++) {
                    uint8_t b = frame[i];
                    frame[i] = frame[6 + i];
                    frame[6 + i] = b;
                }
                if (eth10_send(&e, frame, (unsigned)r))
                    echo_errors++;
            }
        }
        count++;
    }
    done = 0x600D;
    return 0;
}
