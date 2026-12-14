"""THREAD_ENABLE restarts of threads that stopped, RTL in lockstep with the ISS. Mutation
testing (Plan 2 Task 10) found that restarting a thread that had stopped on EBREAK or on a
fault was never exercised for every thread.

Thread 0 is the controller: it points START_PC of threads 1..3 at their code, starts them,
polls THREAD_ENABLE (the running mask) until all three have stopped, and does it again,
ROUNDS times. Thread 1 counts and stops on EBREAK, thread 2 stops on an illegal instruction,
thread 3 on a misaligned load. Every round, each worker must have run again (lockstep checks
every retired instruction; the final counter and statuses are checked too).
"""
import os
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.enc import *  # noqa: E402,F403
from metronome.iss import HALT_EBREAK, ERR_ILLEGAL, ERR_MISALIGNED  # noqa: E402

ROUNDS = 3


def prog(*items):
    out = []
    for it in items:
        out.extend(it if isinstance(it, list) else [it])
    return out


def program():
    # workers first (fixed addresses), controller after them
    w1 = [addi(5, 5, 1), EBREAK]                          # byte 0
    w2 = [addi(6, 6, 1), 0x0000_0000]                     # byte 8: illegal
    w3 = [addi(7, 7, 1), lui(8, 0x10000), lw(9, 8, 2)]    # byte 16: misaligned load
    ctrl_at = 4 * (len(w1) + len(w2) + len(w3))
    ctrl = prog(
        lui(1, 0x20000),
        addi(2, 0, 0), sw(2, 1, 0x14), addi(2, 0, 8), sw(2, 1, 0x18),
        addi(2, 0, 16), sw(2, 1, 0x1C),
        addi(10, 0, ROUNDS),
        # round: start 1..3, wait until none of them runs
        addi(2, 0, 0xE), sw(2, 1, 0),
        lw(3, 1, 0), andi(3, 3, 0xE), bne(3, 0, -8),
        addi(10, 10, -1), bne(10, 0, -24),
        EBREAK)
    return w1 + w2 + w3 + ctrl, ctrl_at


@cocotb.test()
async def test_restart_after_ebreak_and_faults(dut):
    words, ctrl_at = program()
    trace, m = await run_lockstep(dut, words, start_mask=1, start_pc=(ctrl_at, 0, 0, 0),
                                  max_cycles=20_000)
    assert m.status == [HALT_EBREAK, HALT_EBREAK, ERR_ILLEGAL, ERR_MISALIGNED], m.status
    assert [m.regs[h][r] for h, r in ((1, 5), (2, 6), (3, 7))] == [ROUNDS] * 3
    assert sum(t.trap for t in trace) == 2 * ROUNDS
