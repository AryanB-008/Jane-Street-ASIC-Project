/* SPI target (device) on an external-clock port (Plan 3, Task 3): a 16-byte register file
 * that an outside SPI controller reads and writes.
 *
 * Pins: SCK = ui_in[3], MOSI = ui_in[4], CS# = ui_in[5] (inputs), MISO = uo_out[0].
 * Port 0 runs with MT_CFG_EXTCLK: it shifts on the controller's SCK edges (mode 0..3 from
 * `mode`, MSB first, 8-bit words) instead of its own timer.
 *
 * Protocol (one CS# frame each, fixed lengths so the target always knows what comes next):
 *   write:  [0x00 | addr] [data]            -> regs[addr] = data
 *   read:   [0x80 | addr] [dummy] [data]    <- the target sends regs[addr] in the 3rd byte
 * The dummy byte gives the C code 8 SCK periods to look up the register after the command
 * byte arrived (the port pushes a received word at its last sample edge; the reply must be
 * queued before the next word's first drive edge).
 * A word is only clocked while one is queued, so the code keeps exactly the words of the
 * next frame queued: two at the start of a frame (command, second byte), the reply after a
 * read command. Between frames MISO rests low. `frames` frames are served, then main
 * returns (ebreak). Results for the test bench are in DMEM. */
#include "metronome.h"

#define PORT 0u

volatile uint32_t mode = 0;          /* SPI mode 0..3, set by the host before start */
volatile uint32_t frames = 8;        /* frames to serve */
uint8_t regs[16] = {0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87,
                    0x98, 0xA9, 0xBA, 0xCB, 0xDC, 0xED, 0xFE, 0x0F};
volatile uint32_t n_reads, n_writes, ready;
uint8_t cmds[32];                    /* every command byte seen, in order */

int main(void) {
    mt_port_setup(PORT, MT_CFG_PINS(MT_PIN_UO(0), MT_PIN_UI(4), MT_PIN_UI(3)) | MT_CFG_EXTCLK |
                  (mode >> 1 & 1u) << 18 | (mode & 1u) << 19, 8, 8);
    ready = 1;
    mt_gpio_set(1u << 6);                      /* uo_out[6]: ready (for the test bench) */
    for (uint32_t f = 0; f < frames; f++) {
        mt_port_put(PORT, 0xFF);                     /* clocks the command byte */
        mt_port_put(PORT, 0xFF);                     /* data byte, or the dummy of a read */
        uint32_t cmd = mt_port_get(PORT) & 0xFFu;
        unsigned a = cmd & 15u;
        if (f < 32)
            cmds[f] = (uint8_t)cmd;
        if (cmd & 0x80u) {
            mt_port_put(PORT, regs[a]);              /* third byte: the reply */
            (void)mt_port_get(PORT);                 /* dummy */
            (void)mt_port_get(PORT);                 /* whatever came in with the reply */
            n_reads++;
        } else {
            regs[a] = (uint8_t)mt_port_get(PORT);
            n_writes++;
        }
    }
    return 0;
}
