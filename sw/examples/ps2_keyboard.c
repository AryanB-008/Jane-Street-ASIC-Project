/* PS/2 keyboard host: CLK uio[0], DATA uio[1] (open-drain, external pull-ups); ports 0
 * (clock) and 1 (data).
 *   1. read `n_codes` scan codes the keyboard sends by itself; a byte with a parity error is
 *      answered with 0xFE (resend) and read again;
 *   2. 0xED set LEDs + `leds`  (keyboard answers 0xFA to each);
 *   3. 0xF2 read ID            (0xFA, then 0xAB 0x83);
 *   4. 0xEE echo               (0xEE);
 *   5. 0xFF reset              (0xFA, then 0xAA after its self test).
 * Results stay in DMEM. The host may change the settings below after loading. */
#include "ps2.h"

#define MAX_CODES 16u

volatile uint32_t n_codes = 4, leds = 0x05;
volatile int32_t codes[MAX_CODES];
volatile uint32_t parity_errors, resends;
volatile int32_t ans_ed, ans_leds, ans_f2[3], ans_ee, ans_ff[2];
volatile uint32_t frame_cycles;            /* first to 11th falling CLK edge of a frame */
volatile uint32_t write_cycles;            /* the same for our last command (0xFF) */
volatile uint32_t done;                    /* 0x600D at the end */

int main(void) {
    ps2_t p;
    ps2_init(&p, 0, 1, MT_PIN_UIO(0), MT_PIN_UIO(1));
    unsigned n = 0;
    while (n < n_codes && n < MAX_CODES) {
        int c = ps2_read(&p, 0);
        if (c == PS2_ERR_PARITY) {
            parity_errors++;
            if (ps2_write(&p, 0xFE) == PS2_OK)       /* ask the keyboard to resend */
                resends++;
            continue;
        }
        codes[n++] = c;
    }
    frame_cycles = p.t_last - p.t_first;
    const unsigned to = 200;                       /* 20 ms for an answer */
    ans_ed = ps2_command(&p, 0xED, to);
    ans_leds = ps2_command(&p, (uint8_t)leds, to);
    ans_f2[0] = ps2_command(&p, 0xF2, to);
    ans_f2[1] = ps2_read(&p, to);
    ans_f2[2] = ps2_read(&p, to);
    ans_ee = ps2_command(&p, 0xEE, to);
    ans_ff[0] = ps2_command(&p, 0xFF, to);
    write_cycles = p.t_last - p.t_first;
    ans_ff[1] = ps2_read(&p, 10000);               /* self test: up to 1 s */
    done = 0x600D;
    return 0;
}
