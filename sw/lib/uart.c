/* UART on timed ports. See include/uart.h for how the two ports are used. */
#include "uart.h"

#define R(k, off) (*(volatile uint32_t *)(uintptr_t)(0x20001000u + 0x100u * (k) + (off)))
#define CFG 0x00
#define PERIOD 0x04
#define WIDTH 0x08
#define TX 0x0C
#define RX 0x10
#define STATUS 0x14
#define START_AT 0x18
#define WAIT 0x24
#define EVENT 0x28

static unsigned parity_of(unsigned v, unsigned bits, unsigned parity) {
    v &= (1u << bits) - 1u;               /* fold: bit 0 = xor of all bits */
    v ^= v >> 8;
    v ^= v >> 4;
    v ^= v >> 2;
    v ^= v >> 1;
    return (v & 1u) ^ (parity == UART_PARITY_ODD);
}

static unsigned par_bits(const uart_t *u) { return u->parity != UART_PARITY_NONE; }

static void rx_arm(uart_t *u);

static void configure(uart_t *u) {
    u->rx_stop_mask = 1u << (u->data_bits + par_bits(u));
    u->data_mask = (1u << u->data_bits) - 1u;
    u->tx_reg = &R(u->tx_port, TX);
    u->tx_ones = ((1u << u->stop_bits) - 1u) << (1u + u->data_bits + par_bits(u));
    if (u->tx_port != MT_PIN_NONE) {
        mt_port_cfg_t c = { .out_pin = u->tx_pin, .in_pin = MT_PIN_NONE, .clk_pin = MT_PIN_NONE,
                            .period = u->period,
                            .width = 1u + u->data_bits + par_bits(u) + u->stop_bits,
                            .lsb_first = 1, .idle_level = 1 };
        mt_port_config(u->tx_port, &c);
    }
    if (u->rx_port != MT_PIN_NONE) {
        /* samples data bits, parity and the first stop bit; the out pin is not used */
        mt_port_cfg_t c = { .out_pin = MT_PIN_NONE, .in_pin = u->rx_pin, .clk_pin = MT_PIN_NONE,
                            .period = u->period, .width = u->data_bits + par_bits(u) + 1u,
                            .lsb_first = 1, .idle_level = 1 };
        unsigned k = u->rx_port;
        if (u->rx_armed) {
            /* reconfiguring: a dummy word is queued and held. Let it run (START_AT ends the
             * hold) and drop what it samples, so the port is idle before PERIOD changes. */
            R(k, START_AT) = mt_now();
            while (mt_port_busy(k))
                ;
            while (R(k, STATUS) & (7u << 3))
                (void)R(k, RX);
        }
        mt_port_config(k, &c);
        mt_port_clear_flags(k);
        u->rx_armed = 0;
        u->rx_regs = &R(k, 0);
        /* line idle (high): watch for the first start bit right away. (If a frame is going
         * by at this moment, its first low data bit would look like a start bit; such a
         * frame comes out as garbage or an error, and the receiver resyncs.) */
        if ((MT_GPIO_IN >> u->rx_pin) & 1u)
            rx_arm(u);
        u->rx_thread = MT_NUM_THREADS;
        u->rx_head = u->rx_tail = u->rx_overruns = 0;
    }
}

void uart_init(uart_t *u, unsigned tx_port, unsigned tx_pin, unsigned rx_port, unsigned rx_pin,
               uint32_t period_cycles) {
    u->tx_port = tx_port;
    u->rx_port = rx_port;
    u->tx_pin = tx_pin;
    u->rx_pin = rx_pin;
    u->period = period_cycles;
    u->rx_armed = 0;                      /* no dummy word queued yet */
    u->data_bits = 8;
    u->parity = UART_PARITY_NONE;
    u->stop_bits = 1;
    configure(u);
}

void uart_set_format(uart_t *u, unsigned data_bits, unsigned parity, unsigned stop_bits) {
    u->data_bits = data_bits;
    u->parity = parity;
    u->stop_bits = stop_bits;
    configure(u);
}

/* ------------------------------------------------------------------------------------ TX */

__attribute__((noinline)) static uint32_t tx_parity(const uart_t *u, uint32_t w) {
    return w | parity_of(w >> 1, u->data_bits, u->parity) << (1u + u->data_bits);
}

void uart_putc(uart_t *u, unsigned c) {
    /* bit 0 = start bit (0), then data; tx_ones has the stop bits (1) */
    uint32_t w = ((c & u->data_mask) << 1) | u->tx_ones;
    if (u->parity != UART_PARITY_NONE)
        w = tx_parity(u, w);
    *u->tx_reg = w;                       /* TX FIFO; waits while it is full */
}

void uart_write(uart_t *u, const uint8_t *buf, unsigned n) {
    for (unsigned i = 0; i < n; i++)
        uart_putc(u, buf[i]);
}

void uart_puts(uart_t *u, const char *s) {
    while (*s)
        uart_putc(u, (uint8_t)*s++);
}

void uart_flush(uart_t *u) {
    while (mt_port_busy(u->tx_port))
        ;
}

/* ------------------------------------------------------------------------------------ RX */

/* Arm the receiver for the next frame (Plan 3: start on event). The watcher looks for the
 * start bit with WAIT[2] set, so when it fires at cycle E the port itself starts the receive
 * at E + P: bit i (data, parity, stop) is sampled at E + (i+1)*P + P/2 with no software in the
 * timing path. The dummy TX word that clocks the receive is queued right away; the port holds
 * it until the start edge. Called while the line is high, so "low" fires at the start bit's
 * falling edge (an edge a few cycles before the store fires at once, a few cycles late: well
 * inside the half-bit sampling margin).
 * Invariant: rx_armed = 1 <=> exactly one dummy word is queued for the next frame. */
#define RX_ARM(r, cond) do { \
        (r)[WAIT / 4] = (cond) | MT_WAIT_START; \
        (r)[TX / 4] = 0; \
    } while (0)

static void rx_arm(uart_t *u) {
    RX_ARM(u->rx_regs, MT_WAIT_LOW);
    u->rx_armed = 1;
}

/* After an error the line may be anywhere inside a frame: wait until it has been high for a
 * whole frame, then arm. budget = bit periods allowed (0 = no limit). Returns 0 or
 * UART_TIMEOUT. Only called with rx_armed = 0 (no dummy word queued: these plain WAITs end
 * any start-on-event hold). */
static int rx_resync(uart_t *u, unsigned budget) {
    unsigned k = u->rx_port;
    unsigned frame = 2u + u->data_bits + par_bits(u);
    uint32_t t_start = mt_now();
    for (int phase = 0;; phase ^= 1) {
        /* phase 0: is the line low anywhere in the next frame?  phase 1: wait for high */
        unsigned to = phase ? 0u : frame;
        if (budget) {
            uint32_t used = (mt_now() - t_start) / u->period;
            if (used >= budget)
                return UART_TIMEOUT;
            uint32_t left = budget - used;
            if (phase || left < to)
                to = left > 0xFFFFu ? 0xFFFFu : left;
        }
        R(k, WAIT) = (phase ? MT_WAIT_HIGH : MT_WAIT_LOW) | to << 16;
        (void)R(k, EVENT);
        if (R(k, STATUS) & MT_STATUS_TIMEOUT) {
            if (phase == 0 && to == frame) {
                rx_arm(u);                /* idle for a whole frame: in sync again */
                return 0;
            }
            return UART_TIMEOUT;
        }
    }
}

/* Check one sampled word (data, parity, stop bit). */
__attribute__((noinline)) static int rx_decode_slow(uart_t *u, uint32_t w, int late) {
    if (!(w & u->rx_stop_mask))
        return UART_ERR_FRAMING;
    if (late)
        return UART_ERR_LATE;
    unsigned nd = u->data_bits;
    unsigned d = w & ((1u << nd) - 1u);
    if (u->parity != UART_PARITY_NONE && ((w >> nd) & 1u) != parity_of(d, nd, u->parity))
        return UART_ERR_PARITY;
    return (int)d;
}

static inline __attribute__((always_inline)) int rx_decode(uart_t *u, uint32_t w, int late) {
    if ((w & u->rx_stop_mask) && !late && u->parity == UART_PARITY_NONE)
        return (int)(w & u->data_mask);   /* fast path: 8N1 and friends */
    return rx_decode_slow(u, w, late);
}

/* Take the next sampled frame (blocks until its stop bit has been sampled) and arm for the
 * following one first thing: we are in the stop bit, half a bit before the next start edge
 * can come. A low stop bit (framing error) leaves the receiver unarmed, so the next call
 * resyncs instead of taking the line's level for a start bit. */
static inline __attribute__((always_inline)) int rx_finish(uart_t *u) {
    volatile uint32_t *r = u->rx_regs;
    /* The WAIT store must follow the RX load as closely as possible: a sender running a few %
     * fast puts its next start edge only a few cycles after our stop-bit sample, and every
     * cycle the watcher is armed late moves all samples of the next frame later. So the stop
     * mask and the WAIT value are read into registers before the (blocking) RX load (volatile
     * reads stay in order: the compiler cannot move them into the critical path), the WAIT
     * store comes first and the stop bit is checked after it. */
    volatile uint32_t arm_v = MT_WAIT_LOW | MT_WAIT_START;
    uint32_t arm = arm_v;
    uint32_t stop = *(volatile uint32_t *)&u->rx_stop_mask;
    uint32_t w = r[RX / 4];
    r[WAIT / 4] = arm;
    if (w & stop)
        r[TX / 4] = 0;                    /* the held dummy word for the next frame */
    else
        u->rx_armed = 0;                  /* framing error: no dummy queued, resync next */
    int late = (r[STATUS / 4] & MT_STATUS_LATE) != 0;   /* only if the dummy word came late */
    if (late)
        r[STATUS / 4] = MT_STATUS_LATE;
    return rx_decode(u, w, late);
}

static inline __attribute__((always_inline)) int rx_getc(uart_t *u) {
    if (!u->rx_armed)
        rx_resync(u, 0);
    return rx_finish(u);
}

static int rx_getc_timeout(uart_t *u, unsigned timeout_bits) {
    if (timeout_bits == 0)
        timeout_bits = 1;
    if (timeout_bits > 0xFFFFu)
        timeout_bits = 0xFFFFu;
    volatile uint32_t *r = u->rx_regs;
    if (!u->rx_armed && rx_resync(u, timeout_bits) != 0)
        return UART_TIMEOUT;
    /* No start bit yet (STATUS[10]: the watcher is still armed): re-arm it with the timeout.
     * The dummy word stays queued and held. If the edge comes between the check and the
     * store, the new "low" watcher fires at once, a few cycles late (inside the margin). */
    uint32_t arm = MT_WAIT_LOW | MT_WAIT_START | timeout_bits << 16;
    if (r[STATUS / 4] & MT_STATUS_WAIT_ARMED)
        r[WAIT / 4] = arm;
    (void)r[EVENT / 4];
    if (r[STATUS / 4] & MT_STATUS_TIMEOUT) {
        /* the line stayed high: keep watching (the hold and the dummy word stay) */
        r[WAIT / 4] = MT_WAIT_LOW | MT_WAIT_START;
        return UART_TIMEOUT;
    }
    return rx_finish(u);
}

/* ------------------------------------------------------------------ background receiver */

static uart_t *volatile rx_thread_uart[MT_NUM_THREADS];

/* The receive thread does only the time-critical part and leaves the checks to the reader:
 * it puts each raw sampled word (bit 31 = LATE) in the buffer. The sampling itself needs no
 * software timing (start on event); the thread only has to re-arm within about half a bit of
 * each stop-bit sample (two stores right after the RX load). After a framing error it does
 * not resync on an idle frame (that would cost time on every byte); like a hardware UART it
 * waits for the next falling edge, so if the line is in the middle of a frame the next bytes
 * may come out wrong until it idles. */
static void rx_thread_main(void) {
    uart_t *u = rx_thread_uart[mt_hartid()];
    if (!u->rx_armed)
        rx_resync(u, 0);
    volatile uint32_t *r = u->rx_regs;
    uint32_t stop = u->rx_stop_mask;
    unsigned h = u->rx_head;
    volatile uint32_t arm_v = MT_WAIT_LOW | MT_WAIT_START;
    uint32_t arm = arm_v;                 /* in a register: one store right after the load */
    for (;;) {
        uint32_t w = r[RX / 4];
        /* next start bit, first thing (see rx_finish). "Low" also catches an edge that came a
         * few cycles before this store (a sender running fast); after a framing error (stop
         * bit low, line maybe still low) it is replaced by "falling edge", which waits for the
         * line to go high first, as a hardware UART does. */
        r[WAIT / 4] = arm;
        r[TX / 4] = 0;
        if (!(w & stop))
            r[WAIT / 4] = MT_WAIT_FALL | MT_WAIT_START;
        uint32_t late = r[STATUS / 4] & MT_STATUS_LATE;
        if (late)
            r[STATUS / 4] = MT_STATUS_LATE;
        /* no full check here (it would cost time): the reader notices overruns */
        u->rx_buf[h & (UART_RX_BUF - 1u)] = w | late << 24;
        u->rx_head = ++h;
    }
}

void uart_rx_thread_start(uart_t *u, unsigned h) {
    rx_thread_uart[h] = u;
    u->rx_thread = h;
    mt_thread_start(h, rx_thread_main);
}

/* Take the oldest word from the buffer (caller checked it is not empty). If the receive
 * thread got more than UART_RX_BUF ahead, the oldest bytes were overwritten: skip them and
 * count them in rx_overruns. */
static int buf_pop(uart_t *u) {
    for (;;) {
        unsigned t = u->rx_tail;
        unsigned ahead = u->rx_head - t;
        if (ahead > UART_RX_BUF) {
            u->rx_overruns += ahead - UART_RX_BUF;
            u->rx_tail = u->rx_head - UART_RX_BUF;
            continue;
        }
        uint32_t w = u->rx_buf[t & (UART_RX_BUF - 1u)];
        if (u->rx_head - t > UART_RX_BUF)
            continue;                     /* overwritten while we read it */
        u->rx_tail = t + 1u;
        return rx_decode(u, w & 0x7FFFFFFFu, (w >> 31) & 1u);
    }
}

int uart_getc(uart_t *u) {
    if (u->rx_thread == MT_NUM_THREADS)
        return rx_getc(u);
    while (u->rx_head == u->rx_tail)
        ;
    return buf_pop(u);
}

int uart_getc_timeout(uart_t *u, unsigned timeout_bits) {
    if (u->rx_thread == MT_NUM_THREADS)
        return rx_getc_timeout(u, timeout_bits);
    uint32_t t0 = mt_now(), limit = timeout_bits * u->period;
    while (u->rx_head == u->rx_tail)
        if (mt_now() - t0 >= limit)
            return UART_TIMEOUT;
    return buf_pop(u);
}
