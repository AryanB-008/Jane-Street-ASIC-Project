/* UART echo: every byte received on RX is sent straight back on TX.
 *   TX: uo_out[0] through port 0.   RX: rx_pin (default uio[0]) through port 1.
 *   By default thread 1 receives in the background (uart_rx_thread_start), so bytes sent
 *   back to back are echoed even at high baud rates; rx_thread = 0 receives in main().
 * The host may change the settings below in DMEM after loading and before starting. */
#include "uart.h"

volatile uint32_t period = 32;              /* clock cycles per bit */
volatile uint32_t rx_pin = MT_PIN_UIO(0);
volatile uint32_t data_bits = 8, parity = UART_PARITY_NONE, stop_bits = 1;
volatile uint32_t rx_thread = 1;           /* 1: receive in thread 1 */
volatile uint32_t timeout_bits = 0;         /* 0: uart_getc(); else uart_getc_timeout() */
volatile uint32_t received;                 /* good bytes received (and echoed) */
volatile uint32_t timeouts;
volatile uint32_t errors[5];                /* count per error code: [-UART_ERR_x] */
uint8_t rxbuf[256];                         /* the last 256 good bytes, in order */

static uart_t u;
volatile uint32_t overruns;

int main(void) {
    uart_init(&u, 0, MT_PIN_UO(0), 1, rx_pin, period);
    if (data_bits != 8 || parity != UART_PARITY_NONE || stop_bits != 1)
        uart_set_format(&u, data_bits, parity, stop_bits);
    if (rx_thread)
        uart_rx_thread_start(&u, 1);
    unsigned to = timeout_bits;
    for (;;) {
        int c = to ? uart_getc_timeout(&u, to) : uart_getc(&u);
        if (c == UART_TIMEOUT) {
            timeouts++;
            continue;
        }
        if (c < 0) {
            errors[-c]++;
            continue;
        }
        uart_putc(&u, (unsigned)c);
        overruns = u.rx_overruns;
        rxbuf[received & 255u] = (uint8_t)c;
        received++;
    }
}
