/* A USB low-speed keyboard: plug it in and it types a line of text.
 * D+ on uio[0], D- on uio[1] (series resistors, 1.5 kOhm from D- to 3.3 V: this is what tells
 * the PC that a low-speed device is there). The PC's Caps/Num Lock state appears in leds. */
#include "usb_ls.h"

static const uint8_t dev[18] = {18, 1, 0x10, 0x01, 0, 0, 0, 8, 0x09, 0x12, 0x01, 0x00,
                                0x00, 0x01, 1, 2, 0, 1};       /* 1209:0001 = pid.codes test ID */
static const uint8_t report[] = {                               /* HID boot keyboard */
    0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x08, 0x81, 0x02, 0x95, 0x01, 0x75, 0x08, 0x81, 0x01, 0x95, 0x05, 0x75, 0x01,
    0x05, 0x08, 0x19, 0x01, 0x29, 0x05, 0x91, 0x02, 0x95, 0x01, 0x75, 0x03, 0x91, 0x01, 0x95, 0x06,
    0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07, 0x19, 0x00, 0x29, 0x65, 0x81, 0x00, 0xC0};
static const uint8_t cfg[34] = {
    9, 2, 34, 0, 1, 1, 0, 0x80, 25,                             /* bus powered, 50 mA */
    9, 4, 0, 0, 1, 3, 1, 1, 0,                                  /* HID, boot, keyboard */
    9, 0x21, 0x11, 0x01, 0, 1, 0x22, sizeof report, 0,
    7, 5, 0x81, 3, 8, 0, 10};                                   /* EP1 IN, 8 bytes, 10 ms */
static const uint8_t s0[] = {4, 3, 9, 4};
static const uint8_t s1[] = {20, 3, 'M', 0, 'e', 0, 't', 0, 'r', 0, 'o', 0, 'n', 0, 'o', 0, 'm', 0, 'e', 0};
static const uint8_t s2[] = {18, 3, 'K', 0, 'e', 0, 'y', 0, 'b', 0, 'o', 0, 'a', 0, 'r', 0, 'd', 0};
static const uint8_t *const strings[] = {s0, s1, s2};
static const usb_descriptors_t descriptors = {
    .device = dev, .config = cfg, .hid_report = report, .strings = strings,
    .config_len = sizeof cfg, .hid_report_len = sizeof report, .n_strings = 3, .hid_offset = 18};

char text[32] = "hello from metronome\n";
volatile uint32_t typed;                                        /* characters sent */

static void keyboard(void) {
    uint8_t r[8] = {0};
    for (;;) {
        while (!usb_configured)
            ;
        for (const char *s = text; *s && usb_configured; s++) {
            r[2] = *s == ' ' ? 0x2C : *s == '\n' ? 0x28 : (uint8_t)(*s - 'a' + 4);
            if (!usb_send(r, 8))
                break;
            r[2] = 0;                                           /* key up */
            usb_send(r, 8);
            typed++;
        }
        while (usb_configured)                                  /* once per plug-in */
            ;
    }
}

int main(void) {
    usb_init(MT_PIN_UIO(0), MT_PIN_UIO(1), &descriptors);
    mt_thread_start(1, usb_control);
    mt_thread_start(2, keyboard);
    usb_bus();
}
