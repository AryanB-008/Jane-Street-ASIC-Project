/* ARM Serial Wire Debug (SWD, ADIv5) host on one timed port. Plain C over metronome.h.
 *
 * One port does SWCLK (its clock-out pin, mode 0: low when idle, rising in the middle of each
 * bit) and SWDIO (its out pin and its in pin: the same uio pin). The target samples SWDIO on
 * the rising edge and changes it just after a rising edge; the port samples just before the
 * rising edge, so it reads what the target put out on the previous one. LSB first.
 *
 * Direction of SWDIO (turnaround): the port cannot switch a pin between driving and
 * listening on an exact cycle. So the host drives SWDIO push-pull while it sends (request,
 * write data, idle cycles, line reset) and switches the port to open-drain while the target
 * may drive (turnaround, ACK, read data): an open-drain port sending all ones never drives
 * the pin, and it still samples it. The switch is a CFG write made while the port is idle,
 * i.e. while SWCLK is stopped low between two words. SWD allows SWCLK to stop at any time, so
 * each turnaround is still exactly one SWCLK cycle; it only lasts longer in time. SWDIO needs
 * the pull-up the ADIv5 spec asks for (it holds the line high while nobody drives).
 *
 * Packets: request (8 bits, host), turnaround (1), ACK (3, target), then
 *   read : data (32) + parity (1) from the target, turnaround (1);
 *   write: turnaround (1), data (32) + parity (1) from the host;
 * and 8 idle cycles (SWDIO low) after every packet. WAIT is retried up to `retries` times;
 * FAULT, no answer and bad read parity are returned to the caller.
 */
#ifndef SWD_H
#define SWD_H

#include <stdint.h>
#include "metronome.h"

enum { SWD_OK = 0, SWD_ERR_WAIT = -1, SWD_ERR_FAULT = -2, SWD_ERR_NOACK = -3,
       SWD_ERR_PARITY = -4 };
enum { SWD_DP = 0, SWD_AP = 1 };

/* DP registers (A[3:2] << 2) */
#define SWD_DP_DPIDR    0x0u    /* read */
#define SWD_DP_ABORT    0x0u    /* write */
#define SWD_DP_CTRLSTAT 0x4u
#define SWD_DP_SELECT   0x8u    /* write */
#define SWD_DP_RDBUFF   0xCu    /* read */
/* MEM-AP registers (low 4 bits; the bank, bits [7:4], goes in DP SELECT) */
#define SWD_AP_CSW      0x00u
#define SWD_AP_TAR      0x04u
#define SWD_AP_DRW      0x0Cu
#define SWD_AP_IDR      0xFCu

typedef struct {
    unsigned port;
    uint32_t cfg;           /* CFG without the open-drain bit */
    unsigned width;         /* current WIDTH of the port */
    unsigned drive;         /* 1 push-pull (host drives SWDIO), 0 open-drain (released) */
    unsigned retries;       /* WAIT retries per access (default 16) */
    uint32_t waits;         /* WAIT answers seen so far (statistics) */
    unsigned last_ack;      /* ACK bits of the last packet (1 OK, 2 WAIT, 4 FAULT, 7 none) */
} swd_t;

/* swdio_pin must be a uio pin (7..14): it is read back and released for the target. */
void swd_init(swd_t *s, unsigned port, unsigned swclk_pin, unsigned swdio_pin,
              uint32_t period);
/* Line reset: 64 cycles with SWDIO high, then 8 idle cycles. */
void swd_line_reset(swd_t *s);
/* SWJ-DP: line reset, the 16-bit JTAG-to-SWD select sequence 0xE79E, line reset, idle. */
void swd_jtag_to_swd(swd_t *s);
/* One access; ap = SWD_DP / SWD_AP, addr = A[3:2] << 2. Return SWD_OK or SWD_ERR_*.
 * AP reads are posted (ADIv5): the value returned is from the previous AP read; read
 * DP RDBUFF to get the last one. */
int swd_read(swd_t *s, unsigned ap, unsigned addr, uint32_t *value);
int swd_write(swd_t *s, unsigned ap, unsigned addr, uint32_t value);

#endif
