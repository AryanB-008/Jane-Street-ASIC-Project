/* I2C controller on two timed ports (open-drain SCL and SDA on uio pins).
 *
 * How the bus is built from timed-port features (details in sw/lib/i2c.c):
 * - Port "scl" shifts the clock as data: each SCL period is `sub` sub-bits of Q = period/sub
 *   cycles, `low` of them low and the rest high, three SCL periods per 32-bit word, three
 *   words per byte (9 clocks). Its rest level (OUT_AT) holds SCL low between bytes and
 *   releases it for START/STOP. It also reads SCL back, so a slave holding SCL low (clock
 *   stretching, or a stuck bus) is detected.
 * - Port "sda" shifts the 9 bits of a byte (8 data + ACK) with period P, started by START_AT
 *   exactly `sda_delay` cycles after the SCL port: every SDA change falls inside the SCL low
 *   phase (hold = sda_delay, setup = low time - sda_delay), and the bit is sampled
 *   sda_delay + period/2 after SCL fell, inside the SCL high phase. The 9th sampled bit is
 *   the ACK. The presets leave room for slow (RC) rises of both lines: see sw/lib/i2c.c.
 * - START, repeated START and STOP are OUT_AT level changes on SDA and SCL at exact cycles.
 * Both ports are open-drain: a 0 pulls low, a 1 releases (the pull-up makes it high).
 */
#ifndef I2C_H
#define I2C_H

#include <stdint.h>

/* Return codes (negative = error) */
#define I2C_OK          0
#define I2C_NACK_ADDR  (-1)   /* nobody acknowledged the address */
#define I2C_NACK_DATA  (-2)   /* a written data byte was not acknowledged */
#define I2C_ERR_BUS    (-3)   /* bus not free at START, SDA read back wrong (another driver),
                                 or SCL held low by someone (clock stretching is not supported) */
#define I2C_ERR_LATE   (-4)   /* the CPU missed a scheduled cycle (timing not guaranteed) */

enum i2c_speed { I2C_100K, I2C_400K, I2C_SIM };

typedef struct {
    unsigned port_scl, port_sda;  /* two timed ports (0..3) */
    unsigned scl_pin, sda_pin;    /* GPIO pin numbers; must be uio pins (MT_PIN_UIO(n)) */
    uint32_t period;              /* SCL period P in cycles (multiple of `sub`) */
    uint32_t sub;                 /* sub-bits per SCL period (2..10) */
    uint32_t q;                   /* cycles per sub-bit: must be period / sub (kept as a
                                     field so the driver needs no division routine) */
    uint32_t low;                 /* sub-bits with SCL low (1..sub-1) */
    uint32_t sda_delay;           /* cycles from SCL falling to the SDA change */
    uint32_t t_cond;              /* START/STOP setup and hold, and bus free time (cycles) */
    /* driver state */
    uint32_t scl_word;            /* SCL pattern word (3 clocks) */
    uint32_t byte_len;            /* 9 * period */
    uint32_t t;                   /* earliest start of the next byte (SCL is low) */
    uint32_t sda_free;            /* end of the last SDA bit */
    uint32_t bus_free;            /* earliest next START after a STOP */
    unsigned sda_held;            /* SDA rest level is 0 (after START), release it */
    unsigned in_xfer;             /* between START and STOP */
} i2c_t;

/* Set up the two ports with timing for `speed` (100 kHz / 400 kHz at MT_F_CLK, or a fast
 * setting for simulation). Timing fields can be changed afterwards, before the first call. */
void i2c_init(i2c_t *b, unsigned port_scl, unsigned port_sda, unsigned scl_pin,
              unsigned sda_pin, enum i2c_speed speed);
void i2c_apply(i2c_t *b);   /* (re)configure the ports after changing timing fields */

/* Bus conditions. i2c_start() makes a repeated START when called inside a transfer. */
int i2c_start(i2c_t *b);
int i2c_stop(i2c_t *b);      /* returns once the STOP is on the bus */
/* One byte. write: I2C_OK on ACK, 1 on NACK, < 0 on error. read: the byte (0..255) or < 0;
 * ack = 1 to acknowledge (more bytes wanted), 0 to NACK the last byte. */
int i2c_write_byte(i2c_t *b, uint8_t v);
int i2c_read_byte(i2c_t *b, int ack);

/* Whole transfers (START ... STOP). addr is the 7-bit address. */
int i2c_write(i2c_t *b, unsigned addr, const uint8_t *data, unsigned n);
int i2c_read(i2c_t *b, unsigned addr, uint8_t *data, unsigned n);
/* Write `nw` bytes, repeated START, read `nr` bytes (e.g. register / EEPROM random read). */
int i2c_write_read(i2c_t *b, unsigned addr, const uint8_t *w, unsigned nw, uint8_t *r,
                   unsigned nr);

#endif
