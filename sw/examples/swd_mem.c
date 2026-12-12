/* SWD demo: switch an SWJ-DP from JTAG to SWD, read DPIDR, power up the debug domain, read
 * the MEM-AP's IDR, write a word to target memory and read it back, then provoke a FAULT
 * (an access to an address with no memory), see STICKYERR, clear it with ABORT and carry on.
 * Results stay in DMEM.
 *   SWCLK uo_out[4], SWDIO uio[2] (needs a pull-up); port 0.
 * The host may change the settings below after loading and before starting. */
#include "swd.h"

volatile uint32_t period = 12;              /* clock cycles per SWCLK */
volatile uint32_t skip_switch = 0;          /* 1: no JTAG-to-SWD sequence (target stays mute) */
volatile uint32_t mem_addr = 0x20000010u;
volatile uint32_t mem_value = 0xC0FFEE42u;
volatile uint32_t bad_addr = 0x40000000u;   /* no memory there: the access faults */

volatile int32_t rc_dpidr;
volatile uint32_t dpidr;
volatile uint32_t parity_errors;            /* DPIDR reads that failed the parity check */
volatile uint32_t pwr_polls;                /* CTRL/STAT reads until both power-up ACKs */
volatile uint32_t ctrlstat;
volatile uint32_t ap_idr;
volatile int32_t rc_write, rc_read;         /* first error of the write / read-back sequence */
volatile uint32_t readback;
volatile int32_t rc_fault;                  /* the RDBUFF read after the bad access (FAULT) */
volatile uint32_t stat_fault;               /* CTRL/STAT then: STICKYERR (bit 5) set */
volatile uint32_t stat_cleared;             /* CTRL/STAT after ABORT.STKERRCLR */
volatile int32_t rc_after;                  /* write + read back after recovery */
volatile uint32_t readback2;
volatile uint32_t waits;                    /* WAIT answers retried by the driver */
volatile uint32_t done;                     /* 0x600D at the end */

static int first_err(int a, int b) { return a ? a : b; }

/* write a word, then read it back through TAR + DRW (posted) + RDBUFF */
static int mem_write(swd_t *s, uint32_t addr, uint32_t v) {
    int r = swd_write(s, SWD_AP, SWD_AP_TAR, addr);
    return first_err(r, swd_write(s, SWD_AP, SWD_AP_DRW, v));
}

static int mem_read(swd_t *s, uint32_t addr, uint32_t *v) {
    uint32_t dummy;
    int r = swd_write(s, SWD_AP, SWD_AP_TAR, addr);
    r = first_err(r, swd_read(s, SWD_AP, SWD_AP_DRW, &dummy));
    return first_err(r, swd_read(s, SWD_DP, SWD_DP_RDBUFF, v));
}

int main(void) {
    swd_t s;
    uint32_t v;
    swd_init(&s, 0, MT_PIN_UO(4), MT_PIN_UIO(2), period);

    if (skip_switch)
        swd_line_reset(&s);
    else
        swd_jtag_to_swd(&s);
    int r = swd_read(&s, SWD_DP, SWD_DP_DPIDR, &v);
    if (r == SWD_ERR_PARITY) {                 /* one retry after a bad parity bit */
        parity_errors++;
        r = swd_read(&s, SWD_DP, SWD_DP_DPIDR, &v);
    }
    rc_dpidr = r;
    dpidr = v;
    if (r) {
        done = 0x600D;
        return 0;
    }

    /* clear sticky flags, select AP 0 bank 0, request debug + system power-up and wait */
    swd_write(&s, SWD_DP, SWD_DP_ABORT, 0x1E);
    swd_write(&s, SWD_DP, SWD_DP_SELECT, 0);
    swd_write(&s, SWD_DP, SWD_DP_CTRLSTAT, 0x50000000u);
    do {
        swd_read(&s, SWD_DP, SWD_DP_CTRLSTAT, &v);
        pwr_polls++;
    } while ((v & 0xA0000000u) != 0xA0000000u && pwr_polls < 100u);
    ctrlstat = v;

    /* AP IDR (bank 0xF, register 0xC): posted read, then RDBUFF */
    swd_write(&s, SWD_DP, SWD_DP_SELECT, 0xF0);
    swd_read(&s, SWD_AP, SWD_AP_IDR & 0xFu, &v);
    swd_read(&s, SWD_DP, SWD_DP_RDBUFF, &v);
    ap_idr = v;
    swd_write(&s, SWD_DP, SWD_DP_SELECT, 0);

    /* 32-bit accesses, no address increment */
    r = swd_write(&s, SWD_AP, SWD_AP_CSW, 0x23000002u);
    rc_write = first_err(r, mem_write(&s, mem_addr, mem_value));
    rc_read = mem_read(&s, mem_addr, &v);
    readback = v;

    /* FAULT: the posted read of a missing address fails in the target; the next access
     * (RDBUFF) is answered FAULT and STICKYERR is set until ABORT.STKERRCLR clears it */
    swd_write(&s, SWD_AP, SWD_AP_TAR, bad_addr);
    swd_read(&s, SWD_AP, SWD_AP_DRW, &v);
    rc_fault = swd_read(&s, SWD_DP, SWD_DP_RDBUFF, &v);
    swd_read(&s, SWD_DP, SWD_DP_CTRLSTAT, &v);
    stat_fault = v;
    swd_write(&s, SWD_DP, SWD_DP_ABORT, 0x04);
    swd_read(&s, SWD_DP, SWD_DP_CTRLSTAT, &v);
    stat_cleared = v;

    r = mem_write(&s, mem_addr + 4u, ~mem_value);
    rc_after = first_err(r, mem_read(&s, mem_addr + 4u, &v));
    readback2 = v;

    waits = s.waits;
    done = 0x600D;
    return 0;
}
