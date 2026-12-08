/* Multiply / divide on runtime values (no M extension: these call libgcc). */
#include "metronome.h"
volatile int32_t a = -1234567, b = 89;
volatile uint32_t ua = 4000000000u, ub = 7;
volatile int32_t out[6];
int main(void) {
    out[0] = a * b;
    out[1] = a / b;
    out[2] = a % b;
    out[3] = (int32_t)(ua / ub);
    out[4] = (int32_t)(ua % ub);
    out[5] = (int32_t)(ua * ub);
    return 0;
}
