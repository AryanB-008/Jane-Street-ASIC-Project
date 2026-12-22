/* USB 1.1 low-speed (1.5 Mbit/s) device in C: one control endpoint (0) and one interrupt IN
 * endpoint (1). No USB hardware: ports 0 and 1 sample D+ and D-, ports 2 and 3 drive them, and
 * C does NRZI, bit stuffing, CRC and the protocol. Needs a 60 MHz clock (40 clocks per bit).
 *
 *   thread 0: usb_bus()      never returns; real time: packets in, handshakes and data out
 *   thread 1: usb_control()  never returns; bus reset, enumeration, standard and HID requests
 *   any other thread: usb_send() for endpoint 1
 * Call usb_init() once before starting them. All four timed ports are used.
 *
 * Wiring: D+ and D- on two uio pins through series resistors, 1.5 kOhm from D- to 3.3 V. */
#ifndef USB_LS_H
#define USB_LS_H

#include "metronome.h"

#define USB_BIT 40u                     /* clocks per bit: 60 MHz / 1.5 MHz */

typedef struct {                        /* a packet ready for the wire */
    uint32_t w[8];                      /* D+, D- levels, LSB first, 32 bits each, in pairs */
    uint32_t clocks;                    /* length on the wire incl. end of packet */
    uint32_t words;                     /* D+/D- pairs used (1..4) */
    uint32_t is_data;                   /* the host answers with ACK */
} usb_packet_t;

typedef struct {
    const uint8_t *device, *config, *hid_report;
    const uint8_t *const *strings;      /* string descriptors 0..n_strings-1 */
    uint16_t config_len, hid_report_len;
    uint8_t n_strings;
    uint8_t hid_offset;                 /* of the HID descriptor in the configuration */
} usb_descriptors_t;

void usb_init(unsigned dp_pin, unsigned dm_pin, const usb_descriptors_t *d);
void usb_bus(void);
void usb_control(void);
/* Queue up to 8 bytes on endpoint 1; waits until the host took the previous ones.
 * Returns 0 if the device is not configured (or was reset while waiting). */
int usb_send(const uint8_t *data, unsigned n);

extern volatile uint32_t usb_configured;    /* configuration number, 0 before enumeration */
extern volatile uint32_t usb_address;
extern volatile uint32_t usb_out_byte;      /* last SET_REPORT byte (keyboard LEDs) */
extern volatile uint32_t usb_resets, usb_errors;    /* bus resets; bad data packets dropped */
#endif
