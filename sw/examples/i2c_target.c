/* I2C target (device) on one external-clock port (Plan 3, Task 3): answers address `my_addr`
 * with a 16-byte register file, like a typical sensor or EEPROM:
 *   write: START, addr+W, ptr, data, data, ... STOP         (regs[ptr++] = data)
 *   read:  START, addr+W, ptr, Sr, addr+R, data.., NACK, STOP  (or START, addr+R, ... from ptr)
 * Other addresses get a NACK.
 *
 * Pins: SDA = uio[0], SCL = uio[1], both open-drain (shared with the controller, pull-ups on
 * the board). Port 0: out = in = SDA, clock = SCL, with
 *   MT_CFG_EXTCLK  shift on SCL edges: sample SDA on SCL rising, drive on SCL falling (mode 0);
 *   MT_CFG_FRAME   SDA changing while SCL is high = START (STATUS bit) / STOP, aborts the word;
 *   MT_CFG_CLK_OUT + MT_CFG_OPEN_DRAIN: clock stretching. After a falling SCL edge that leaves
 *                  the port without a word the port holds SCL low, so the C code never misses
 *                  a bit; queueing the next word lets SCL go PERIOD/2 + 1 cycles after the
 *                  first bit is on SDA (data set-up time).
 * Word sizes (WIDTH only changes while the port is idle, i.e. while it stretches SCL):
 *   address byte: 8 bits (released), then the C code decides ACK/NACK as a 1-bit word;
 *   written bytes: 9-bit words 0x1FE (8 bits released + ACK), queued one ahead;
 *   read bytes:    9-bit words (data << 1) | 1 (the controller's ACK/NACK comes back in bit 0).
 * The program serves `transactions` STOPs, then returns (ebreak). */
#include "metronome.h"

#define PORT 0u
#define SDA MT_PIN_UIO(0)
#define SCL MT_PIN_UIO(1)

volatile uint32_t my_addr = 0x42;
volatile uint32_t transactions = 4;
volatile uint32_t period = 40;              /* stretch release: PERIOD/2 + 1 cycles of set-up */
uint8_t regs[16] = {0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87,
                    0x98, 0xA9, 0xBA, 0xCB, 0xDC, 0xED, 0xFE, 0x0F};
volatile uint32_t ptr, n_start, n_stop, n_nack, n_written, n_read, ready;
uint8_t seen[64];                           /* every byte received (addresses, data) */
volatile uint32_t n_seen;

static void put(uint32_t w) { mt_port_put(PORT, w); }

/* WIDTH may change only while the port is idle (it then stretches SCL). */
static void width(uint32_t w) {
    while (!mt_port_idle(PORT))
        ;
    MT_PORT_WIDTH(PORT) = w;
}

static void log_byte(uint32_t b) {
    if (n_seen < sizeof seen)
        seen[n_seen] = (uint8_t)b;
    n_seen++;
}

/* The next received word, or -1 when a START or STOP came first (its flag stays set). */
static int32_t next_word(void) {
    for (;;) {
        uint32_t s = MT_PORT_STATUS(PORT);
        if (s & (7u << 3))
            return (int32_t)MT_PORT_RX(PORT);
        if (s & (MT_STATUS_START | MT_STATUS_STOP))
            return -1;
    }
}

/* Let SCL go with SDA released: the controller ends with STOP or a repeated START. */
static void release(void) {
    width(9);
    put(0x1FF);
}

static void transaction(void) {
    while (mt_port_rx_count(PORT))
        (void)MT_PORT_RX(PORT);
    width(8);
    put(0xFF);                                  /* clocks the address byte in */
    int32_t a = next_word();
    if (a < 0)
        return;
    log_byte((uint32_t)a);
    width(1);
    if (((uint32_t)a >> 1 & 0x7Fu) != my_addr) {
        put(1);                                 /* NACK */
        n_nack++;
        if (next_word() >= 0)
            release();
        return;
    }
    put(0);                                     /* ACK */
    if (next_word() < 0)
        return;
    width(9);
    if (!((uint32_t)a & 1u)) {                  /* controller writes */
        int first = 1;
        put(0x1FE);
        for (;;) {
            int32_t d = next_word();
            if (d < 0)
                return;                         /* STOP / repeated START aborted the word */
            put(0x1FE);                         /* the next byte (or released for a STOP) */
            uint32_t b = ((uint32_t)d >> 1) & 0xFFu;
            log_byte(b);
            if (first) {
                ptr = b & 15u;
                first = 0;
            } else {
                regs[ptr] = (uint8_t)b;
                ptr = (ptr + 1u) & 15u;
                n_written++;
            }
        }
    }
    for (;;) {                                  /* controller reads */
        put((uint32_t)regs[ptr] << 1 | 1u);
        ptr = (ptr + 1u) & 15u;
        n_read++;
        int32_t k = next_word();
        if (k < 0)
            return;
        if (k & 1) {                            /* NACK: last byte */
            release();
            return;
        }
    }
}

int main(void) {
    mt_port_setup(PORT, MT_CFG_PINS(SDA, SDA, SCL) | MT_CFG_IDLE_HIGH | MT_CFG_CLK_OUT |
                  MT_CFG_OPEN_DRAIN | MT_CFG_EXTCLK | MT_CFG_FRAME, period, 8);
    ready = 1;
    mt_gpio_set(1u << 6);                      /* uo_out[6]: ready (for the test bench) */
    uint32_t stops = 0;
    while (stops < transactions) {
        uint32_t s = MT_PORT_STATUS(PORT);
        if (s & MT_STATUS_STOP) {
            MT_PORT_STATUS(PORT) = MT_STATUS_STOP;
            stops++;
            n_stop++;
            continue;
        }
        if (s & MT_STATUS_START) {
            MT_PORT_STATUS(PORT) = MT_STATUS_START;
            n_start++;
            transaction();
        }
    }
    return 0;
}
