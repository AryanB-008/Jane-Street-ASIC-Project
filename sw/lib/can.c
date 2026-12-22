/* CAN 2.0A/B node. Overview in include/can.h. */
#include "can.h"

/* The registers of one port (docs/info.md). Both port addresses are kept in RAM, so that the
 * compiler uses one base register per port in the per-bit loops. */
typedef struct {
    volatile uint32_t cfg, period, width, tx, rx, status, start_at, out_val, out_at, wait, event;
    uint32_t gap[5];
    volatile uint32_t crc_poly, crc_value, crc_cfg;
} port_t;

#define ST_TX_BUSY 0x47u                 /* a word is running or queued */
#define ST_RX_LEVEL 0x38u
#define CRC_ON  (14u | 2u << 7)          /* 15 bits wide, fed by the sampled bits */
#define CRC_OFF 14u
/* A bit we drive shows on TXD one cycle after its internal time, and RXD is seen two to three
 * cycles after the pad: start our bits this much early so that they line up on the bus. */
#define COMP 4u

#define INLINE static inline __attribute__((always_inline))
/* The per-bit loops: the compiler must not move constants out of them into registers (it would
 * then keep the loop's own variables on the stack). */
#define FAST __attribute__((optimize("Os", "no-tree-loop-im", "no-move-loop-invariants")))

/* The fields of a frame after its DLC (data, 32 bits at a time, then the CRC but its last bit):
 * their lengths in bits, 6 bits each, the first one lowest. */
#define F(n) ((n) >= 8 ? 32u | 32u << 6 | 14u << 12 \
              : (n) > 4 ? 32u | (8u * (n) - 32u) << 6 | 14u << 12 \
              : (n) ? 8u * (n) | 14u << 6 : 14u)
can_t can = { .fields = { F(0), F(1), F(2), F(3), F(4), F(5), F(6), F(7), F(8), F(9), F(10),
                          F(11), F(12), F(13), F(14), F(15) } };

INLINE port_t *port(void *volatile const *p) { return (port_t *)*p; }

/* ------------------------------------------------------------------------------ receive */

/* Sample RXD at cycle ts + 1. */
INLINE void sample_at(port_t *r, uint32_t ts) {
    r->start_at = ts;
    r->tx = 0;
}

/* The level has changed to b in the bit sampled at ts. A falling edge corrects ts: the
 * watcher knows its exact cycle, and it should be s cycles before ts. */
INLINE uint32_t follow(port_t *r, uint32_t ts, uint32_t b) {
    if (b == can.edge) {
        int32_t e = (int32_t)(r->event + can.s - ts), lim = can.sjw;
        r->wait = MT_WAIT_FALL;
        if (e > lim)
            e = lim;
        lim = can.neg_sjw;
        if (e < lim)
            e = lim;
        ts += (uint32_t)e;
    }
    return ts;
}

/* Errors are answered with a flag (six dominant bits) from the next bit on. Between the sample
 * of the wrong bit and the end of that bit there is time for a few instructions only, so all
 * is prepared before the sample: the start time, and where the flag goes. That is `nowhere` if
 * we must not drive the bus: while we send (can_send does it then), or error passive. */
static port_t nowhere;
INLINE port_t *prepare_flag(uint32_t ts) {
    port_t *t = &nowhere;
    if (!(can.sending | can.passive))
        t = port(&can.t);
    t->start_at = ts + can.to_next;
    return t;
}
INLINE void error_flag(port_t *t, uint32_t bits) {
    do
        t->tx = 0;
    while (--bits);
}

__attribute__((noinline)) static void update_passive(void) {
    can.passive = (can.tec | can.rec) > 127u;
}

FAST void can_rx_thread(void) {
    port_t *const r = port(&can.r);
    port_t *t;
    const uint32_t P = can.period;
    uint32_t ts, err, e;

resync: can.idle = 0;
    /* wait for 11 recessive bits: error delimiter + intermission, or a bus just joined */
    while (r->status & ST_TX_BUSY) { }
    while (r->status & ST_RX_LEVEL)
        (void)r->rx;
    do {
        r->wait = MT_WAIT_HIGH;
        e = r->event;
        r->wait = MT_WAIT_LOW | (5u * P + P / 4u) << 16;     /* 10.5 bits, in units of 2 */
        (void)r->event;
    } while (!(r->status & MT_STATUS_TIMEOUT));
    can.free_at = e + 11u * P;

    for (;;) {
        r->wait = MT_WAIT_LOW;                               /* (at once: it takes the time of */
        if ((r->status | port(&can.t)->status) & MT_STATUS_LATE) {   /* the edge from now on) */
            can.errors[CAN_ERR_LATE]++;
            r->status = MT_STATUS_LATE;
        }
        can.idle = 1;
        ts = r->event + can.s;                                 /* the start bit */
        can.idle = 0;
        sample_at(r, ts);
        r->crc_cfg = CRC_OFF;
        r->crc_value = 0;
        if (r->rx)
            continue;                                        /* a glitch */
        ts += P;
        sample_at(r, ts);
        r->crc_cfg = CRC_ON;
        r->wait = MT_WAIT_FALL;

        uint32_t *q = can.q[can.head & (CAN_RXQ - 1u)];
        uint32_t last = 0, run = 4;          /* last level; equal bits left before a stuff bit */
        uint32_t len = 13, plan = ~0u, w = 0, n, b;
        for (;;) {
            /* One field of `len` bits, stuff bits removed. Fields: 13 bits (ID, RTR or SRR,
             * IDE); then 5 more (r0, DLC), or in an extended frame 25 (ID, RTR, r1, r0, DLC);
             * then what can.fields[] says for this DLC. */
            n = len;
            do {
                b = r->rx;
                w = w << 1 | b;
                if (b != last) {
                    last = b;
                    run = 4;
                    ts = follow(r, ts, b) + P;
                    sample_at(r, ts);
                } else {
                    ts += P;
                    sample_at(r, ts);
                    if (--run == 0) {        /* five equal bits: the next is a stuff bit */
                        r->crc_cfg = CRC_OFF;
                        t = prepare_flag(ts);
                        b = r->rx;
                        if (b == last) {
                            error_flag(t, 6);
                            err = CAN_ERR_STUFF;
                            goto error;
                        }
                        last = b;
                        run = 4;
                        ts = follow(r, ts, b) + P;
                        sample_at(r, ts);
                        r->crc_cfg = CRC_ON;
                    }
                }
            } while (--n);
            if ((int32_t)plan < 0) {         /* a header field */
                *q = w;
                if (len == 13) {
                    q++;
                    len = 5;
                    if (w & 1u)
                        len = 25;
                    continue;                                /* (w keeps the first 13 bits) */
                }
                plan = 14;
                if (!(w & 0x40u))                            /* RTR, in both frame formats */
                    plan = can.fields[w & 15u];
            } else {
                if (!plan)
                    break;
                *++q = w;
            }
            w = 0;
            len = plan & 63u;
            plan >>= 6;
        }
        /* The last CRC bit on its own: the CRC must be read before the next sample is added to
         * it, and the ACK is due one bit later. */
        b = r->rx;
        e = r->crc_value;                                    /* 0 if the CRC is right */
        if (b != last)
            ts = follow(r, ts, b);
        ts += P;
        sample_at(r, ts);
        if (b == last && run == 1) {                         /* a stuff bit after the CRC */
            t = prepare_flag(ts);
            b = r->rx;
            if (b == last) {
                error_flag(t, 6);
                err = CAN_ERR_STUFF;
                goto error;
            }
            ts = follow(r, ts, b) + P;
            sample_at(r, ts);
        }
        /* ts: sample time of the CRC delimiter */
        uint32_t flag, mine = can.sending;
        if (!(e | mine)) {                                   /* our ACK: one dominant bit */
            t = port(&can.t);
            t->start_at = ts + can.to_next;
            t->tx = 0;
            flag = 5;                    /* (if the delimiter is wrong, this starts the flag) */
        } else {
            t = prepare_flag(ts);
            flag = 6;
        }
        can.mine = mine;
        err = CAN_ERR_FORM;
        if (!r->rx) {
            error_flag(t, flag);
            goto error;
        }
        ts += P;
        sample_at(r, ts);
        (void)r->rx;                                         /* ACK slot: anything goes */
        for (n = 0; n < 7; n++) {                            /* ACK delimiter, 6 bits of the */
            ts += P;                                         /* end of frame */
            sample_at(r, ts);
            t = prepare_flag(ts);
            b = r->rx;
            if ((b ^ 1u) | e) {                              /* (a wrong CRC is told now) */
                error_flag(t, 6);
                if (b)
                    err = CAN_ERR_CRC;
                goto error;
            }
        }
        if (!mine) {                                         /* the frame is valid */
            uint32_t h = can.head, rec = can.rec;
            can.received++;
            if (h - can.tail < CAN_RXQ - 1u)
                can.head = h + 1u;
            else
                can.overruns++;
            if (rec > 127u) {
                can.rec = 120;
                can.passive = can.tec > 127u;
            } else if (rec) {
                can.rec = rec - 1u;
            }
        }
        for (n = 0; n < 3; n++) {                            /* last bit of the end of frame, */
            ts += P;                                         /* first two of the intermission */
            sample_at(r, ts);
            if (!r->rx)
                goto resync;                                 /* an overload flag */
            if (n == 0) {
                can.free_at = ts + 4u * P - can.s;
                can.idle = 1;                                /* can_send may get ready */
            }
        }
        continue;

error:  can.mine = can.sending;
        if (!can.sending) {                                  /* (else can_send does this) */
            port(&can.t)->status = MT_STATUS_LATE;           /* (a flag may be a bit late) */
            can.errors[err]++;
            if (can.rec < 255u)
                can.rec++;
            update_passive();
        }
        goto resync;
    }
}

int can_recv(can_frame_t *f) {
    uint32_t tail = can.tail;
    if (tail == can.head)
        return 0;
    const uint32_t *q = can.q[tail & (CAN_RXQ - 1u)];
    uint32_t id = q[0], b = q[1], rtr = (b >> 6) & 1u, ext = id & 1u;
    id >>= 2;
    if (ext)
        id = id << 18 | b << 7 >> 14;
    f->id = id;
    f->ext = (uint8_t)ext;
    f->rtr = (uint8_t)rtr;
    f->dlc = b & 15u;
    unsigned n = rtr ? 0 : f->dlc > 8u ? 8u : f->dlc;
    for (unsigned i = 0; i < 8; i++) {
        unsigned last = i | 3u;                              /* last byte of this word: it is */
        if (last >= n)                                       /* in the low 8 bits */
            last = n - 1u;
        f->data[i] = i < n ? (uint8_t)(q[2u + (i >> 2)] >> (8u * (last - i))) : 0;
    }
    can.tail = tail + 1u;
    return 1;
}

/* --------------------------------------------------------------------------------- send */

/* The frame being sent, one byte per bit, from the bit after the start bit to the end of the
 * frame. Low two bits: the word for the port (it sends the level twice per bit, and reads
 * back in the second half); bit 7: a recessive bit of the arbitration field. */
#define REC 3u
#define ARB 0x80u
static struct {
    uint8_t bits[160];
    uint8_t *end, *ack;                  /* end of the bits so far; the ACK slot */
    uint32_t last, run, crc, arb;        /* last bit; equal bits left before a stuff bit */
} f_tx;

/* Append the top n bits of v, MSB first, with CRC and stuff bits. */
__attribute__((noinline)) static void put_bits(uint32_t v, unsigned n) {
    uint8_t *p = f_tx.end;
    uint32_t crc = f_tx.crc, last = f_tx.last, run = f_tx.run, one = REC | f_tx.arb;
    do {                                 /* crc: the 15 bits at the top of the word */
        uint32_t fb = (uint32_t)((int32_t)(crc ^ v) >> 31) & (0x4599u << 17);
        uint32_t b = (uint32_t)((int32_t)v >> 31) & one;
        crc = crc << 1 ^ fb;
        v <<= 1;
        *p++ = (uint8_t)b;
        if (b != last)
            run = 5;
        last = b;
        if (--run == 0) {                /* five equal bits: a stuff bit */
            last = b ^ one;
            *p++ = (uint8_t)last;
            run = 4;
        }
    } while (--n);
    f_tx.end = p;
    f_tx.crc = crc;
    f_tx.last = last;
    f_tx.run = run;
}

static void make_frame(const can_frame_t *f) {
    uint32_t rtr = f->rtr ? 1u : 0u, id = f->id << 1 | rtr;
    f_tx.end = f_tx.bits;
    f_tx.crc = f_tx.last = 0;
    f_tx.run = 4;                                            /* the start bit is one 0 */
    f_tx.arb = ARB;
    if (f->ext) {
        put_bits(id << 2, 11);
        put_bits(0xC0000000u, 2);                            /* SRR, IDE */
        put_bits(id << 13, 19);
    } else {
        put_bits(id << 20, 12);
    }
    f_tx.arb = 0;
    if (f_tx.last)
        f_tx.last = REC;
    put_bits((uint32_t)f->dlc << 28 >> 2, 6);                /* IDE, r0 or r1, r0; DLC */
    unsigned n = rtr ? 0 : f->dlc > 8 ? 8 : f->dlc;
    for (unsigned i = 0; i < n; i++)
        put_bits((uint32_t)f->data[i] << 24, 8);
    put_bits(f_tx.crc, 15);
    uint8_t *p = f_tx.end;
    for (unsigned i = 0; i < 10; i++)                        /* CRC delimiter, ACK slot and */
        *p++ = REC;                                          /* delimiter, end of frame */
    f_tx.ack = p - 9;
    f_tx.end = p;
}

#define ARB_LOST (-1)

/* Send the prepared frame once. CAN_OK, an error, or ARB_LOST. */
FAST static int send_once(void) {
    port_t *const t = port(&can.t);
    const uint32_t P = can.period;
    uint32_t at, start;
    int r;

    for (;;) {
        while (!can.idle) { }
        while (t->status & ST_RX_LEVEL)                      /* read back by ACKs and flags */
            (void)t->rx;
        at = can.free_at - COMP;
        if (can.passive) {                                   /* error passive: hold back */
            if (can.mine)
                at += 8u * P;
            if ((int32_t)(at - can.hold) < 0)
                at = can.hold;
        }
        uint32_t soon = mt_now() + P;
        if ((int32_t)(at - soon) < 0)
            at = soon;
        t->out_val = 0;
        t->status = MT_STATUS_LATE | MT_STATUS_RX_OVERFLOW;
        /* The first falling edge on RXD, ours or that of another node, is the common start of
         * the frame; the identifier follows one bit later. The watcher is armed before we look
         * whether the bus is still free, so it has the exact cycle of that edge in any case. */
        t->wait = MT_WAIT_LOW | 100u << 16;                  /* (at most 50 bits) */
        mt_wait_until(at - P + 16u);
        if (can.idle && (t->status & MT_STATUS_WAIT_ARMED))
            break;                                           /* else: a frame has started */
    }
    can.sending = 1;
    t->out_at = at;                                          /* our start bit */
    start = at + P;
    uint32_t e = t->event;
    if ((int32_t)(at - e) > 0)
        start = e + P - COMP;
    port_t *flag = can.passive ? &nowhere : t;               /* where an error flag goes */
    const uint8_t *p = f_tx.bits, *stop = f_tx.ack;
    uint32_t cur = *p++, next;
    t->start_at = start;
    t->tx = cur;
    t->out_val = 1;
    t->out_at = start;                                       /* rest level after the frame */
    for (;;) {
        do {                                                 /* bit `cur` is on its way */
            next = *p++;
            __atomic_signal_fence(__ATOMIC_SEQ_CST);         /* the compiler must read `next` */
            if ((t->rx ^ cur) & 1u) {                        /* before the wait for RX */
                if (cur & ARB) {
                    can.sending = 0;
                    return ARB_LOST;
                }
                r = CAN_ERR_BIT;
                goto flag;
            }
            t->tx = next;
            cur = next;
        } while (p <= stop);
        next = t->rx;
        e = mt_now();
        if (stop != f_tx.ack)
            break;
        if (next & 1u) {                                    /* the ACK slot */
            r = CAN_ERR_ACK;
            goto flag;
        }
        t->tx = REC;
        stop = f_tx.end - 1;
        p++;
    }
    r = CAN_ERR_BIT;
    if (next & 1u) {                                         /* last bit of the frame */
        r = CAN_OK;
        for (p = f_tx.bits; p < f_tx.end; p++)               /* did every bit start in time? */
            start += P;
        if ((int32_t)(e - start) >= 0)
            can.errors[CAN_ERR_LATE]++;
        goto out;
    }
flag:
    error_flag(flag, 6);
    if (can.passive) {                   /* a flag nobody sees (6), delimiter (8), 3 + 8 bits */
        can.hold = mt_now() + 25u * P;   /* idle; the RX thread needs up to 10 bits to see */
        mt_wait_until(can.hold - 13u * P);                   /* that the frame has ended */
    }
    while (t->status & ST_TX_BUSY) { }
out:
    can.sending = 0;
    return r;
}

int can_send(const can_frame_t *f, unsigned tries) {
    make_frame(f);
    while (can.tec < 256u) {
        int r = send_once();
        if (r == ARB_LOST) {
            can.arb_lost++;
            continue;
        }
        if (r == CAN_OK) {
            can.sent++;
            if (can.tec)
                can.tec--;
            update_passive();
            return CAN_OK;
        }
        can.errors[r]++;
        if (r != CAN_ERR_ACK || !can.passive)
            can.tec += 8u;
        update_passive();
        if (--tries == 0)
            return r;
    }
    can.sending = 1;                     /* bus off: the RX thread keeps quiet from now on */
    return CAN_BUS_OFF;
}

void can_recover(void) {
    port_t *t = port(&can.t);
    for (unsigned n = 0; n < 128;) {
        t->wait = MT_WAIT_HIGH;
        (void)t->event;
        t->wait = MT_WAIT_LOW | (11u * t->width) << 16;      /* 11 bits */
        (void)t->event;
        if (t->status & MT_STATUS_TIMEOUT)
            n++;
    }
    can.tec = can.rec = can.passive = can.sending = 0;
}

void can_init(unsigned kr, unsigned kt, unsigned txd_pin, unsigned rxd_pin, uint32_t period,
              unsigned hart) {
    port_t *r = (port_t *)&MT_PORT_CFG(kr);
    can.r = r;
    can.t = (void *)&MT_PORT_CFG(kt);
    can.period = period;
    can.rxd = 1u << rxd_pin;
    can.sending = 0;
    uint32_t width = period < CAN_FAST_P ? 1u : 2u;
    mt_port_setup(kt, MT_CFG_PINS(txd_pin, rxd_pin, MT_PIN_NONE) | MT_CFG_IDLE_HIGH,
                  period >> (width - 1u), width);
    mt_port_setup(kr, MT_CFG_PINS(MT_PIN_NONE, rxd_pin, MT_PIN_NONE), 2, 1);
    r->crc_poly = 0x4599u;
    int32_t quarter = (int32_t)(period >> 2);
    can.s = period - (uint32_t)quarter - 1u;
    can.sjw = quarter;
    can.neg_sjw = -quarter;
    can.edge = period < CAN_FAST_P ? 2u : 0u;
    can.to_next = (uint32_t)quarter + 1u - COMP;
    mt_thread_start(hart, can_rx_thread);
}
