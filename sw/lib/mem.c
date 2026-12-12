/* memset, memcpy, memmove, memcmp for the freestanding runtime.
 *
 * GCC may emit calls to these four even with -ffreestanding (C standard: a freestanding
 * compiler may need them), e.g. to clear or copy a struct, or when it spots a loop that
 * copies or fills memory. Byte loops: the smallest code (IMEM is 4 KB), and none of the
 * programs copy much.
 *
 * The Makefile builds this file on its own:
 *   -fno-lto                           a plain object, not LTO bytecode: the calls GCC makes
 *                                      appear only after LTO has run, too late for LTO to
 *                                      know it must keep these definitions;
 *   -fno-tree-loop-distribute-patterns otherwise GCC would turn the loops below back into
 *                                      calls to memset/memcpy (endless recursion).
 * --gc-sections drops the ones a program does not use. */
#include <stddef.h>

void *memset(void *d, int c, size_t n) {
    unsigned char *p = d;
    while (n--)
        *p++ = (unsigned char)c;
    return d;
}

void *memcpy(void *restrict d, const void *restrict s, size_t n) {
    unsigned char *p = d;
    const unsigned char *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

void *memmove(void *d, const void *s, size_t n) {
    unsigned char *p = d;
    const unsigned char *q = s;
    if (p <= q || p >= q + n) {           /* no overlap, or dest below src: copy forward */
        while (n--)
            *p++ = *q++;
    } else {                              /* dest overlaps the end of src: copy backward */
        while (n--)
            p[n] = q[n];
    }
    return d;
}

int memcmp(const void *a, const void *b, size_t n) {
    const unsigned char *p = a, *q = b;
    for (; n; n--, p++, q++)
        if (*p != *q)
            return *p - *q;
    return 0;
}
