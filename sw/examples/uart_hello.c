/* Print a string over UART: TX on uo_out[0] through port 0 (8N1 by default).
 * The host may change the settings below in DMEM after loading and before starting. */
#include "uart.h"

volatile uint32_t period = 16;          /* clock cycles per bit (60 MHz / 115200 baud = 521) */
volatile uint32_t data_bits = 8, parity = UART_PARITY_NONE, stop_bits = 1;
char text[96] = "Hello from Metronome!\r\n";
volatile uint32_t sent;                 /* characters queued */
volatile uint32_t done;                 /* 1 when the last stop bit has left the pin */

int main(void) {
    uart_t u;
    uart_init(&u, 0, MT_PIN_UO(0), MT_PIN_NONE, MT_PIN_NONE, period);
    if (data_bits != 8 || parity != UART_PARITY_NONE || stop_bits != 1)
        uart_set_format(&u, data_bits, parity, stop_bits);
    for (const char *p = text; *p; p++) {
        uart_putc(&u, (uint8_t)*p);
        sent++;
    }
    uart_flush(&u);
    done = 1;
    return 0;
}
