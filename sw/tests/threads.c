/* Thread 0 starts threads 1-3; each records its id + 1. */
#include "metronome.h"
volatile uint32_t results[MT_NUM_THREADS];
static void worker(void) { results[mt_hartid()] = mt_hartid() + 1; }
int main(void) {
    for (unsigned h = 1; h < MT_NUM_THREADS; h++)
        mt_thread_start(h, worker);
    worker();
    return 0;
}
