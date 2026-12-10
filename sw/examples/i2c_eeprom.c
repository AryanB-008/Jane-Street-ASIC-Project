/* I2C demo: a 24C02-style EEPROM at address 0x50 on SCL = uio[1], SDA = uio[0]
 * (open-drain, external pull-ups), driven by timed ports 0 (SCL) and 1 (SDA).
 *
 *  1. probe 0x51 (nobody there): expect NACK on the address
 *  2. page write: 8 bytes at word address 0x10
 *  3. acknowledge polling: address 0x50 until it ACKs again (write cycle done)
 *  4. random read of one byte at 0x13 (write word address, repeated START, read)
 *  5. current-address read of 4 bytes (continues at 0x14)
 *  6. sequential random read of 8 bytes from 0x10
 * Results are left in the variables below for the test bench to read. `speed` may be
 * patched before the program runs (0 = 100 kHz, 1 = 400 kHz, 2 = simulation speed). */
#include "metronome.h"
#include "i2c.h"

#define EEPROM 0x50u
#define MISSING 0x51u

volatile uint32_t speed = I2C_400K;
volatile int32_t res_probe, res_write, res_poll, res_random, res_current, res_seq;
volatile uint32_t polls;          /* NACKed polls before the EEPROM answered */
volatile uint8_t random_byte;
volatile uint8_t current[4];
volatile uint8_t seq[8];
volatile uint32_t ok;             /* 1: everything read back as written */
volatile uint32_t done;

static const uint8_t page[9] = { 0x10, 0xA5, 0x5A, 0x00, 0xFF, 0x12, 0x34, 0x80, 0x01 };

int main(void) {
    i2c_t bus;
    uint8_t buf[8] = { 0 };
    i2c_init(&bus, 0, 1, MT_PIN_UIO(1), MT_PIN_UIO(0), (enum i2c_speed)speed);

    res_probe = i2c_write(&bus, MISSING, 0, 0);

    res_write = i2c_write(&bus, EEPROM, page, sizeof page);

    unsigned n = 0;
    int r;
    while ((r = i2c_write(&bus, EEPROM, 0, 0)) == I2C_NACK_ADDR && n < 1000)
        n++;
    polls = n;
    res_poll = r;

    uint8_t word = 0x13;
    res_random = i2c_write_read(&bus, EEPROM, &word, 1, buf, 1);
    random_byte = buf[0];

    res_current = i2c_read(&bus, EEPROM, buf, 4);
    for (unsigned i = 0; i < 4; i++)
        current[i] = buf[i];

    res_seq = i2c_write_read(&bus, EEPROM, &page[0], 1, buf, 8);
    for (unsigned i = 0; i < 8; i++)
        seq[i] = buf[i];

    unsigned good = res_probe == I2C_NACK_ADDR && res_write == I2C_OK && res_poll == I2C_OK &&
                    res_random == I2C_OK && res_current == I2C_OK && res_seq == I2C_OK &&
                    random_byte == page[4];
    for (unsigned i = 0; i < 4; i++)
        good &= current[i] == page[5 + i];
    for (unsigned i = 0; i < 8; i++)
        good &= seq[i] == page[1 + i];
    ok = good;
    done = 1;
    return 0;
}
