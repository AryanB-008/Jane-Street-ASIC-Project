/* Metronome C runtime start-up. The only assembly file in the project.
 * Every hardware thread enters here: it gets its own stack (MT_STACK_SIZE bytes per thread,
 * carved downward from the top of DMEM by thread id) and then calls __mt_start(hartid),
 * which runs the thread's entry function. When that returns, the thread stops (ebreak).
 * The host loader writes the whole DMEM image (.data, and .bss already zeroed), so nothing
 * is copied or cleared here. */
    .section .text.start, "ax"
    .globl _start
_start:
    csrr    a0, mhartid          /* a0 = thread id (first C argument) */
    la      sp, __stack_top
    slli    t0, a0, 9            /* t0 = id * 512 (MT_STACK_SIZE, checked in link.ld) */
    sub     sp, sp, t0
    call    __mt_start
1:  ebreak
    j       1b
