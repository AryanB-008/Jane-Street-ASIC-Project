// rvtest_config.h -- Metronome (RV32E, 4-thread barrel core)
// ACT4 normally generates this file from a UDB configuration with the riscv-udb Python package.
// That package is not installed here, so this is written by hand with the same meaning.
// Implemented: RV32E base ISA only. No M, no C. No standard machine mode (no mtvec/mepc/...,
// no trap handling; a fault stops the thread), so STANDARD_SM_SUPPORTED is NOT defined and
// the privileged tests are not run. Zicsr is partial (csrrs rd, cycle/time/mhartid, x0 only),
// so neither Zicsr nor Zicntr is claimed.
#ifndef RVTEST_CONFIG_H
#define RVTEST_CONFIG_H
#define UDB_MXLEN 32
#define E_SUPPORTED
#endif
