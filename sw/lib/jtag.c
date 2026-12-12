/* JTAG controller on two timed ports. Overview in include/jtag.h. */
#include "jtag.h"

/* TAP next state: low nibble for TMS = 0, high nibble for TMS = 1 (IEEE 1149.1 figure 6-1). */
static const uint8_t next_state[16] = {
    [JTAG_RESET]      = JTAG_IDLE       | JTAG_RESET << 4,
    [JTAG_IDLE]       = JTAG_IDLE       | JTAG_SELECT_DR << 4,
    [JTAG_SELECT_DR]  = JTAG_CAPTURE_DR | JTAG_SELECT_IR << 4,
    [JTAG_CAPTURE_DR] = JTAG_SHIFT_DR   | JTAG_EXIT1_DR << 4,
    [JTAG_SHIFT_DR]   = JTAG_SHIFT_DR   | JTAG_EXIT1_DR << 4,
    [JTAG_EXIT1_DR]   = JTAG_PAUSE_DR   | JTAG_UPDATE_DR << 4,
    [JTAG_PAUSE_DR]   = JTAG_PAUSE_DR   | JTAG_EXIT2_DR << 4,
    [JTAG_EXIT2_DR]   = JTAG_SHIFT_DR   | JTAG_UPDATE_DR << 4,
    [JTAG_UPDATE_DR]  = JTAG_IDLE       | JTAG_SELECT_DR << 4,
    [JTAG_SELECT_IR]  = JTAG_CAPTURE_IR | JTAG_RESET << 4,
    [JTAG_CAPTURE_IR] = JTAG_SHIFT_IR   | JTAG_EXIT1_IR << 4,
    [JTAG_SHIFT_IR]   = JTAG_SHIFT_IR   | JTAG_EXIT1_IR << 4,
    [JTAG_EXIT1_IR]   = JTAG_PAUSE_IR   | JTAG_UPDATE_IR << 4,
    [JTAG_PAUSE_IR]   = JTAG_PAUSE_IR   | JTAG_EXIT2_IR << 4,
    [JTAG_EXIT2_IR]   = JTAG_SHIFT_IR   | JTAG_UPDATE_IR << 4,
    [JTAG_UPDATE_IR]  = JTAG_IDLE       | JTAG_SELECT_DR << 4,
};

static unsigned step(unsigned s, unsigned tms) { return (next_state[s] >> (tms ? 4 : 0)) & 15u; }

void jtag_init(jtag_t *j, unsigned port_a, unsigned port_b, unsigned tck_pin, unsigned tdi_pin,
               unsigned tdo_pin, unsigned tms_pin, uint32_t period) {
    j->port_a = port_a;
    j->port_b = port_b;
    j->period = period;
    j->width = 32;
    j->state = JTAG_RESET;           /* unknown until jtag_reset() */
    j->late = 0;
    /* TDI and TMS rest high, TCK low (mode 0) */
    mt_port_setup(port_a, MT_CFG_PINS(tdi_pin, tdo_pin, tck_pin) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH | MT_CFG_CLK_OUT, period, 32);
    mt_port_setup(port_b, MT_CFG_PINS(tms_pin, MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH, period, 32);
    j->t_free = mt_now();
}

uint32_t jtag_clock(jtag_t *j, uint32_t tms, uint32_t tdi, unsigned n) {
    unsigned a = j->port_a, b = j->port_b;
    if (n != j->width) {             /* WIDTH may only change while both ports are idle */
        while (mt_port_busy(a) || mt_port_busy(b))
            ;
        MT_PORT_WIDTH(a) = n;
        MT_PORT_WIDTH(b) = n;
        j->width = n;
    }
    uint32_t t = mt_now() + JTAG_LEAD;
    if ((int32_t)(j->t_free - t) > 0)
        t = j->t_free;               /* not before the previous word has ended */
    mt_port_start_at(b, t);
    mt_port_start_at(a, t);
    mt_port_put(b, tms);
    mt_port_put(a, tdi);
    j->t_free = t + n * j->period;
    for (unsigned i = 0; i < n; i++)
        j->state = step(j->state, (tms >> i) & 1u);
    uint32_t r = mt_port_get(a);
    if ((mt_port_status(a) | mt_port_status(b)) & MT_STATUS_LATE) {
        j->late = 1;
        mt_port_clear_flags(a);
        mt_port_clear_flags(b);
    }
    return n < 32 ? r & ((1u << n) - 1u) : r;
}

void jtag_reset(jtag_t *j) {
    jtag_clock(j, 0x1Fu, ~0u, 5);
    j->state = JTAG_RESET;
}

void jtag_goto(jtag_t *j, unsigned target) {
    /* breadth-first search over the 16 states from the tracked one */
    uint8_t from[16], queue[16];
    unsigned head = 0, tail = 0, s = j->state;
    for (unsigned i = 0; i < 16; i++)
        from[i] = 0xFF;
    from[s] = (uint8_t)s;
    queue[tail++] = (uint8_t)s;
    while (head < tail) {
        unsigned u = queue[head++];
        if (u == target)
            break;
        for (unsigned b = 0; b < 2; b++) {
            unsigned v = step(u, b);
            if (from[v] == 0xFF) {
                from[v] = (uint8_t)u;
                queue[tail++] = (uint8_t)v;
            }
        }
    }
    /* walk back from the target: the last move ends up in bit 0, so reverse at the end */
    uint32_t rev = 0, tms = 0;
    unsigned n = 0;
    for (unsigned v = target & 15u; v != s; v = from[v], n++)
        rev = rev << 1 | (step(from[v], 1) == v);
    for (unsigned i = 0; i < n; i++)
        tms |= ((rev >> i) & 1u) << (n - 1u - i);
    if (n)
        jtag_clock(j, tms, ~0u, n);
}

int jtag_scan(jtag_t *j, int ir, const uint32_t *tdi, uint32_t *tdo, unsigned n, unsigned end) {
    j->late = 0;
    jtag_goto(j, ir ? JTAG_SHIFT_IR : JTAG_SHIFT_DR);
    for (unsigned i = 0; i < n; i += 32) {
        unsigned k = n - i > 32u ? 32u : n - i;
        uint32_t tms = i + k == n ? 1u << (k - 1u) : 0u;   /* leave Shift on the last bit */
        uint32_t r = jtag_clock(j, tms, tdi ? tdi[i / 32u] : ~0u, k);
        if (tdo)
            tdo[i / 32u] = r;
    }
    jtag_goto(j, end);
    return j->late ? -1 : 0;
}
