/* Port loopback: port 0 shifts words out on uo_out[2] and reads the same pin back.
 * Also: a timed OUT_AT pulse on uo_out[3] and a CRC32 over the sent bytes. */
#include "metronome.h"

volatile uint32_t got[4];
volatile uint32_t crc;
volatile uint32_t pulse_late;

int main(void) {
    mt_port_cfg_t c = { .out_pin = MT_PIN_UO(2), .in_pin = MT_PIN_UO(2), .clk_pin = MT_PIN_NONE,
                        .period = 6, .width = 8, .lsb_first = 1, .idle_level = 1 };
    mt_port_config(0, &c);
    mt_crc_config(0, 32, 0x04C11DB7u, 1, 1, 0xFFFFFFFFu);
    static const uint8_t msg[4] = { 0x31, 0x32, 0x33, 0x34 };
    for (unsigned i = 0; i < 4; i++)
        mt_port_put(0, msg[i]);
    for (unsigned i = 0; i < 4; i++)
        got[i] = mt_port_get(0);
    crc = mt_crc_value(0) ^ 0xFFFFFFFFu;

    mt_port_cfg_t p = { .out_pin = MT_PIN_UO(3), .in_pin = MT_PIN_NONE, .clk_pin = MT_PIN_NONE,
                        .period = 2, .width = 1 };
    mt_port_config(1, &p);
    uint32_t t = mt_now() + 200;
    mt_port_out_at(1, 1, t);
    mt_port_out_at(1, 0, t + 100);
    pulse_late = mt_port_late(1);
    return 0;
}
