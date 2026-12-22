/* CAN 2.0A/B node (send and receive) on two timed ports and two threads. Plain C over
 * metronome.h. Pins: TXD and RXD of an external 3.3 V CAN transceiver (0 = dominant).
 *
 *   RX thread (can_rx_thread, started by can_init) follows every frame on the bus, our own
 *       included. Port `r` samples RXD once per bit, at a cycle the C code sets for each bit
 *       (START_AT). After every recessive-to-dominant edge that cycle is corrected (by at
 *       most SJW) to follow the sender's clock: the port's watcher gives the exact cycle of
 *       the edge. The thread removes the stuff bits and checks the CRC with the port's CRC
 *       unit (fed by the samples, switched off during stuff bits). It answers through port
 *       `t`: the ACK bit of a good frame, or an error flag.
 *   The sending thread (whoever calls can_send) makes the whole stuffed frame first, waits
 *       for a free bus, then feeds port `t` one bit at a time and compares it with what comes
 *       back on RXD. The next bit is queued only after the current one was seen on the bus,
 *       so nothing has to be taken back after a lost arbitration or an error.
 *
 * Bit timing: P = cycles per bit (60 MHz / bit rate). Both ports read the bus at 3/4 of the
 * bit; SJW = P/4. For P < CAN_FAST_P the CPU needs more of the bit to react: port `t` reads
 * back at 1/2, and the receiver synchronizes on the start of the frame only.
 *
 * Fault confinement as in CAN 2.0: error counters, error passive (no dominant error flag,
 * 8 bits of extra waiting after an own frame), bus off. Not done: sending overload frames,
 * and the "+8 for a dominant bit right after the own error flag" counter rule.
 */
#ifndef CAN_H
#define CAN_H

#include <stdint.h>
#include "metronome.h"

#ifndef CAN_RXQ
#define CAN_RXQ 8u               /* receive queue slots, a power of two; one stays free */
#endif
#define CAN_FAST_P 100u

typedef struct {
    uint32_t id;                 /* 11 or 29 bits */
    uint8_t ext;                 /* 1 = extended (29-bit) identifier */
    uint8_t rtr;                 /* 1 = remote frame (no data) */
    uint8_t dlc;                 /* data length code 0..15 (9..15 mean 8 bytes, as in CAN) */
    uint8_t pad;
    uint8_t data[8];
} can_frame_t;

/* Results of can_send() and index of each counter in can.errors[] */
enum {
    CAN_OK = 0,
    CAN_ERR_BIT = 1,             /* sent one level, read back the other */
    CAN_ERR_ACK = 2,             /* nobody acknowledged our frame */
    CAN_ERR_STUFF = 3,           /* received six equal bits in a row */
    CAN_ERR_CRC = 4,             /* received a frame with a wrong CRC */
    CAN_ERR_FORM = 5,            /* received a dominant bit where a recessive one is fixed */
    CAN_ERR_LATE = 6,            /* the software missed a bit time (should not happen) */
    CAN_BUS_OFF = 7,             /* can_send only: too many errors, call can_recover() */
};

typedef struct {
    uint32_t fields[16];         /* table: what follows each DLC (can.c) */
    void *r, *t;                 /* register blocks of the two ports */
    uint32_t period, rxd;        /* cycles per bit; GPIO mask of RXD */
    /* Constants of the receive loop, worked out by can_init. The driver reads them from memory
     * where it needs them: that leaves the few registers of the core to the per-bit work. */
    volatile uint32_t s;         /* bit boundary -> sample time: 3/4 bit - 1 */
    volatile int32_t sjw, neg_sjw;       /* largest clock correction, and minus that */
    volatile uint32_t edge;      /* new level that corrects the clock: 0, or 2 = never */
    volatile uint32_t to_next;   /* sample time -> start of our next bit */
    volatile uint32_t idle;      /* the bus is free, or will be at cycle `free_at` */
    volatile uint32_t free_at;
    volatile uint32_t sending;   /* the frame on the bus is ours */
    volatile uint32_t mine;      /* the last frame on the bus was ours */
    volatile uint32_t head, tail;
    /* statistics, may be read at any time */
    volatile uint32_t received;  /* good frames from other nodes */
    volatile uint32_t overruns;  /* ... of these, lost because the queue was full */
    volatile uint32_t sent;      /* our frames that were acknowledged */
    volatile uint32_t arb_lost;  /* arbitrations lost (always tried again) */
    volatile uint32_t errors[8]; /* by CAN_ERR_* */
    volatile uint32_t tec, rec;  /* transmit / receive error counter */
    volatile uint32_t passive;   /* one of them is above 127: error passive */
    uint32_t hold;               /* ... and then: no new frame before this cycle */
    uint32_t q[CAN_RXQ][4];      /* frames as received: 13 bits, 18 or 25 bits, data, data */
} can_t;
extern can_t can;

/* Set up ports kr (sampling) and kt (driving, reading back) and start the RX thread on
 * hardware thread `hart`. period = cycles per bit, a multiple of 4: 480 = 125 kbit/s,
 * 240 = 250 kbit/s, 120 = 500 kbit/s. */
void can_init(unsigned kr, unsigned kt, unsigned txd_pin, unsigned rxd_pin, uint32_t period,
              unsigned hart);
/* Send a frame; returns CAN_OK once another node has acknowledged it. A lost arbitration is
 * always tried again. After an error the frame is sent again, up to `tries` times in all
 * (0 = no limit), then the last error is returned (CAN_ERR_BIT or CAN_ERR_ACK), or
 * CAN_BUS_OFF. One thread at a time. */
int can_send(const can_frame_t *f, unsigned tries);
/* Take the oldest received frame: 1, or 0 if there is none. One thread at a time. */
int can_recv(can_frame_t *f);
/* After bus off: wait for 128 times 11 recessive bits, then clear the error counters. */
void can_recover(void);

void can_rx_thread(void);

#endif
