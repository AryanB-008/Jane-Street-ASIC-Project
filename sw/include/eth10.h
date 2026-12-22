/* 10BASE-T Ethernet on timed ports: transmitter (two ports) and receiver (these two and a
 * third). Plain C over metronome.h.
 *
 * Wire: 10 Mbit/s, Manchester: a data bit is two half-bits of 50 ns, 1 = low then high,
 * 0 = high then low, each byte LSB first. 50 ns = 3 cycles at 60 MHz, so a port with
 * PERIOD 3 shifts half-bits. Port kp drives TD+, port kn the inverse words on TD-; START_AT
 * starts both on the same cycle. Between frames both pins are low (no current in the
 * transformer).
 *
 *   frame:       7 x 0x55, 0xD5, header + payload padded to 60 bytes, FCS (CRC-32), then
 *                TD+ high for 300 ns (the end-of-frame mark), then idle;
 *   gap:         at least 9.6 us before the next frame (default: 9.9 us from the last data
 *                bit, i.e. 9.6 us from the end of the end-of-frame mark);
 *   link pulse:  TD+ high for 100 ns every 16 ms while idle. The other end drops the link
 *                without them, so an idle program calls eth10_idle() or eth10_poll().
 *
 * The frame is encoded while it is sent: 16 data bits become one 32-bit port word every 96
 * cycles = 24 instructions of one thread; the loop needs 19. The threads' slots are fixed: no
 * other thread can slow it down. The FCS comes from port kn's CRC unit in a pass over the
 * buffer before the frame (16 cycles per byte; the pins stay low). Largest frame: the
 * standard's 1514 bytes + FCS; it fits in DMEM.
 *
 * A frame that starts late or a FIFO that runs dry inside it (a gap of even one cycle) is
 * reported: the end-of-frame word is given its exact start cycle, and the port's LATE flag is
 * set if the words before it did not end on that cycle.
 *
 * Receiver (eth10_recv(), same thread, nothing else runs in it meanwhile): the two ports take
 * turns to sample 32 bits each, one sample per bit (PERIOD 6) in the bit's second half, which
 * is the data bit itself. Each word is started by START_AT, so the sampling grid can move by
 * one cycle (17 ns) between two words. The third port captures edges with their cycle; one
 * edge per word tells whether the grid is still in place. That follows the clock difference two
 * Ethernet stations may have (+-200 ppm), for any frame length. A sample has 17 ns to the edges
 * on either side at best: with +-5 ns of jitter on every edge no frame was lost in simulation,
 * with +-8 ns some are (model/eth10_rx_trials.py). The FCS decides whether a frame was
 * received correctly. After a frame the program needs time to align and check it (75 us for the
 * shortest, 0.8 ms for the longest); frames that arrive meanwhile are lost.
 *
 * No carrier sense or collision detection: use a full-duplex link or one where only one end
 * talks at a time. TD+ / TD- need a line driver and a transformer, RD a transformer and a
 * line receiver that gives one logic signal, steady (low or high) when the line is idle.
 */
#ifndef ETH10_H
#define ETH10_H

#include <stdint.h>
#include "metronome.h"

#define ETH10_OK        0
#define ETH10_ERR_LATE (-1)     /* started late or ran dry: the frame on the wire is damaged */
#define ETH10_ERR_LEN  (-2)     /* length outside 14..1514; nothing was sent */
#define ETH10_ERR_FCS  (-3)     /* received something that is not a frame with a correct FCS */

#define ETH10_MIN 60u           /* shorter frames are padded to this (without FCS) */
#define ETH10_MAX 1514u         /* MAC header + 1500 bytes */
/* Buffer size for frames of up to n bytes: room for the padding, the FCS and (the send loop
 * reads one halfword ahead) 1 or 2 more. */
#define ETH10_BUF(n) ((((n) < 60 ? 60 : (n)) + 8) & ~3)
#define ETH10_ALIGN __attribute__((aligned(4)))

typedef struct {
    unsigned kp, kn;            /* ports for TD+ and TD- */
    uint32_t cfg_p, cfg_n;      /* their CFG values */
    uint32_t period;            /* cycles per half-bit: 3 */
    uint32_t gap;               /* last data bit to the next frame, default 594 (9.9 us) */
    uint32_t link;              /* link pulse spacing, default 960000 (16 ms) */
    uint32_t t_free;            /* earliest start of the next frame */
    uint32_t t_link;            /* when the next link pulse is due */
    uint32_t t_start;           /* first cycle of the last frame */
    unsigned ks, pin_rd;        /* receiver: edge-capture port and input pin */
} eth10_t;

/* Ports kp, kn and the TD+ / TD- pins (push-pull output pins). Both pins low. The fields
 * period, gap and link may be changed afterwards. */
void eth10_init(eth10_t *e, unsigned kp, unsigned kn, unsigned pin_p, unsigned pin_n);

/* Send one frame: buf = destination, source, type, payload (len = 14..1514 bytes). buf must
 * be 4-byte aligned and hold ETH10_BUF(len) bytes: padding and FCS are written behind the
 * data. Returns when the frame has left the pins: ETH10_OK or a negative error. */
int eth10_send(eth10_t *e, uint8_t *buf, unsigned len);

/* The two halves of eth10_send(), to prepare frames in advance and send them (or the same one
 * again) with the minimum gap. eth10_finish() writes padding and FCS and returns the number
 * of bytes for eth10_tx(). */
unsigned eth10_finish(eth10_t *e, uint8_t *buf, unsigned len);
int eth10_tx(eth10_t *e, const uint8_t *buf, unsigned total);

/* Idle until cycle `until`, sending the link pulses that fall due. */
void eth10_idle(eth10_t *e, uint32_t until);
/* For programs with other work to do: sends a link pulse if one is due (call it at least
 * every 8 ms). Returns 1 if it sent one, 0 if not, ETH10_ERR_LATE if the line had been silent
 * for more than 24 ms (the other end may have dropped the link). */
int eth10_poll(eth10_t *e);

/* Receiver, after eth10_init(): port ks captures the edges of pin_rd (any pin; the line
 * receiver's output). */
void eth10_rx_init(eth10_t *e, unsigned ks, unsigned pin_rd);
/* Buffer size to receive frames of up to n bytes (preamble and end of the last words too). */
#define ETH10_RX_BUF(n) (((n) + 4 + 16 + 3) & ~3)
/* Wait for a frame until cycle `until` (link pulses go on). Returns its length without the FCS
 * (60..1514, padding included; data from buf[0], 4-byte aligned), 0 if none came, or
 * ETH10_ERR_FCS / ETH10_ERR_LATE. */
int eth10_recv(eth10_t *e, uint8_t *buf, unsigned size, uint32_t until);

/* UDP over IPv4. Port numbers in normal byte order. (The driver copies the addresses in this
 * order: keep it.) */
typedef struct {
    uint8_t dst_mac[6], src_mac[6], src_ip[4], dst_ip[4];
    uint16_t src_port, dst_port;
} eth10_udp_t;
#define ETH10_UDP_DATA 42u      /* the payload's place in the frame buffer */
#define ETH10_UDP_MAX  1472u
/* Write the Ethernet, IPv4 and UDP headers (both checksums) around the n payload bytes that
 * are already at buf + ETH10_UDP_DATA. Returns the frame length for eth10_send(). */
unsigned eth10_udp(uint8_t *buf, const eth10_udp_t *u, unsigned n);

#endif
