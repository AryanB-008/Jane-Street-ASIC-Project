/* Shared port setup (see mt_port_setup() in include/metronome.h). */
#include "metronome.h"

void mt_port_setup(unsigned k, uint32_t cfg, uint32_t period, uint32_t width) {
    MT_PORT_PERIOD(k) = period;
    MT_PORT_WIDTH(k) = width;
    MT_PORT_CFG(k) = cfg | 1u << 31;
    mt_port_clear_flags(k);
}
