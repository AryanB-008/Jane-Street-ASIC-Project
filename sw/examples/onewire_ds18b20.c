/* 1-Wire demo: a DS18B20-style temperature sensor on uio[5] (open-drain, external
 * pull-up), driven by timed port 0; port 1's CRC unit double-checks the CRCs.
 *
 *  1. READ ROM: reset/presence, 0x33, 8 ROM bytes, CRC8 check (software and CRC unit)
 *  2. MATCH ROM + WRITE SCRATCHPAD: TH, TL, configuration
 *  3. SKIP ROM + CONVERT T, then read slots until the sensor answers 1 (conversion done)
 *  4. MATCH ROM + READ SCRATCHPAD: 9 bytes, CRC8 check
 *  5. MATCH ROM with a wrong ROM code (one bit flipped) + READ SCRATCHPAD: nobody answers,
 *     all bytes read 0xFF and the CRC check fails (expected)
 * Results are left in the variables below for the test bench. `pin` and `q` may be patched.
 */
#include "metronome.h"
#include "onewire.h"

volatile uint32_t pin = MT_PIN_UIO(5);
volatile uint32_t q = 300;          /* cycles per sub-bit (5 us); tests patch it to break timing */
volatile uint32_t th = 0x4B, tl = 0x46, cfg = 0x7F;    /* written in step 2 */
volatile int32_t res_rom, res_write, res_convert, res_scratch, res_wrong;
volatile uint32_t pd_fall, pd_rise, release;            /* first reset, in cycles */
volatile uint32_t polls;                                /* read slots answered 0 */
volatile uint8_t rom[8], scratch[9], wrong[9];
volatile uint32_t crc_rom_sw, crc_rom_hw, crc_sp_sw, crc_sp_hw;
volatile uint32_t done;

static void copy(volatile uint8_t *d, const uint8_t *s, unsigned n) {
    for (unsigned i = 0; i < n; i++)
        d[i] = s[i];
}

/* select + function command, then read n bytes and check their CRC (last byte) */
static int read_sp(ow_t *b, const uint8_t *code, uint8_t *buf) {
    int r = ow_select(b, code);
    if (!r)
        r = ow_write_byte(b, DS18B20_READ_SCRATCHPAD);
    if (!r)
        r = ow_read(b, buf, 9);
    if (!r && ow_crc8(buf, 8) != buf[8])
        r = OW_ERR_CRC;
    return r;
}

int main(void) {
    ow_t b;
    uint8_t code[8], buf[9];
    ow_init(&b, 0, pin);
    if (q != b.q) {
        b.q = q;
        ow_apply(&b);
    }

    /* 1 */
    res_rom = ow_read_rom(&b, code);
    pd_fall = b.t_pd_fall;
    pd_rise = b.t_pd_rise;
    release = b.t_release;
    copy(rom, code, 8);
    crc_rom_sw = ow_crc8(code, 7);
    crc_rom_hw = ow_crc8_hw(1, code, 7);

    /* 2 */
    int r = ow_select(&b, code);
    uint8_t w[4] = { DS18B20_WRITE_SCRATCHPAD, (uint8_t)th, (uint8_t)tl, (uint8_t)cfg };
    if (!r)
        r = ow_write(&b, w, 4);
    res_write = r;

    /* 3 */
    r = ow_select(&b, 0);
    if (!r)
        r = ow_write_byte(&b, DS18B20_CONVERT_T);
    unsigned n = 0;
    while (!r) {
        int v = ow_read_bit(&b);
        if (v != 0) {
            r = v < 0 ? v : OW_OK;
            break;
        }
        if (++n > 2000)
            r = OW_ERR_BUS;
    }
    polls = n;
    res_convert = r;

    /* 4 */
    res_scratch = read_sp(&b, code, buf);
    copy(scratch, buf, 9);
    crc_sp_sw = ow_crc8(buf, 8);
    crc_sp_hw = ow_crc8_hw(1, buf, 8);

    /* 5 */
    code[1] ^= 0x10;
    res_wrong = read_sp(&b, code, buf);
    copy(wrong, buf, 9);

    done = 1;
    return 0;
}
