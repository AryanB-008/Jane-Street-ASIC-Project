/* eth10 driver calls that eth_udp.c does not use: eth10_send() with its length check,
 * eth10_poll() from a busy main loop, and a uio pin (needs its output enable) for TD-.
 * TD+ uo_out[4], TD- uio[1]; ports 3 (TD+) and 1 (TD-). */
#include "eth10.h"

volatile uint32_t link_cycles = 20000, loop_cycles = 3000, loops = 40, stall = 60000;
volatile int32_t res_short, res_long, res_ok;
volatile uint32_t polls_sent, polls_late;
volatile int32_t poll_after_stall;
volatile uint32_t done;
static uint8_t buf[ETH10_BUF(80)] ETH10_ALIGN;

int main(void) {
    eth10_t e;
    eth10_init(&e, 3, 1, MT_PIN_UO(4), MT_PIN_UIO(1));
    e.link = link_cycles;
    e.t_link = mt_now();
    for (unsigned i = 0; i < 80; i++)
        buf[i] = (uint8_t)(i * 3);
    res_short = eth10_send(&e, buf, 13);
    res_long = eth10_send(&e, buf, 1515);
    for (unsigned i = 0; i < loops; i++) {
        mt_delay(loop_cycles);                  /* other work */
        int r = eth10_poll(&e);
        if (r > 0)
            polls_sent++;
        if (r < 0)
            polls_late++;
        if (i == loops / 2)
            res_ok = eth10_send(&e, buf, 80);
    }
    mt_delay(stall);                            /* too long without a poll */
    poll_after_stall = eth10_poll(&e);
    done = 0x600D;
    return 0;
}
