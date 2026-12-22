/* Feasibility test: one 10BASE-T frame from C. 20 Mbaud half-bits = PERIOD 3 at 60 MHz.
 * Port 0 = TD+, port 1 = TD- (inverse); both start in the same cycle; idle = both low. */
#include "metronome.h"
#define N 72                                    /* preamble 8 + header 14 + payload 46 + FCS 4 */
volatile uint32_t late, t_start, done;
static uint8_t frame[N];
static uint32_t enc[N / 2];
static const uint8_t man4[16] = {               /* 4 data bits -> 8 half-bits, LSB first: 1 = 01 */
#define B(b) ((b) ? 2 : 1)
#define M4(x) (B((x)&1) | B((x)>>1&1) << 2 | B((x)>>2&1) << 4 | B((x)>>3&1) << 6)
    M4(0), M4(1), M4(2), M4(3), M4(4), M4(5), M4(6), M4(7),
    M4(8), M4(9), M4(10), M4(11), M4(12), M4(13), M4(14), M4(15) };
int main(void) {
    for (unsigned i = 0; i < 7; i++) frame[i] = 0x55;
    frame[7] = 0xD5;
    for (unsigned i = 8; i < 14; i++) frame[i] = 0xFF;            /* broadcast */
    static const uint8_t src[8] = {0x02, 'M', 'E', 'T', 'R', 'O', 0x88, 0xB5};
    for (unsigned i = 0; i < 8; i++) frame[14 + i] = src[i];
    static const char msg[] = "Hello from Metronome";
    for (unsigned i = 0; i < sizeof msg - 1; i++) frame[22 + i] = msg[i];
    uint32_t crc = ~0u;
    for (unsigned i = 8; i < N - 4; i++) {
        crc ^= frame[i];
        for (unsigned k = 0; k < 8; k++) crc = crc >> 1 ^ (crc & 1 ? 0xEDB88320u : 0);
    }
    crc = ~crc;
    for (unsigned i = 0; i < 4; i++) frame[N - 4 + i] = crc >> 8 * i;
    for (unsigned i = 0; i < N; i += 2)
        enc[i / 2] = man4[frame[i] & 15] | man4[frame[i] >> 4] << 8 |
                     man4[frame[i + 1] & 15] << 16 | (uint32_t)man4[frame[i + 1] >> 4] << 24;
    for (unsigned k = 0; k < 2; k++)
        mt_port_setup(k, MT_CFG_PINS(MT_PIN_UO(k), MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST, 3, 32);
    uint32_t t = MT_NOW + 400;
    mt_port_start_at(0, t);
    mt_port_start_at(1, t);
    for (unsigned i = 0; i < N / 2; i++) { uint32_t w = enc[i]; mt_port_put(0, w); mt_port_put(1, ~w); }
    mt_port_put(0, 0x3F);                       /* end of frame: TD+ high for 300 ns, then idle */
    mt_port_put(1, 0);
    while (mt_port_busy(0) || mt_port_busy(1)) ;
    late = mt_port_late(0) | mt_port_late(1); t_start = t; done = 1;
    return 0;
}
