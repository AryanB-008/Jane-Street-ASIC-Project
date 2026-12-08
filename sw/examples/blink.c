/* Toggle uo_out[0] every 600 cycles (50 kHz square wave at 60 MHz).
 * The timing comes from mt_wait_until(), not from counting instructions: the loop body takes
 * far less than 600 cycles, and the hardware releases the wait on exactly the right cycle. */
#include "metronome.h"

int main(void) {
    uint32_t t = mt_now() + 100;
    uint32_t level = 0;
    for (;;) {
        mt_wait_until(t);
        level ^= 1u;
        mt_gpio_write(level);
        t += 600;
    }
}
