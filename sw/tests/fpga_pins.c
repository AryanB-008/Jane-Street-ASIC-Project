/* Pin check for the FPGA wrapper (fpga/sim/test_fpga.py): drives uo_out[6:0] and uio[3:0]
 * (uio[7:4] stay inputs), then records what GPIO_IN sees, twice with different patterns. */
#include "metronome.h"

volatile uint32_t seen1, seen2;

int main(void) {
    mt_gpio_set_oe(0x0Fu);                       /* uio[3:0] outputs, uio[7:4] inputs */
    mt_gpio_write(0x2Au | (0x5u << 7));          /* uo_out[6:0] = 0101010, uio[3:0] = 0101 */
    mt_wait_until(mt_now() + 20);                /* past the input synchronizers */
    seen1 = mt_gpio_read();
    mt_gpio_write(0x55u | (0xAu << 7));          /* uo_out[6:0] = 1010101, uio[3:0] = 1010 */
    mt_wait_until(mt_now() + 20);
    seen2 = mt_gpio_read();
    return 0;
}
