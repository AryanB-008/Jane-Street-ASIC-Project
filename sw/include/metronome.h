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

#endif
