/* memset/memcpy/memmove/memcmp (sw/lib/mem.c) under -flto, and host-shared globals that
 * are NOT volatile (the host writes `input` before start and reads `res`/`buf` after):
 * link-time optimization must neither drop the write-only ones nor fold `input` to its
 * initial value (sw/Makefile: -fno-ipa-reference-addressable). */
#include <string.h>
#include "metronome.h"

uint32_t input = 5;          /* the host may overwrite this */
uint32_t res[8];             /* only written here, read by the host */
uint8_t buf[16];             /* only written here, read by the host */

struct big { uint32_t w[12]; };
volatile uint32_t n_fill = 10;   /* runtime sizes keep these real calls */

static __attribute__((noinline)) struct big make(uint32_t v) {
    struct big b = { 0 };        /* GCC clears this with memset */
    b.w[11] = v;
    return b;
}

int main(void) {
    struct big a = make(input), c;
    c = a;                       /* struct copy: memcpy */
    res[0] = c.w[11] + c.w[0];
    res[1] = input * 3u;
    for (unsigned i = 0; i < 16; i++)
        buf[i] = (uint8_t)i;
    memmove(buf + 2, buf, n_fill);         /* overlap, dest above: copies backward */
    memmove(buf, buf + 4, 4);              /* overlap, dest below: copies forward */
    memset(buf + 12, 0xAB, n_fill - 6);    /* 4 bytes */
    uint8_t x[4] = { 1, 2, 3, 4 }, y[4] = { 1, 2, 9, 4 };
    res[2] = (uint32_t)memcmp(x, y, 4);    /* 3 - 9 = -6 */
    res[3] = (uint32_t)memcmp(x, y, 2);    /* 0 */
    res[4] = (uint32_t)memcmp(y, x, n_fill - 6);   /* +6 */
    memcpy(&res[5], x, 4);
    res[7] = 0x600D;
    return 0;
}
