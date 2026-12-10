/* SPI NOR flash demo: read the JEDEC ID, write-enable, page-program a few bytes, poll the
 * status register until the write is done, read the bytes back. Results stay in DMEM.
 *   SCK uo_out[1], MOSI uo_out[2], CS# uo_out[3], MISO uio[1]; SPI on port 0.
 *   CS# by GPIO, or (cs_by_port = 1) by port 1's OUT_AT on an exact cycle.
 * The host may change the settings and the data below after loading and before starting. */
#include "spi.h"

volatile uint32_t mode = 0, period = 8, cs_by_port = 0;
volatile uint32_t addr = 0x120;             /* page program start address */
volatile uint32_t len = 16;                 /* bytes to program (1..32) */
uint8_t data[32] = { 'M', 'e', 't', 'r', 'o', 'n', 'o', 'm', 'e', ' ', 'S', 'P', 'I', '!', 0, 1 };

uint8_t jedec[3];
uint8_t readback[32];
volatile uint32_t sr_after_wren;            /* status right after WRITE ENABLE (WEL = 2) */
volatile uint32_t sr_first_poll;            /* first status read after the program (WIP set) */
volatile uint32_t polls;                    /* status reads until WIP cleared */
volatile uint32_t sr_final;
volatile uint32_t match;                    /* 1 if readback == data */
volatile uint32_t done;                     /* 0x600D at the end */

static void cmd_addr(spi_t *s, uint8_t cmd, uint32_t a) {
    uint8_t b[4] = { cmd, (uint8_t)(a >> 16), (uint8_t)(a >> 8), (uint8_t)a };
    spi_transfer(s, b, 0, 4);
}

int main(void) {
    spi_t s;
    unsigned n = len > 32u ? 32u : len;
    spi_init(&s, 0, MT_PIN_UO(1), MT_PIN_UO(2), MT_PIN_UIO(1), MT_PIN_UO(3),
             cs_by_port ? 1u : MT_PIN_NONE, mode, period);

    spi_select(&s);                         /* JEDEC ID */
    spi_xfer_byte(&s, 0x9F);
    spi_transfer(&s, 0, jedec, 3);
    spi_deselect(&s);

    spi_select(&s);                         /* WRITE ENABLE */
    spi_xfer_byte(&s, 0x06);
    spi_deselect(&s);

    spi_select(&s);                         /* READ STATUS */
    spi_xfer_byte(&s, 0x05);
    sr_after_wren = spi_xfer_byte(&s, 0xFF);
    spi_deselect(&s);

    spi_select(&s);                         /* PAGE PROGRAM */
    cmd_addr(&s, 0x02, addr);
    spi_transfer(&s, data, 0, n);
    spi_deselect(&s);

    spi_select(&s);                         /* poll READ STATUS until WIP = 0 */
    spi_xfer_byte(&s, 0x05);
    uint32_t sr;
    do {
        sr = spi_xfer_byte(&s, 0xFF);
        if (polls == 0)
            sr_first_poll = sr;
        polls++;
    } while (sr & 1u);
    sr_final = sr;
    spi_deselect(&s);

    spi_select(&s);                         /* READ */
    cmd_addr(&s, 0x03, addr);
    spi_transfer(&s, 0, readback, n);
    spi_deselect(&s);

    unsigned ok = 1;
    for (unsigned i = 0; i < n; i++)
        ok &= readback[i] == data[i];
    match = ok;
    done = 0x600D;
    return 0;
}
