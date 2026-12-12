/* JTAG demo: find the devices on a scan chain, read their IDCODEs, measure the total
 * instruction register length, check the chain with BYPASS, then select IDCODE on one device
 * while the other is in BYPASS. Results stay in DMEM.
 *   TCK uo_out[4], TDI uo_out[5], TMS uo_out[6], TDO uio[3]; ports 0 (TCK/TDI/TDO) and 1 (TMS).
 * The host may change the settings below after loading and before starting. */
#include "jtag.h"

volatile uint32_t period = 8;               /* clock cycles per TCK */
/* step 4: the device nearest TDO gets ir_near (ir_len_near bits), the next one ir_far */
volatile uint32_t ir_len_near = 5, ir_near = 0x1F;     /* BYPASS */
volatile uint32_t ir_far = 0xE;                          /* IDCODE */
volatile uint32_t pattern = 0xC0DE5A3Bu;    /* sent through the BYPASS chain (bit 0 must be 1) */

volatile uint32_t ndev;                     /* devices found */
volatile uint32_t idcode[4];                /* [0] = nearest TDO */
volatile uint32_t ir_capture;               /* first 32 bits out of Capture-IR */
volatile uint32_t ir_total;                 /* sum of all IR lengths */
volatile uint32_t bypass_len;               /* bits of delay in BYPASS = number of devices */
volatile uint32_t bypass_echo;              /* pattern as it came out of the chain */
volatile uint32_t sel_bypass_bit;           /* step 4: the BYPASS device's bit (0) */
volatile uint32_t sel_idcode;               /* step 4: the other device's IDCODE */
volatile uint32_t end_state;                /* tracked TAP state at the end (JTAG_IDLE) */
volatile uint32_t late;                     /* scans that started late (0) */
volatile uint32_t done;                     /* 0x600D at the end */

/* n (<= 32) bits starting at bit pos of a little-endian bit string */
static uint32_t bits(const uint32_t *w, unsigned pos, unsigned n) {
    uint32_t v = w[pos / 32u] >> (pos % 32u);
    if (pos % 32u)
        v |= w[pos / 32u + 1u] << (32u - pos % 32u);
    return n < 32u ? v & ((1u << n) - 1u) : v;
}

int main(void) {
    jtag_t j;
    uint32_t tdi[4], tdo[4];
    jtag_init(&j, 0, 1, MT_PIN_UO(4), MT_PIN_UO(5), MT_PIN_UIO(3), MT_PIN_UO(6), period);

    /* 1. Test-Logic-Reset loads IDCODE (or BYPASS) into every DR. Shift 96 ones through: a
     * device with IDCODE gives 32 bits starting with a 1, a BYPASS-only one a single 0; the
     * ones shifted in from TDI end the list (an all-ones "IDCODE"). */
    jtag_reset(&j);
    late += jtag_scan(&j, 0, 0, tdo, 96, JTAG_IDLE) != 0;
    unsigned pos = 0, n = 0;
    while (pos + 32u <= 96u && n < 4u) {
        if (bits(tdo, pos, 1)) {
            uint32_t id = bits(tdo, pos, 32);
            if (id == 0xFFFFFFFFu)
                break;
            idcode[n++] = id;
            pos += 32;
        } else {
            idcode[n++] = 0;
            pos += 1;
        }
    }
    ndev = n;

    /* 2. IR length: shift 32 zeros then 32 ones through all instruction registers. The first
     * bits out are the Capture-IR values (...01 per device); the first 1 at or after bit 32 is
     * the first of the ones, delayed by the total IR length. All IRs then hold ones = BYPASS. */
    tdi[0] = 0;
    tdi[1] = ~0u;
    late += jtag_scan(&j, 1, tdi, tdo, 64, JTAG_IDLE) != 0;
    ir_capture = tdo[0];
    for (pos = 32; pos < 64u && !bits(tdo, pos, 1); pos++)
        ;
    ir_total = pos - 32u;

    /* 3. BYPASS chain test: every device is a 1-bit register that captures 0. Send the pattern
     * then zeros: the zeros captured come out first, one per device, then the pattern. */
    tdi[0] = pattern;
    tdi[1] = 0;
    late += jtag_scan(&j, 0, tdi, tdo, 64, JTAG_IDLE) != 0;
    for (pos = 0; pos < 32u && !bits(tdo, pos, 1); pos++)
        ;
    bypass_len = pos;
    bypass_echo = bits(tdo, pos, 32);

    /* 4. IDCODE on the far device, BYPASS on the near one (the bits shifted first travel
     * furthest, so the near device's instruction is the low bits). End the IR scan in
     * Pause-IR and go from there straight to the DR scan (Exit2-IR, Update-IR, ...). */
    tdi[0] = ir_near | ir_far << ir_len_near;
    late += jtag_scan(&j, 1, tdi, 0, ir_total, JTAG_PAUSE_IR) != 0;
    late += jtag_scan(&j, 0, 0, tdo, 33, JTAG_IDLE) != 0;
    sel_bypass_bit = tdo[0] & 1u;
    sel_idcode = bits(tdo, 1, 32);

    end_state = j.state;
    done = 0x600D;
    return 0;
}
