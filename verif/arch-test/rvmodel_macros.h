// rvmodel_macros.h -- ACT4 RVMODEL macros for Metronome (RV32E 4-thread barrel core)
// SPDX-License-Identifier: Apache-2.0
//
// Platform used by verif/arch-test (bench tb_arch.v and the Python ISS):
// - Code in IMEM at 0x0000_0000, data in DMEM at 0x1000_0000 (Harvard: the core cannot load
//   from IMEM). The ACT runs use larger memories than the chip (see link.ld and README.md).
// - Thread 0 starts at rvtest_entry_point (= 0, the ELF entry).
// - No CSRs except read-only cycle/time/mhartid and no trap handling (a fault stops the
//   thread), so STANDARD_SM_SUPPORTED is left undefined (see rvtest_config.h), like the
//   suite's PicoRV32 configuration.
// - Console: a store to 0x2000_0F00 (an unused MMIO word; the chip ignores it) emits its low
//   byte. The bench and the ISS runner print it.
// - Halt: the code (1 = pass, 3 = fail) is stored to mt_halt_code in DMEM, then ebreak stops
//   the thread. The runner reads mt_halt_code by its ELF symbol.

#ifndef _RVMODEL_MACROS_H
#define _RVMODEL_MACROS_H

#define RVMODEL_DATA_SECTION \
        .pushsection .data.rvmodel,"aw",@progbits; \
        .balign 4; .global mt_halt_code; mt_halt_code: .word 0; \
        .popsection

##### TERMINATION #####
#define RVMODEL_HALT_PASS   \
  li x1, 1                 ;\
  la t0, mt_halt_code      ;\
  sw x1, 0(t0)             ;\
  self_loop_pass:          ;\
    ebreak                 ;\
    j self_loop_pass       ;

#define RVMODEL_HALT_FAIL   \
  li x1, 3                 ;\
  la t0, mt_halt_code      ;\
  sw x1, 0(t0)             ;\
  self_loop_fail:          ;\
    ebreak                 ;\
    j self_loop_fail       ;

##### IO #####
#define RVMODEL_IO_WRITE_STR(_R1, _R2, _R3, _STR_PTR) \
1:                           ;                        \
  lbu  _R1, 0(_STR_PTR)      ;                        \
  beqz _R1, 3f               ;                        \
  li   _R2, 0x20000F00       ; /* console */          \
  sw   _R1, 0(_R2)           ;                        \
  addi _STR_PTR, _STR_PTR, 1 ;                        \
  j 1b                       ;                        \
3:

##### Interrupt latency (no interrupts; required by check_defines.h) #####
#define RVMODEL_INTERRUPT_LATENCY 10
#define RVMODEL_TIMER_INT_SOON_DELAY 10000

#endif // _RVMODEL_MACROS_H
