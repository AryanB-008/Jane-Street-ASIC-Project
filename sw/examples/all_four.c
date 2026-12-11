/* Four protocols at once (Plan 2, Task 8): UART, SPI flash, I2C EEPROM and a timed blink,
 * each on its own hardware thread and its own pins, all running at the same time.
 *
 *   thread 0 (main)  UART   : sends a banner, then echoes `echo_n` received bytes.
 *   thread 1         SPI    : NOR flash JEDEC ID, write enable, page program, status
 *                             polling, read back (like spi_flash.c).
 *   thread 2         I2C    : 24C02 EEPROM page write, acknowledge polling, random read
 *                             (like i2c_eeprom.c).
 *   thread 3         blink  : toggles a pin every `blink_half` cycles, `blink_n` times.
 *
 * Port budget (4 timed ports). The drivers need 2 (UART: TX + RX port) + 1 (SPI) + 2 (I2C) = 5
 * ports, plus a pin for SPI CS# and one for the blink, so two roles move off the ports:
 *   port 0  UART    out = TX uo_out[0], in = RX uio[2]. TX: the FIFO shifts the frames.
 *                   RX: the same port's WAIT watcher timestamps the start bit's falling
 *                   edge E in hardware; the thread then samples each bit itself at
 *                   E + P/2 + (i+1)*P with mt_wait_until() + GPIO_IN (the core's timing is
 *                   exact, so no second port is needed; only the sample happens a fixed few
 *                   cycles after the ideal point, fine for P >= ~40).
 *   port 1  SPI     SCK uo_out[1], MOSI uo_out[2], MISO uio[3]. CS# uo_out[3] by GPIO_OUT.
 *   port 2  I2C SCL uio[1] (open-drain)
 *   port 3  I2C SDA uio[0] (open-drain)
 *   GPIO    blink on uio[4] as an open-drain (LED-to-VCC) output: GPIO_OUT bit stays 0 and
 *           the thread toggles GPIO_OE (1 = pin pulled low = LED on, 0 = released).
 * GPIO_OUT and GPIO_OE are whole registers with no set/clear aliases, so two threads doing
 * read-modify-write on one of them could lose each other's update. Here each register has a
 * single writer: GPIO_OUT only the SPI thread (CS#), GPIO_OE only the blink thread.
 *
 * Thread independence: every thread waits until the common start cycle `t_start` and from
 * then on depends only on its own instructions and its own pins, so each protocol's
 * waveform is identical to the cycle whether the others run or not. `run_mask` (bit h =
 * thread h does its job) lets the test bench run each one alone and compare.
 * The host may patch the settings below in DMEM after loading and before starting. */
#include "metronome.h"
#include "spi.h"
#include "i2c.h"

volatile uint32_t run_mask = 0xF;
volatile uint32_t t_start;                     /* common start cycle, set by main */

/* ---- UART (thread 0) */
#define U_PORT 0u
#define U_TX MT_PIN_UO(0)
#define U_RX MT_PIN_UIO(2)
volatile uint32_t uart_period = 64;            /* cycles per bit */
volatile uint32_t echo_n = 8;                  /* bytes to echo */
static const char banner[] = "4 at once\r\n";
uint8_t echo_buf[16];
volatile uint32_t uart_errors;                 /* stop bits seen low */
volatile uint32_t uart_done;

/* ---- SPI flash (thread 1) */
volatile uint32_t spi_period = 8;
/* PAGE PROGRAM at 0x000120: command, 24-bit address, 16 data bytes */
static const uint8_t flash_prog[20] = { 0x02, 0x00, 0x01, 0x20, 'M', 'e', 't', 'r', 'o', 'n',
                                        'o', 'm', 'e', ' ', 'S', 'P', 'I', '!', 0, 1 };
static const uint8_t flash_read[4] = { 0x03, 0x00, 0x01, 0x20 };
static const uint8_t rdid = 0x9F, wren = 0x06, rdsr = 0x05;
uint8_t jedec[3];
uint8_t flash_rb[16];
volatile uint32_t flash_polls, spi_done;

/* ---- I2C EEPROM (thread 2) */
#define EEPROM 0x50u
static const uint8_t page[9] = { 0x10, 0xA5, 0x5A, 0x00, 0xFF, 0x12, 0x34, 0x80, 0x01 };
uint8_t ee_rb[8];
volatile int32_t ee_write, ee_poll, ee_read;
volatile uint32_t ee_polls, i2c_done;

/* ---- blink (thread 3) */
#define BLINK_UIO 4u
volatile uint32_t blink_half = 1000, blink_n = 40;
volatile uint32_t blink_done;

/* Does this thread run its protocol? (Threads that do not just stop.) */
static int enabled(void) { return (run_mask >> mt_hartid()) & 1u; }

static void uart_main(void) {
    if (!enabled())
        return;
    uint32_t P = uart_period;
    /* 10-bit frames (start, 8 data, stop), LSB first, idle high */
    mt_port_setup(U_PORT, MT_CFG_PINS(U_TX, U_RX, MT_PIN_NONE) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH, P, 10);
    mt_wait_until(t_start);
    for (const char *s = banner; *s; s++)
        mt_port_put(U_PORT, (uint32_t)(uint8_t)*s << 1 | 0x200u);   /* start 0, stop 1 */
    unsigned n = echo_n, errs = 0;
    MT_PORT_WAIT(U_PORT) = MT_WAIT_FALL;       /* RX idles high: fires at the start edge */
    for (unsigned i = 0; i < n; i++) {
        uint32_t t = MT_PORT_EVENT(U_PORT) + P + (P >> 1), v = 0;
        for (unsigned b = 0; b < 8; b++) {      /* data bits, LSB first, mid-bit */
            mt_wait_until(t);
            v |= ((mt_gpio_read() >> U_RX) & 1u) << b;
            t += P;
        }
        /* Arm for the next start edge already now, in the last data bit: a falling edge can
         * only come from the next start bit (data bit 7 -> stop bit is a rise or no change).
         * Arming after the stop-bit sample would leave only P/2 minus the loop time, and a
         * late arm would shift every later byte's sampling. */
        MT_PORT_WAIT(U_PORT) = MT_WAIT_FALL;
        mt_wait_until(t);                       /* mid stop bit */
        if (!((mt_gpio_read() >> U_RX) & 1u))
            errs++;
        echo_buf[i & 15u] = (uint8_t)v;
        mt_port_put(U_PORT, v << 1 | 0x200u);
    }
    while (mt_port_busy(U_PORT))
        ;
    uart_errors = errs;
    uart_done = 1;
}

#define CS_BIT (1u << MT_PIN_UO(3))

/* One flash command: CS# low, ntx bytes out, nrx bytes in, CS# high. CS# is written as the
 * whole GPIO_OUT register: this thread is its only writer, so no read-modify-write (and
 * spi_select()/spi_deselect(), with their by-port CS# option, are not linked in). */
static void spi_cmd(spi_t *s, const uint8_t *tx, unsigned ntx, uint8_t *rx, unsigned nrx) {
    mt_gpio_write(0);
    spi_transfer(s, tx, 0, ntx);
    spi_transfer(s, 0, rx, nrx);
    while (mt_port_busy(s->port))
        ;
    mt_gpio_write(CS_BIT);
}

static void spi_main(void) {
    if (!enabled())
        return;
    spi_t s;
    mt_gpio_write(CS_BIT);
    s.port = 1;
    s.sck_pin = MT_PIN_UO(1);
    s.mosi_pin = MT_PIN_UO(2);
    s.miso_pin = MT_PIN_UIO(3);
    spi_set_mode(&s, 0, spi_period);                       /* mode 0 */
    mt_wait_until(t_start);
    spi_cmd(&s, &rdid, 1, jedec, 3);                       /* JEDEC ID */
    spi_cmd(&s, &wren, 1, 0, 0);                           /* WRITE ENABLE */
    spi_cmd(&s, flash_prog, sizeof flash_prog, 0, 0);      /* PAGE PROGRAM */
    uint8_t sr;
    unsigned polls = 0;
    do {                                                   /* READ STATUS until WIP = 0 */
        spi_cmd(&s, &rdsr, 1, &sr, 1);
        polls++;
    } while (sr & 1u);
    flash_polls = polls;
    spi_cmd(&s, flash_read, sizeof flash_read, flash_rb, sizeof flash_rb);   /* READ */
    spi_done = 1;
}

static void i2c_main(void) {
    if (!enabled())
        return;
    i2c_t bus;
    i2c_init(&bus, 2, 3, MT_PIN_UIO(1), MT_PIN_UIO(0), I2C_SIM);
    mt_wait_until(t_start);
    ee_write = i2c_write(&bus, EEPROM, page, sizeof page);
    unsigned n = 0;
    int r;
    while ((r = i2c_write(&bus, EEPROM, 0, 0)) == I2C_NACK_ADDR && n < 1000)
        n++;
    ee_polls = n;
    ee_poll = r;
    ee_read = i2c_write_read(&bus, EEPROM, page, 1, ee_rb, 8);   /* random + sequential */
    i2c_done = 1;
}

static void blink_main(void) {
    if (!enabled())
        return;
    uint32_t t = t_start, half = blink_half, oe = 0;
    for (unsigned i = blink_n; i; i--) {
        t += half;
        mt_wait_until(t);
        oe ^= 1u << BLINK_UIO;
        mt_gpio_set_oe(oe);
    }
    blink_done = 1;
}

int main(void) {
    t_start = mt_now() + 2000;                 /* after every thread has set up its port */
    mt_thread_start(1, spi_main);
    mt_thread_start(2, i2c_main);
    mt_thread_start(3, blink_main);
    uart_main();
    return 0;
}
