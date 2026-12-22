/* Metronome C API. Plain C over memory-mapped registers; no special compiler support. */
#ifndef METRONOME_H
#define METRONOME_H

#include <stdint.h>

#define MT_F_CLK        60000000u     /* core clock, Hz */
#define MT_NUM_THREADS  4

/* Memory-mapped registers */
#define MT_REG(addr)        (*(volatile uint32_t *)(uintptr_t)(addr))
#define MT_THREAD_ENABLE    MT_REG(0x20000000u)  /* write 1s to start threads; read = running */
#define MT_START_PC(h)      MT_REG(0x20000010u + 4u * (h))
#define MT_GPIO_OUT         MT_REG(0x20000100u)  /* 20 bits, see pin index in docs */
#define MT_GPIO_OE          MT_REG(0x20000104u)  /* 8 bits: output enables of uio[7:0] */
#define MT_GPIO_IN          MT_REG(0x20000108u)  /* 20 bits, synchronized pin levels */
/* Write-1-to-set / write-1-to-clear aliases (write-only): only the bits written as 1 change,
 * so several threads can share GPIO_OUT / GPIO_OE without read-modify-write races. */
#define MT_GPIO_OUT_SET     MT_REG(0x20000110u)
#define MT_GPIO_OUT_CLR     MT_REG(0x20000114u)
#define MT_GPIO_OE_SET      MT_REG(0x20000118u)
#define MT_GPIO_OE_CLR      MT_REG(0x2000011Cu)
#define MT_NOW              MT_REG(0x20000200u)  /* cycles since reset (wraps) */
#define MT_WAIT_UNTIL       MT_REG(0x20000204u)  /* store blocks until NOW reaches the value */

/* Cycle counter. Compare times with mt_reached() / differences, never with < directly. */
static inline uint32_t mt_now(void) { return MT_NOW; }

/* 1 if time t has been reached (wrap-safe). */
static inline int mt_reached(uint32_t t) { return (int32_t)(mt_now() - t) >= 0; }

/* Block this thread until cycle t. Returns immediately if t is already past.
 * Other threads keep running at full speed while this one waits. */
static inline void mt_wait_until(uint32_t t) { MT_WAIT_UNTIL = t; }

/* Block for n cycles from now. */
static inline void mt_delay(uint32_t n) { mt_wait_until(mt_now() + n); }

static inline unsigned mt_hartid(void) {
    unsigned id;
    __asm__ volatile("csrr %0, mhartid" : "=r"(id));
    return id;
}

/* Start thread h running fn() on its own stack. No effect if thread h is already running. */
extern void (*volatile __mt_entry[MT_NUM_THREADS])(void);
void _start(void);
static inline void mt_thread_start(unsigned h, void (*fn)(void)) {
    __mt_entry[h] = fn;
    MT_START_PC(h) = (uint32_t)(uintptr_t)&_start;
    MT_THREAD_ENABLE = 1u << h;
}

/* 1 while thread h is running (not stopped or faulted). */
static inline int mt_thread_running(unsigned h) { return (MT_THREAD_ENABLE >> h) & 1u; }

static inline void mt_gpio_write(uint32_t v) { MT_GPIO_OUT = v; }
static inline uint32_t mt_gpio_read(void) { return MT_GPIO_IN; }
static inline void mt_gpio_set_oe(uint32_t mask) { MT_GPIO_OE = mask; }
/* Set / clear only the pins in `mask` (atomic: safe when threads share the GPIO registers). */
static inline void mt_gpio_set(uint32_t mask) { MT_GPIO_OUT_SET = mask; }
static inline void mt_gpio_clear(uint32_t mask) { MT_GPIO_OUT_CLR = mask; }
static inline void mt_gpio_oe_set(uint32_t mask) { MT_GPIO_OE_SET = mask; }
static inline void mt_gpio_oe_clear(uint32_t mask) { MT_GPIO_OE_CLR = mask; }

/* ------------------------------------------------------------------ timed ports
 * Four ports (0..3) put bits on pins at exact clock cycles. C decides what and when; the
 * hardware makes it happen on that cycle, no matter how fast the C code ran (as long as it
 * was early). Rules: docs/superpowers/plans/2026-12-10-plan2-timed-ports.md. */
#define MT_PORT_REG(k, off)  MT_REG(0x20001000u + 0x100u * (k) + (off))
#define MT_PORT_CFG(k)       MT_PORT_REG(k, 0x00)
#define MT_PORT_PERIOD(k)    MT_PORT_REG(k, 0x04)
#define MT_PORT_WIDTH(k)     MT_PORT_REG(k, 0x08)
#define MT_PORT_TX(k)        MT_PORT_REG(k, 0x0C)   /* store blocks while the TX FIFO is full */
#define MT_PORT_RX(k)        MT_PORT_REG(k, 0x10)   /* load blocks while the RX FIFO is empty */
#define MT_PORT_STATUS(k)    MT_PORT_REG(k, 0x14)
#define MT_PORT_START_AT(k)  MT_PORT_REG(k, 0x18)
#define MT_PORT_OUT_VAL(k)   MT_PORT_REG(k, 0x1C)
#define MT_PORT_OUT_AT(k)    MT_PORT_REG(k, 0x20)   /* store blocks while one is pending */
#define MT_PORT_WAIT(k)      MT_PORT_REG(k, 0x24)
#define MT_PORT_EVENT(k)     MT_PORT_REG(k, 0x28)   /* load blocks until the WAIT fires */
#define MT_PORT_CRC_POLY(k)  MT_PORT_REG(k, 0x40)
#define MT_PORT_CRC_VALUE(k) MT_PORT_REG(k, 0x44)
#define MT_PORT_CRC_CFG(k)   MT_PORT_REG(k, 0x48)

#define MT_PIN_NONE 31u
/* GPIO pin numbers: 0..6 = uo_out[0..6], 7..14 = uio[0..7], 15..19 = ui_in[3..7] (input only) */
#define MT_PIN_UO(n)  (n)
#define MT_PIN_UIO(n) (7u + (n))
#define MT_PIN_UI(n)  (15u + (n) - 3u)

typedef struct {
    unsigned out_pin, in_pin, clk_pin;   /* MT_PIN_NONE if unused */
    unsigned period;                     /* clock cycles per bit, 2..65535 */
    unsigned width;                      /* bits per word, 1..32 */
    unsigned lsb_first, idle_level, clk_out, cpol, cpha, open_drain;
} mt_port_cfg_t;

enum { MT_STATUS_LATE = 1u << 7, MT_STATUS_TIMEOUT = 1u << 8, MT_STATUS_RX_OVERFLOW = 1u << 9,
       MT_STATUS_WAIT_ARMED = 1u << 10 /* a WAIT is armed and has not fired (read only) */,
       MT_STATUS_START = 1u << 11,     /* FRAME: in pin fell while the clock was high (W1C) */
       MT_STATUS_STOP = 1u << 12 };    /* FRAME: in pin rose while the clock was high (W1C) */
enum { MT_WAIT_LOW = 0, MT_WAIT_HIGH = 1, MT_WAIT_RISE = 2, MT_WAIT_FALL = 3,
       /* start on event: when the condition is met at cycle E, the port starts its next
        * transfer at E + PERIOD (as if START_AT(E + PERIOD) were written at E). Until then no
        * transfer starts, so the word can be queued in advance. A timeout keeps that hold; a
        * START_AT write or a WAIT without this bit ends it. PERIOD must not change while armed. */
       MT_WAIT_START = 4 };

static inline void mt_port_config(unsigned k, const mt_port_cfg_t *c) {
    MT_PORT_PERIOD(k) = c->period;
    MT_PORT_WIDTH(k) = c->width;
    MT_PORT_CFG(k) = (c->out_pin & 31u) | (c->in_pin & 31u) << 5 | (c->clk_pin & 31u) << 10 |
                     (c->lsb_first & 1u) << 15 | (c->idle_level & 1u) << 16 |
                     (c->clk_out & 1u) << 17 | (c->cpol & 1u) << 18 | (c->cpha & 1u) << 19 |
                     (c->open_drain & 1u) << 20 | 1u << 31;
}
static inline void mt_port_disable(unsigned k) { MT_PORT_CFG(k) = 0; }
/* Out-of-line setup for drivers (sw/lib/port.c): PERIOD, WIDTH, then CFG = cfg | enable,
 * then clears the STATUS flags. cfg holds CFG bits [20:0] as mt_port_config() packs them.
 * One shared copy keeps programs with several drivers small (IMEM is 4 KB). */
void mt_port_setup(unsigned k, uint32_t cfg, uint32_t period, uint32_t width);
#define MT_CFG_PINS(out, in, clk) (((out) & 31u) | ((in) & 31u) << 5 | ((clk) & 31u) << 10)
enum { MT_CFG_LSB_FIRST = 1u << 15, MT_CFG_IDLE_HIGH = 1u << 16, MT_CFG_CLK_OUT = 1u << 17,
       MT_CFG_CPOL = 1u << 18, MT_CFG_CPHA = 1u << 19, MT_CFG_OPEN_DRAIN = 1u << 20 };

/* Queue a word to shift out (waits if the FIFO is full). */
static inline void mt_port_put(unsigned k, uint32_t w) { MT_PORT_TX(k) = w; }
/* Next received word (waits until one is there). */
static inline uint32_t mt_port_get(unsigned k) { return MT_PORT_RX(k); }
/* The next transfer starts exactly at cycle t. */
static inline void mt_port_start_at(unsigned k, uint32_t t) { MT_PORT_START_AT(k) = t; }
/* From cycle t on, the out pin rests at `level`. */
static inline void mt_port_out_at(unsigned k, unsigned level, uint32_t t) {
    MT_PORT_OUT_VAL(k) = level;
    MT_PORT_OUT_AT(k) = t;
}
/* Wait for the in pin (MT_WAIT_*); timeout in bit periods (0 = none). Returns the exact cycle
 * the condition (or the timeout) happened; check mt_port_timed_out() after a timeout. */
static inline uint32_t mt_port_wait(unsigned k, unsigned cond, unsigned timeout_periods) {
    MT_PORT_WAIT(k) = (cond & 3u) | (timeout_periods & 0xFFFFu) << 16;
    return MT_PORT_EVENT(k);
}
/* Arm the watcher without blocking (cond may include MT_WAIT_START); read the result later with
 * mt_port_event_time(), or poll mt_port_wait_armed(). */
static inline void mt_port_wait_arm(unsigned k, unsigned cond, unsigned timeout_periods) {
    MT_PORT_WAIT(k) = (cond & 7u) | (timeout_periods & 0xFFFFu) << 16;
}
static inline uint32_t mt_port_event_time(unsigned k) { return MT_PORT_EVENT(k); }
/* 1 while the last WAIT is armed and has not fired (EVENT_TIME would block). */
static inline int mt_port_wait_armed(unsigned k) {
    return (MT_PORT_STATUS(k) & MT_STATUS_WAIT_ARMED) != 0;
}
/* Receive one word that starts at an edge: the port samples bit i at E + (i+1)*P + P/2, where
 * E is the cycle `cond` (e.g. MT_WAIT_FALL for a UART start bit) is met. Arms the watcher with
 * start on event and queues the word that clocks the receive; read it with mt_port_get(). */
static inline void mt_port_recv_on(unsigned k, unsigned cond, unsigned timeout_periods) {
    mt_port_wait_arm(k, cond | MT_WAIT_START, timeout_periods);
    MT_PORT_TX(k) = 0;
}
static inline uint32_t mt_port_status(unsigned k) { return MT_PORT_STATUS(k); }
static inline int mt_port_timed_out(unsigned k) { return (MT_PORT_STATUS(k) & MT_STATUS_TIMEOUT) != 0; }
static inline int mt_port_late(unsigned k) { return (MT_PORT_STATUS(k) & MT_STATUS_LATE) != 0; }
static inline void mt_port_clear_flags(unsigned k) {
    MT_PORT_STATUS(k) = MT_STATUS_LATE | MT_STATUS_TIMEOUT | MT_STATUS_RX_OVERFLOW;
}
/* Busy = shifting or words queued. */
static inline int mt_port_busy(unsigned k) {
    uint32_t s = MT_PORT_STATUS(k);
    return ((s >> 6) & 1u) || (s & 7u);
}

/* CRC unit of port k: fed by the bits the port shifts out (feed=1) or in (feed=2).
 * reflected=1 for LSB-first protocols (USB, Ethernet). Final XOR is up to the caller.
 * poly is always given in normal form (as published, without the x^width term, e.g.
 * 0x04C11DB7 for CRC-32). With reflected=1 the hardware wants it bit-reversed over width bits,
 * so this reverses it here: the POLY register then reads back the reflected value
 * (0xEDB88320 for CRC-32, 0xA001 for CRC-16/USB). init is written to VALUE as given. */
static inline void mt_crc_config(unsigned k, unsigned width, uint32_t poly, unsigned reflected,
                                 unsigned feed, uint32_t init) {
    MT_PORT_CRC_CFG(k) = ((width - 1u) & 31u) | (reflected & 1u) << 5 | (feed & 3u) << 7;
    if (reflected & 1u) {
        uint32_t r = 0;
        unsigned w = ((width - 1u) & 31u) + 1u;
        for (unsigned i = 0; i < w; i++)
            r |= ((poly >> i) & 1u) << (w - 1u - i);
        poly = r;
    }
    MT_PORT_CRC_POLY(k) = poly;
    MT_PORT_CRC_VALUE(k) = init;
}
static inline uint32_t mt_crc_value(unsigned k) { return MT_PORT_CRC_VALUE(k); }

/* ------------------------------------------------------------------ edge capture ("sniffer")
 * With CFG bit 30 (MT_CFG_SNIFF) set, port k pushes one word into its RX FIFO for every change
 * of its in pin: bit 31 = the new level, bits 30..0 = NOW[30:0] of the first cycle that saw
 * it. A full FIFO drops the word and sets MT_STATUS_RX_OVERFLOW (so no edge is lost
 * silently). While sniffing, the port's own received words are not pushed; it may still
 * transmit. Pins 0..6 (uo_out) read the pin-mux output: the pad changes one cycle after the
 * captured time. Pins 7..19 are the synchronized pad inputs. */
#define MT_CFG_SNIFF (1u << 30)

/* Capture-only port k (claims no pins) on `pin`: selects the pin first, then sets SNIFF (the
 * in pin must not change in a write that leaves SNIFF set). Clears the STATUS flags. */
static inline void mt_port_sniff_start(unsigned k, unsigned pin) {
    uint32_t c = MT_CFG_PINS(MT_PIN_NONE, pin, MT_PIN_NONE);
    MT_PORT_CFG(k) = c;
    mt_port_clear_flags(k);
    MT_PORT_CFG(k) = c | MT_CFG_SNIFF;
}
static inline void mt_port_sniff_stop(unsigned k) { MT_PORT_CFG(k) = 0; }
/* Words waiting in the RX FIFO (0..4). */
static inline unsigned mt_port_rx_count(unsigned k) { return (MT_PORT_STATUS(k) >> 3) & 7u; }
/* Next captured edge (waits until there is one). */
static inline uint32_t mt_port_sniff_read(unsigned k) { return MT_PORT_RX(k); }
static inline unsigned mt_sniff_level(uint32_t w) { return w >> 31; }
/* Full 32-bit time of a captured word, given any time `ref` at or after the edge and less than
 * 2^31 cycles (35 s at 60 MHz) later, e.g. mt_now() right after reading it. */
static inline uint32_t mt_sniff_time(uint32_t w, uint32_t ref) {
    return ref - ((ref - w) & 0x7FFFFFFFu);
}
static inline int mt_port_overflowed(unsigned k) {
    return (MT_PORT_STATUS(k) & MT_STATUS_RX_OVERFLOW) != 0;
}

/* ------------------------------------------------------------------ external clock (targets)
 * With MT_CFG_EXTCLK the port shifts on edges of its clock pin (the clk pin of MT_CFG_PINS,
 * an input here) instead of its PERIOD timer: the chip is the device (SPI target, I2C target).
 * CPOL/CPHA pick the edges as in SPI: a "sample" edge goes to level !(CPOL ^ CPHA) and reads
 * the in pin, a "drive" edge (away from it) shows the next bit. Bit 0 shows as soon as the
 * word is loaded. A word is clocked only while one is queued: queue one word (0xFF.. if there
 * is nothing to say) for every word to receive.
 * MT_CFG_FRAME: an in-pin change while the clock is high (I2C START / STOP) sets
 * MT_STATUS_START (fall) or MT_STATUS_STOP (rise) and aborts the running word.
 * Selecting another in pin or clock pin with FRAME set can itself set one of them: clear both
 * (write 1) after such a CFG write.
 * Clock stretching: with MT_CFG_CLK_OUT | MT_CFG_OPEN_DRAIN the port holds its clock pin low
 * from a drive edge that leaves it without a word until a word is queued; the clock is let go
 * PERIOD/2 + 1 cycles after the word's first bit shows (data set-up time). PERIOD has no other
 * use in this mode.
 * Timing: from the clock's pad edge to our data pad change is more than 3 and at most 4
 * cycles; each clock level must last >= 2 cycles; a controller reading us half a clock after
 * its drive edge needs a half period >= 6 cycles (SCK <= 5 MHz at 60 MHz). Do not change
 * EXTCLK, FRAME, CPOL, CPHA, LSB first, the clock pin, PERIOD or WIDTH while a word is
 * running (wait for mt_port_idle()). Rules: model/metronome/ports.py. */
enum { MT_CFG_EXTCLK = 1u << 21, MT_CFG_FRAME = 1u << 22 };

/* 1 when no word is running and none is queued (WIDTH may change). */
static inline int mt_port_idle(unsigned k) { return (MT_PORT_STATUS(k) & 0x47u) == 0; }

#endif
