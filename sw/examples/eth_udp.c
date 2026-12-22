/* 10BASE-T: UDP packets from C. TD+ uo_out[0], TD- uo_out[1] (ports 0 and 1), through a line
 * driver and a transformer to an RJ45 socket. A PC on the other end sees them with e.g.
 *     nc -ul 5005        (address 192.168.1.255 = broadcast, no ARP needed)
 *   1. `settle` cycles of link pulses, so that the other end brings the link up;
 *   2. `frames` frames, `interval` cycles apart (link pulses while waiting), each sent
 *      `burst` times with the minimum gap. The four digits at the end of the text count them.
 *   raw_len != 0: send the first raw_len bytes of `frame` as they are (MAC header + payload) instead of UDP.
 *   busy = 1: thread 1 prints on a UART (uo_out[2], port 2) and thread 2 computes meanwhile.
 * The host may change the settings, the addresses and the payload after loading. */
#include "eth10.h"

#define TEXT "Hello from Metronome, packet 0000"

volatile uint32_t frames = 10, burst = 1, interval = 60000000, settle = 120000000;
volatile uint32_t data_len = sizeof TEXT - 1, count_digits = 4, raw_len = 0, busy = 0;
volatile uint32_t period = 3, gap = 594, link_cycles = 960000;
eth10_udp_t addr = {
    .dst_mac = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF},
    .src_mac = {0x02, 'M', 'E', 'T', 'R', 'O'},          /* locally administered address */
    .src_ip = {192, 168, 1, 77}, .dst_ip = {192, 168, 1, 255},
    .src_port = 5005, .dst_port = 5005 };
struct {
    uint8_t head[ETH10_UDP_DATA];
    uint8_t data[ETH10_BUF(ETH10_MAX) - ETH10_UDP_DATA];
} frame ETH10_ALIGN = {.data = TEXT};

volatile uint32_t sent, errors;            /* frames sent / reported damaged */
volatile int32_t result;                   /* last non-zero return value */
volatile uint32_t t_start;                 /* first cycle of the last frame */
volatile uint32_t work;                    /* thread 2's result */
volatile uint32_t done;                    /* 0x600D at the end */

static void uart_thread(void) {
    mt_port_setup(2, MT_CFG_PINS(MT_PIN_UO(2), MT_PIN_NONE, MT_PIN_NONE) | MT_CFG_LSB_FIRST |
                  MT_CFG_IDLE_HIGH, 65, 10);             /* 923 kbaud */
    for (unsigned c = ' '; !done; c = c < '~' ? c + 1 : ' ')
        mt_port_put(2, 0x200u | c << 1);
}

static void compute_thread(void) {
    uint32_t x = 1;
    while (!done) {
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        work = x;
    }
}

int main(void) {
    eth10_t e;
    eth10_init(&e, 0, 1, MT_PIN_UO(0), MT_PIN_UO(1));
    e.period = period;
    e.gap = gap;
    e.link = link_cycles;
    if (busy) {
        mt_thread_start(1, uart_thread);
        mt_thread_start(2, compute_thread);
    }
    /* first pulse right away: the other end counts them to bring the link up */
    e.t_link = mt_now();
    eth10_idle(&e, e.t_link + settle);
    for (unsigned f = 0; f < frames; f++) {
        unsigned n = raw_len ? raw_len : eth10_udp(frame.head, &addr, data_len);
        n = eth10_finish(&e, frame.head, n);
        for (unsigned b = 0; b < burst; b++) {
            int r = eth10_tx(&e, frame.head, n);
            t_start = e.t_start;
            sent++;
            if (r) {
                errors++;
                result = r;
            }
        }
        eth10_idle(&e, e.t_free + interval);
        uint8_t *digit = frame.data + data_len;             /* count up in decimal */
        for (unsigned d = raw_len ? 0 : count_digits; d; d--) {
            if (++*--digit <= '9')
                break;
            *digit = '0';
        }
    }
    done = 0x600D;
    return 0;
}
