/* Per-thread entry dispatch, called from crt0 with the thread id. */
#include "metronome.h"

int main(void);

/* Entry functions registered by mt_thread_start(); zero (in .bss) means "none". */
void (*volatile __mt_entry[MT_NUM_THREADS])(void);

/* Default: thread 0 runs main(), other threads stop. Override hart_main() to give each
 * thread its own entry without using mt_thread_start(). */
__attribute__((weak)) void hart_main(unsigned hartid) {
    if (hartid == 0)
        main();
}

void __mt_start(unsigned hartid) {
    void (*fn)(void) = __mt_entry[hartid];
    if (fn)
        fn();
    else
        hart_main(hartid);
}
