/* USB 1.1 low-speed device: see include/usb_ls.h.
 *
 * Receive. The host's bit clock is within 0.05% for low speed plus our crystal, so over the
 * longest packet (112 bits) the sample point moves less than a tenth of a bit: one start on the
 * first D+ edge is enough and no clock recovery is needed. Port 0 samples D+ and port 1 D- in
 * 4-bit words; both low in the same bit is the end of packet. 4 bits last 40 instructions of
 * this thread, in which C undoes NRZI and bit stuffing (one table look-up) and runs the CRC. */
#include "usb_ls.h"

#define RXP 0                                   /* D+ receive port (it sees the start edge) */
#define RXM 1
#define TXP 2
#define TXM 3
#define CFG_OFF (MT_CFG_PINS(MT_PIN_NONE, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST | 1u << 31)
#define FAR 0x40000000u                         /* START_AT that far away = hold the queue */

enum { P_OUT = 0xE1, P_IN = 0x69, P_SETUP = 0x2D, P_DATA0 = 0xC3, P_DATA1 = 0x4B,
       P_ACK = 0xD2, P_NAK = 0x5A, P_STALL = 0x1E };
enum { X_NONE, X_SETUP, X_OUT, X_ACK0, X_ACK1 };

volatile uint32_t usb_configured, usb_address, usb_out_byte, usb_resets, usb_errors;

/* CRC-16/USB (reflected, poly 0xA001), worked out by the compiler: the entry of i is the XOR of
 * the entries of its set bits. */
#define C1(i) ((i & 1 ? 0xC0C1 : 0) ^ (i & 2 ? 0xC181 : 0) ^ (i & 4 ? 0xC301 : 0) ^        \
               (i & 8 ? 0xC601 : 0) ^ (i & 16 ? 0xCC01 : 0) ^ (i & 32 ? 0xD801 : 0) ^       \
               (i & 64 ? 0xF001 : 0) ^ (i & 128 ? 0xA001 : 0))
#define C4(i) C1((i)), C1((i + 1)), C1((i + 2)), C1((i + 3))
#define C16(i) C4(i), C4(i + 4), C4(i + 8), C4(i + 12)
#define C64(i) C16(i), C16(i + 16), C16(i + 32), C16(i + 48)

/* unstuff: four line samples at once. Index: ones in a row so far << 4 | which samples differ
 * from the one before (a change is a 0). Entry: [3:0] data bits, [6:4] ones in a row after them
 * (7 = stuffing error, stays), [7] one of the four was a stuffed 0 and is left out.
 * sync_end: the word with the first 1, which ends the sync pattern: [7:4] number of bits after
 * it, [3:0] those bits. model/tests/test_usb_iss.py works both out again from the rule. */
typedef struct {
    union { uint8_t b[16]; uint16_t h[8]; } rx; /* b[1] is the PID, so the token bits are h[1] */
    /* thread 1 (and usb_send) -> thread 0 */
    volatile uint32_t tok0, tok1;               /* the 16 bits after a token's PID, for us */
    const usb_packet_t *volatile tx0, *volatile tx1;    /* 0 = nothing ready: NAK */
    uint32_t cfg_p, cfg_m, pin_mask;            /* transmit port settings; D+ | D- */
    /* thread 0 -> thread 1 */
    volatile uint32_t setup[2], setup_n;        /* last SETUP data, count of SETUPs */
    volatile uint32_t out_n, out_pid;           /* OUT packets taken; DATA0/1 expected next */
    usb_packet_t handshake[3];                  /* ACK, NAK, STALL */
    uint8_t unstuff[128], sync_end[16];
    uint16_t crc[256];
} usb_t;
usb_t usb __attribute__((aligned(16))) = {
  .crc = {C64(0), C64(64), C64(128), C64(192)},
  .unstuff = {
    0x4F, 0x3E, 0x2D, 0x2C, 0x1B, 0x1A, 0x19, 0x18, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01, 0x00,
    0x5F, 0x3E, 0x2D, 0x2C, 0x1B, 0x1A, 0x19, 0x18, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01, 0x00,
    0x6F, 0x3E, 0x2D, 0x2C, 0x1B, 0x1A, 0x19, 0x18, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01, 0x00,
    0x7F, 0x3E, 0x2D, 0x2C, 0x1B, 0x1A, 0x19, 0x18, 0x87, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01, 0x00,
    0x7F, 0x3E, 0x2D, 0x2C, 0x97, 0x1A, 0x19, 0x18, 0x77, 0x06, 0x05, 0x04, 0x83, 0x02, 0x01, 0x00,
    0x7F, 0x3E, 0xA7, 0x2C, 0x7B, 0x1A, 0x95, 0x18, 0x77, 0x06, 0x83, 0x04, 0x73, 0x02, 0x81, 0x00,
    0x7F, 0xB7, 0x7D, 0xA6, 0x7B, 0x95, 0x79, 0x94, 0x77, 0x83, 0x75, 0x82, 0x73, 0x81, 0x71, 0x80,
    0x7F, 0x7E, 0x7D, 0x7C, 0x7B, 0x7A, 0x79, 0x78, 0x77, 0x76, 0x75, 0x74, 0x73, 0x72, 0x71, 0x70},
  .sync_end = {
    0x37, 0x23, 0x36, 0x11, 0x35, 0x22, 0x34, 0x00, 0x33, 0x21, 0x32, 0x10, 0x31, 0x20, 0x30, 0x00}};

static usb_packet_t p_ep0, p_ep1;
static const usb_descriptors_t *desc;
static volatile uint32_t ep1_restarts;         /* endpoint 1 starts again with DATA0 */

/* ---- transmit side: a packet as line levels, made ahead of time -------------------------- */
static __attribute__((noinline)) void encode(usb_packet_t *k, unsigned pid, const uint8_t *data,
                                             unsigned n) {
    uint8_t b[12] = {0x80, (uint8_t)pid};       /* sync, PID, data, CRC */
    unsigned end = 2, crc = 0xFFFF;
    k->is_data = (pid & 3) == 3;
    if (k->is_data) {
        for (; n; n--) {
            crc = crc >> 8 ^ usb.crc[(crc ^ *data) & 255];
            b[end++] = *data++;
        }
        b[end++] = (uint8_t)~crc;
        b[end++] = (uint8_t)(~crc >> 8);
    }
    unsigned pos = 0, level = 0, ones = 0;
    for (unsigned i = 0; i < 8; i++)
        k->w[i] = 0;
    for (unsigned i = 0; i < 8 * end || ones == 6; pos++) {
        unsigned bit = 0;                       /* after six 1s: a 0 the receiver drops */
        if (ones != 6) {
            bit = b[i >> 3] >> (i & 7) & 1;
            i++;
        }
        ones = bit ? ones + 1 : 0;
        level ^= !bit;                          /* NRZI: a 0 changes the level */
        k->w[pos >> 5 << 1] |= level << (pos & 31);
    }
    for (unsigned i = 0; i < 8; i += 2)         /* D- is the opposite of D+ ... */
        k->w[i + 1] = ~k->w[i];
    for (unsigned i = pos; i < pos + 2; i++)    /* ... but the end of packet: both low twice */
        k->w[(i >> 5 << 1) + 1] &= ~(1u << (i & 31));
    k->clocks = (pos + 3) * USB_BIT;            /* and one bit of idle level */
    k->words = (pos + 34) >> 5;
}

/* The 16 bits after a token's PID: address, endpoint, CRC-5. */
static uint32_t token(unsigned addr, unsigned ep) {
    unsigned v = addr | ep << 7, c = 0x1F;
    for (unsigned i = 0; i < 11; i++)
        c = c >> 1 ^ (((c ^ v >> i) & 1) ? 0x14 : 0);
    return v | (~c & 0x1F) << 11;
}

/* ---- thread 0: the bus ------------------------------------------------------------------- */
/* Read once from memory, so that the compiler keeps each in one register and reaches everything
 * with an offset (16 registers are few for the receive loop). */
static volatile uint32_t *volatile const io_base = &MT_PORT_REG(0, 0);
static usb_t *volatile const usb_base = &usb;
#define IO(k, off) io[(0x100u * (k) + (off)) / 4]
enum { R_CFG = 0x00, R_TX = 0x0C, R_RX = 0x10, R_STATUS = 0x14, R_START = 0x18, R_WAIT = 0x24,
       R_EVENT = 0x28 };

/* The two receive ports always have four words queued beyond the ones read, so they sample
 * without a gap; START_AT far away holds the queue between packets. The answer is queued on the
 * transmit ports while the packet still comes in, held the same way: at the end of the packet
 * only the check and the start are left (an answer may start at most 7.5 bits after it). */
#define NEXT_WORD() do { a = IO(RXP, R_RX); c = a | IO(RXM, R_RX);                            \
                         IO(RXP, R_TX) = 0; IO(RXM, R_TX) = 0; } while (0)
#define DECODE()    do { x = (a ^ (a << 1 | last)) & 15; last = a >> 3;                       \
                         e = u->unstuff[st | x]; st = e & 0x70;                               \
                         acc |= (e & 15) << n; n += 4 - (e >> 7); } while (0)
/* Receive bytes until the end of the packet: c has a 0 where both lines were low. */
#define TO_END(at_end, per_byte) for (;;) {                                                   \
        NEXT_WORD();                                                                          \
        if (c != 15) {                                                                        \
            at_end;                                                                           \
            if (!(c & 1))                                                                     \
                break;                          /* it ended with the last word */             \
        }                                                                                     \
        DECODE();                                                                             \
        if (n >= 8) {                                                                         \
            *p++ = (uint8_t)acc;                                                              \
            per_byte;                                                                         \
            acc >>= 8;                                                                        \
            n -= 8;                                                                           \
            if (((uintptr_t)p & 15) == 0)                                                     \
                break;                          /* longer than any packet: noise */           \
        }                                                                                     \
        if (c != 15)                                                                          \
            break;                                                                            \
    }
/* Throw away what a port sampled after the last packet, and queue as many words again. Each port
 * by its own count: HOLD() reaches them 4 clocks apart, so one may have started a word more. */
#define DRAIN(k)    for (n = IO(k, R_STATUS) >> 3 & 7; n; n--) {                              \
                        (void)IO(k, R_RX);                                                    \
                        IO(k, R_TX) = 0;                                                      \
                    }
#define HOLD()      do { IO(RXP, R_START) = far; IO(RXM, R_START) = far; } while (0)
#define PRELOAD(k)  do { IO(TXP, R_START) = far; IO(TXM, R_START) = far;                      \
                         IO(TXP, R_TX) = (k)->w[0]; IO(TXM, R_TX) = (k)->w[1]; } while (0)

__attribute__((noinline, optimize("Os"))) void usb_bus(void) {
    volatile uint32_t *const io = io_base;
    usb_t *const u = usb_base;
    unsigned expect = X_NONE;
    IO(RXP, R_START) = IO(RXM, R_START) = MT_NOW + FAR;
    for (unsigned i = 0; i < 4; i++)
        IO(RXP, R_TX) = IO(RXM, R_TX) = 0;
    for (;;) {
        uint32_t last, a, c, x, e, st, acc, n, crc, far, pid = 0, want = 0, next = X_NONE;
        const usb_packet_t *k;                  /* the answer */
        uint8_t *p = &u->rx.b[1];
        while ((IO(RXP, R_STATUS) | IO(RXM, R_STATUS)) & 0x40)
            ;                                   /* let the running words finish */
        IO(RXP, R_WAIT) = MT_WAIT_RISE | MT_WAIT_START;
        far = IO(RXP, R_EVENT) + USB_BIT;
        IO(RXM, R_START) = far;                 /* both sample in the same cycles */
        far += FAR;
        DRAIN(RXP);
        DRAIN(RXM);
        last = 1;
        do {                                    /* the first 1 ends the sync pattern */
            NEXT_WORD();
            x = (a ^ (a << 1 | last)) & 15;
            last = a >> 3;
        } while (x == 15);
        st = u->unstuff[x] & 0x70;
        acc = u->sync_end[x];
        n = acc >> 4;
        acc &= 15;
        TO_END(HOLD(),
            if (p == &u->rx.b[2]) {
                pid = acc & 255;
                if (pid == P_ACK) {             /* first: the next packet may follow closely */
                    if (expect == X_ACK0)
                        u->tx0 = 0;
                    else if (expect == X_ACK1)
                        u->tx1 = 0;
                    if (c != 15)
                        goto held;
                } else if (pid == P_SETUP || pid == P_OUT) {
                    next = pid == P_OUT ? X_OUT : X_SETUP;
                    want = u->tok0;
                    acc >>= 8;
                    n -= 8;
                    k = 0;
                    goto token;
                } else if ((pid == P_DATA0 || pid == P_DATA1) && expect - 1 < 2)
                    goto data;
            } else if (st == 0x70) {
                break;                          /* seven 1s: noise, or the idle line after it */
            } else if (pid == P_IN) {           /* address and lowest endpoint bit */
                want = u->tok0;
                k = u->tx0;
                next = X_ACK0;
                if ((acc ^ want) & 255) {
                    want = u->tok1;
                    k = u->tx1;
                    next = X_ACK1;
                }
                if (((acc ^ want) & 255) == 0)
                    goto in;
                pid = 0;                        /* for another device */
            })
        next = X_NONE;
        goto done;
        if (0) {
        data:
            acc >>= 8;
            n -= 8;
            k = &u->handshake[0];
            PRELOAD(k);
            crc = 0xFFFF;
            TO_END(, crc = crc >> 8 ^ u->crc[(crc ^ acc) & 255])
            if (crc != 0xB001 || st == 0x70)    /* damaged: no answer, the host tries again */
                goto bad;
        }
        if (0) {
        in:
            if (!k)
                k = &u->handshake[1];
            PRELOAD(k);
        token:
            do {                                /* the rest of the 16 bits after the PID */
                NEXT_WORD();
                if (!(c & 1))
                    break;
                DECODE();
            } while (c == 15);
            if ((acc ^ want) << 16)
                next = X_NONE;
            if (!k)
                goto done;
            if (next == X_NONE)
                goto bad;
        }
        {   /* answer: both ports start in the same cycle */
            uint32_t cp = u->cfg_p, cm = u->cfg_m, t = MT_NOW + 32;
            IO(TXP, R_START) = t;
            IO(TXM, R_START) = t;
            IO(TXP, R_CFG) = cp;                /* take the bus (idle level first) */
            IO(TXM, R_CFG) = cm;
            HOLD();
            for (const uint32_t *w = &k->w[2]; w < &k->w[2 * k->words]; w += 2) {
                IO(TXP, R_TX) = w[0];
                IO(TXM, R_TX) = w[1];
            }
            if (k == &u->handshake[0]) {                 /* now there is time to store the data */
                if (expect == X_SETUP) {
                    u->setup[0] = u->rx.h[1] | (uint32_t)u->rx.h[2] << 16;
                    u->setup[1] = u->rx.h[3] | (uint32_t)u->rx.h[4] << 16;
                    u->out_pid = P_DATA1;
                    u->setup_n++;
                    u->tx0 = 0;
                } else if (pid == u->out_pid) { /* else a repeat of one we already have */
                    u->out_pid ^= P_DATA0 ^ P_DATA1;
                    if (p != &u->rx.b[4])
                        usb_out_byte = u->rx.b[2];
                    u->out_n++;
                }
            }
            if (!k->is_data)
                next = X_NONE;
            mt_wait_until(t + k->clocks);
            IO(TXP, R_CFG) = CFG_OFF;           /* release; the resistor holds the idle state */
            IO(TXM, R_CFG) = CFG_OFF;
            expect = next;
            continue;
        }
    bad:
        usb_errors++;
        next = X_NONE;
        IO(TXP, R_START) = IO(TXM, R_START) = far - FAR;    /* long past: empty the queue, */
    done:                                                   /* driving no pin */
        HOLD();
    held:
        expect = next;
    }
}

/* ---- thread 1: resets and control transfers ---------------------------------------------- */
static void bus_reset(void) {
    usb_configured = 0;
    usb_address = 0;
    usb.tok1 = ~0u;
    usb.tok0 = token(0, 0);
    usb.tx0 = usb.tx1 = 0;
    usb_resets++;
}

/* Both lines low for 3 us or more (an end of packet is 1.3 us). */
static int in_reset(void) {
    uint32_t t = MT_NOW;
    while (!(MT_GPIO_IN & usb.pin_mask))
        if (MT_NOW - t > 180)
            return 1;
    return 0;
}

static int superseded(uint32_t n) { return usb.setup_n != n || in_reset(); }

/* Send one data packet on endpoint 0 and wait until the host has it; 0 = given up. A new SETUP
 * may come at any time, also while we encode: then nothing of the old request may stay ready. */
static int ep0_send(uint32_t n, unsigned pid, const uint8_t *d, unsigned len) {
    encode(&p_ep0, pid, d, len);
    if (usb.setup_n == n)
        usb.tx0 = &p_ep0;
    while (usb.tx0)
        if (superseded(n))
            usb.tx0 = 0;
    return usb.setup_n == n;
}

static void control_request(uint32_t n) {
    uint32_t s0 = usb.setup[0], out0 = usb.out_n;
    unsigned value = s0 >> 16, want = usb.setup[1] >> 16, req = s0 & 0xFFFF, len = 0, i = value & 255;
    static const uint8_t zeros[8], one = 1;
    const uint8_t *d = zeros;
    int ok = 1;
    switch (req) {                              /* bRequest << 8 | bmRequestType */
    case 0x0680: case 0x0681:                   /* GET_DESCRIPTOR */
        switch (value >> 8) {
        case 1: d = desc->device; len = 18; break;
        case 2: d = desc->config; len = desc->config_len; break;
        case 3: if ((ok = i < desc->n_strings)) { d = desc->strings[i]; len = d[0]; } break;
        case 0x21: d = desc->config + desc->hid_offset; len = 9; break;
        case 0x22: d = desc->hid_report; len = desc->hid_report_len; break;
        default: ok = 0;
        }
        break;
    case 0x0080: case 0x0081: case 0x0082: len = 2; break;              /* GET_STATUS */
    case 0x0880: d = usb_configured ? &one : zeros; len = 1; break;     /* GET_CONFIGURATION */
    case 0x01A1: len = 8; break;                                /* HID GET_REPORT: no key down */
    case 0x0900: ok = value <= 1; break;                        /* SET_CONFIGURATION */
    case 0x0102: ep1_restarts++; break;                         /* CLEAR_FEATURE (endpoint) */
    case 0x0500:                                                /* SET_ADDRESS */
    case 0x0921: case 0x0A21: case 0x0B21: break;               /* SET_REPORT, IDLE, PROTOCOL */
    default: ok = 0;
    }
    if (!ok) {
        usb.tx0 = &usb.handshake[2];                                         /* until the next SETUP */
    } else if (req & 0x80) {
        unsigned pid = P_DATA1, full = 8;
        int more = len < want;                                  /* a short packet ends it */
        if (len > want)
            len = want;
        while (len || (more && full == 8)) {
            full = len < 8 ? len : 8;
            if (!ep0_send(n, pid, d, full))
                return;
            d += full;
            len -= full;
            pid ^= P_DATA0 ^ P_DATA1;
        }                                                       /* status stage: thread 0 ACKs */
        return;
    } else {
        while (want && usb.out_n == out0)                           /* data stage: one packet */
            if (superseded(n))
                return;
        if (!ep0_send(n, P_DATA1, d, 0))
            return;
        if (req == 0x0500) {
            usb_address = value;
            usb.tok0 = token(value, 0);
        } else if (req == 0x0900) {
            usb.tx1 = 0;
            ep1_restarts++;
            usb.tok1 = value ? token(usb_address, 1) : ~0u;
            usb_configured = value;
        }
        return;
    }
    if (usb.setup_n != n)                                           /* a new SETUP came meanwhile */
        usb.tx0 = 0;
}

void usb_control(void) {
    uint32_t n = usb.setup_n;
    for (;;) {
        if (in_reset()) {
            bus_reset();
            while (in_reset())
                ;
            n = usb.setup_n;
        }
        if (usb.setup_n != n) {
            n = usb.setup_n;
            control_request(n);
        }
    }
}

int usb_send(const uint8_t *data, unsigned n) {
    static unsigned pid, seen;
    if (!usb_configured)
        return 0;
    if (seen != ep1_restarts) {
        seen = ep1_restarts;
        pid = P_DATA0;
    }
    while (usb.tx1)
        if (!usb_configured)
            return 0;
    encode(&p_ep1, pid, data, n);
    pid ^= P_DATA0 ^ P_DATA1;
    usb.tx1 = &p_ep1;
    return 1;
}

void usb_init(unsigned dp_pin, unsigned dm_pin, const usb_descriptors_t *d) {
    desc = d;
    usb.pin_mask = 1u << dp_pin | 1u << dm_pin;
    usb.cfg_p = CFG_OFF - MT_PIN_NONE + dp_pin;
    usb.cfg_m = CFG_OFF - MT_PIN_NONE + dm_pin + MT_CFG_IDLE_HIGH;
    static const uint8_t pid[3] = {P_ACK, P_NAK, P_STALL};
    for (unsigned i = 0; i < 3; i++)
        encode(&usb.handshake[i], pid[i], 0, 0);
    usb.tok0 = token(0, 0);
    usb.tok1 = ~0u;
    for (unsigned k = 0; k < 4; k++)
        mt_port_setup(k, CFG_OFF + ((k == RXP ? dp_pin : k == RXM ? dm_pin : MT_PIN_NONE) << 5) -
                             (MT_PIN_NONE << 5), USB_BIT, k <= RXM ? 4 : 32);
}
