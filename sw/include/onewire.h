/* 1-Wire controller (bus master) on one timed port, standard speed. Plain C over metronome.h.
 *
 * The bus pin is a uio pin in open-drain mode (a 0 pulls the line low, a 1 lets the external
 * pull-up make it high). Everything is timed by the port, never by instruction counts:
 *
 * Time slot = 14 sub-bits of q cycles (q = 300 = 5 us at 60 MHz), sent LSB first:
 *     write 1 / read : 1 sub-bit low, 13 released     tLOW1 = 5 us   (spec 1..15 us)
 *     write 0        : 13 sub-bits low, 1 released    tLOW0 = 65 us  (spec 60..120 us)
 *     slot           : 70 us (spec 60..120 us), recovery after write 0: 5 us (spec >= 1 us)
 *   The port samples the line in the middle of every sub-bit; a read slot's bit is the sample
 *   of sub-bit 2, 12.5 us after the slot starts (the device's data is valid for 15 us).
 *   The device samples a write slot 15..60 us after the falling edge: a write-0 line is low
 *   and a write-1 line high during that whole window.
 *   The slots of one call follow each other with no gap (the next word is queued while the
 *   current slot shifts).
 * Reset: OUT_AT pulls the line low for t_rstl (500 us, spec >= 480) and releases it at an
 *   exact cycle R. The port's WAIT watcher then gives the exact cycle the presence pulse
 *   starts (looked for from R + 5 us to R + 70 us) and ends. The first slot after a reset
 *   starts at R + t_rsth (500 us, spec >= 480).
 * CRC8 (Dallas/Maxim, x^8 + x^5 + x^4 + 1, LSB first): ow_crc8() in software, or
 *   ow_crc8_hw() on the CRC unit of a spare port (the bus port's own CRC unit cannot be used:
 *   it would see all 14 sub-bits of every slot, not one bit per slot).
 */
#ifndef ONEWIRE_H
#define ONEWIRE_H

#include <stdint.h>
#include "metronome.h"

#define OW_OK            0
#define OW_NO_DEVICE   (-1)   /* no presence pulse after reset */
#define OW_ERR_BUS     (-2)   /* line low when it should be high (short, or stuck device) */
#define OW_ERR_LATE    (-3)   /* the CPU missed a scheduled cycle */
#define OW_ERR_CRC     (-4)   /* CRC8 of the data read does not match */

/* ROM commands and DS18B20 function commands */
enum { OW_READ_ROM = 0x33, OW_MATCH_ROM = 0x55, OW_SKIP_ROM = 0xCC, OW_SEARCH_ROM = 0xF0,
       DS18B20_CONVERT_T = 0x44, DS18B20_READ_SCRATCHPAD = 0xBE,
       DS18B20_WRITE_SCRATCHPAD = 0x4E };

typedef struct {
    unsigned port, pin;     /* timed port, GPIO pin (must be a uio pin: MT_PIN_UIO(n)) */
    uint32_t q;             /* cycles per sub-bit (slot = 14 sub-bits) */
    uint32_t t_rstl;        /* reset low time, cycles */
    uint32_t t_rsth;        /* release of reset -> first slot, cycles */
    uint32_t t_pd_arm;      /* release -> start looking for the presence pulse, cycles */
    uint32_t pd_window;     /* how long to look, in sub-bits (timeout of the watcher) */
    uint32_t pd_max;        /* longest presence pulse accepted, in sub-bits */
    /* state and the last reset's measurements (absolute cycles) */
    uint32_t t;             /* earliest start of the next slot */
    uint32_t t_release;     /* reset released */
    uint32_t t_pd_fall, t_pd_rise;   /* presence pulse start / end (0 if none) */
} ow_t;

void ow_init(ow_t *b, unsigned port, unsigned pin);   /* 60 MHz standard-speed presets */
void ow_apply(ow_t *b);

/* Reset pulse and presence detect: OW_OK (a device answered), OW_NO_DEVICE, or an error. */
int ow_reset(ow_t *b);
/* n (1..32) time slots back to back, bit i of `bits` in slot i (1 = write-1 or read slot).
 * Returns the bits read (bit i = line level in slot i), or < 0 on an error. */
int32_t ow_slots(ow_t *b, uint32_t bits, unsigned n);
int ow_write_byte(ow_t *b, unsigned v);          /* OW_OK or error */
int ow_read_byte(ow_t *b);                       /* 0..255 or error */
int ow_read_bit(ow_t *b);                        /* 0, 1 or error */
int ow_read(ow_t *b, uint8_t *buf, unsigned n);  /* OW_OK or error */
int ow_write(ow_t *b, const uint8_t *buf, unsigned n);

/* reset + READ ROM: 8 bytes into rom, checked with the CRC (byte 7). */
int ow_read_rom(ow_t *b, uint8_t rom[8]);
/* reset + MATCH ROM rom (or SKIP ROM if rom == 0): the device is ready for a function. */
int ow_select(ow_t *b, const uint8_t *rom);

uint8_t ow_crc8(const uint8_t *buf, unsigned n);
/* Same CRC on the CRC unit of `port` (which must be otherwise unused: it is set up with no
 * pins and shifts the bytes out to nowhere, 2 cycles per bit). */
uint8_t ow_crc8_hw(unsigned port, const uint8_t *buf, unsigned n);

#endif
