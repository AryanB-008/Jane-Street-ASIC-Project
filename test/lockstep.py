"""Lockstep comparison of the RTL core (tb_core) against the Python ISS.

Every retired instruction (trace port) is compared field by field with the ISS Retire record
of the same cycle; final registers, PCs, statuses and DMEM are compared at the end.

Cycle alignment: reset is released at a falling edge; that cycle is cycle 0 (slot 0). The bench
pulses tb_start during cycle 3, so threads are RUNNING from cycle 4 and fetch in cycles 4..7.
The ISS starts at cycle 4 with now = 4 and the threads already enabled, which is the same state.
"""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from cocotb.triggers import Timer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "model"))
from metronome.iss import Machine, RUNNING, Retire  # noqa: E402
from metronome.ports import cfg_enable  # noqa: E402

FIELDS = ("hart", "pc", "insn", "rd", "rd_wdata", "mem_addr", "mem_wmask", "mem_wdata", "trap")
START_CYCLE = 4


def regfile_arrays(rf):
    """Register-file storage arrays (SRAM macro models when USE_SRAM=1, else flops)."""
    if hasattr(rf, "g_sram"):
        return [rf.g_sram.u_rf1.i_SRAM_2P_behavioral.mem_arr,
                rf.g_sram.u_rf2.i_SRAM_2P_behavioral.mem_arr]
    return [rf.g_flops.rf]


class LockstepError(AssertionError):
    pass


def u(handle):
    """Unsigned integer value of a signal (works for 1-bit Logic and LogicArray)."""
    v = handle.value
    return v.to_unsigned() if hasattr(v, "to_unsigned") else int(v)


def _mem(dut, which):
    inst = getattr(dut, which)
    return inst.g_1k.u_mem.i_SRAM_1P_behavioral_bm_bist.memory


def load_memories(dut, imem, dmem):
    im, dm = _mem(dut, "u_imem"), _mem(dut, "u_dmem")
    for i, w in enumerate(imem):
        im[i].value = w
    for i, w in enumerate(dmem):
        dm[i].value = w
    for arr in regfile_arrays(dut.u_core.u_rf):
        for i in range(64):
            arr[i].value = 0


def rtl_record(dut, cycle):
    v = lambda s: u(getattr(dut, "tr_" + s))  # noqa: E731
    return Retire(cycle=cycle, hart=v("hart"), pc=v("pc"), insn=v("insn"), rd=v("rd"),
                  rd_wdata=v("rd_wdata"), mem_addr=v("mem_addr"), mem_wmask=v("mem_wmask"),
                  mem_wdata=v("mem_wdata"), trap=v("trap"))


def _fmt(r):
    return (f"cycle={r.cycle} hart={r.hart} pc={r.pc:#x} insn={r.insn:#010x} rd=x{r.rd}"
            f"={r.rd_wdata:#x} mem={r.mem_addr:#x}/{r.mem_wmask:04b}/{r.mem_wdata:#x}"
            f" trap={r.trap}")


async def run_lockstep(dut, imem, dmem=(), start_mask=1, start_pc=(0, 0, 0, 0), now0=None,
                       max_cycles=200_000, extra_cycles=8, gpio_in=0, expect_halt=True,
                       inputs=None):
    """Run until every thread has stopped, or for max_cycles. Returns (RTL trace, ISS).
    With expect_halt=True, still running after max_cycles is an error.
    inputs: {cycle: gpio_in value} applied to both RTL pins and ISS from that cycle on."""
    imem = list(imem) + [0] * (1024 - len(imem))
    dmem = list(dmem) + [0] * (1024 - len(dmem))
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.tb_start.value = 0
    dut.gpio_in.value = gpio_in
    # one clock in reset first: a write the previous run left in the register write stage lands on
    # that edge, and must not overwrite the preloaded registers
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    load_memories(dut, imem, dmem)
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1                       # cycle 0 starts

    m = Machine()
    m.load_imem(imem)
    m.load_dmem(dmem)
    m.gpio_in = gpio_in
    m.cycle = START_CYCLE
    m.now = START_CYCLE if now0 is None else now0
    m.start_pc = list(start_pc)
    m.enable(start_mask)

    trace = []
    cycle = 0
    done_at = None
    hist = []          # last cycles of (cycle, RTL pads, ISS pads) for error reports
    while cycle < max_cycles:
        if inputs and cycle in inputs:
            dut.gpio_in.value = inputs[cycle]
            m.gpio_in = inputs[cycle]
            # cocotb applies the write after this callback: let it (and the combinational
            # GPIO_IN read path into the trace port) settle before sampling this cycle
            await Timer(1, unit="ns")
        if cycle == 3:
            for h in range(4):
                dut.u_periph.u_mmio.spc[h].value = (start_pc[h] & 0xFFC) >> 2
            if now0 is not None:
                dut.u_periph.u_mmio.now.value = (now0 - 1) & 0xFFFF_FFFF
            dut.tb_start.value = start_mask
        elif cycle == 4:
            dut.tb_start.value = 0
        got = rtl_record(dut, cycle) if dut.tr_valid.value == 1 else None
        exp = m.step() if cycle >= START_CYCLE else []
        if cycle >= START_CYCLE:
            # every pad, every cycle: value and uio output enables (timed ports + pin mux)
            pv, po = u(dut.pad_val), u(dut.pad_oe)
            hist = (hist + [(cycle, pv, po, m.pad_out_val, m.pad_out_oe)])[-12:]
            if (pv, po) != (m.pad_out_val, m.pad_out_oe):
                raise LockstepError(f"pads differ at cycle {cycle}\n" + _pad_report(dut, m, hist))
        if len(exp) > 1:
            raise LockstepError("ISS retired two instructions in one cycle")
        e = exp[0] if exp else None
        if got is not None:
            trace.append(got)
        if (got is None) != (e is None) or (got and any(getattr(got, f) != getattr(e, f)
                                                         for f in FIELDS)):
            raise LockstepError(f"mismatch at cycle {cycle}\n  RTL: {_fmt(got) if got else None}"
                                f"\n  ISS: {_fmt(e) if e else None}")
        if done_at is None and cycle >= START_CYCLE and all(s != RUNNING for s in m.status) \
                and all(f is None for f in m._inflight) and ports_idle(m):
            done_at = cycle
        if done_at is not None and cycle >= done_at + extra_cycles:
            break
        await RisingEdge(dut.clk)
        cycle += 1
        await FallingEdge(dut.clk)
    if done_at is None and expect_halt:
        raise LockstepError(f"threads still running after {max_cycles} cycles: {m.status}")

    compare_state(dut, m)
    return trace, m


def ports_idle(m):
    """No port will change a pad any more: nothing shifting, no word queued on an enabled port
    (it would still go out, e.g. at a late START_AT), no OUT_AT pending. Keeps the pad compare
    running after the threads stop until every waveform has been compared."""
    return all(not p.busy and not (p.txq and cfg_enable(p.cfg)) and not p.oat_pending
               for p in m.ports.ports)


def _pad_report(dut, m, hist):
    lines = ["  cycle   RTL val/oe     ISS val/oe"]
    lines += [f"  {c:6d}  {rv:#07x}/{ro:#04x}  {iv:#07x}/{io:#04x}" for c, rv, ro, iv, io in hist]
    for k in range(4):
        try:
            p = dut.u_periph.u_ports.g_port[k].u_port
            ip = m.ports.ports[k]
            lines.append(f"  port{k} RTL busy={u(p.busy)} phase={u(p.phase)} bit={u(p.bitcnt)} "
                         f"tx={u(p.tx_cnt)} rx={u(p.rx_cnt)} lvl={u(p.out_level)} cfg={u(p.cfg):#x}"
                         f" | ISS busy={int(ip.busy)} tx={len(ip.txq)} rx={len(ip.rxq)} "
                         f"lvl={ip.out_level} cfg={ip.cfg:#x}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"  port{k}: {e}")
    return "\n".join(lines)


def compare_state(dut, m):
    errors = []
    status = u(dut.u_core.status)
    pend = (u(dut.u_core.wb_hart), u(dut.u_core.wb_idx)) if u(dut.u_core.wb_en) else None
    for h in range(4):
        if (status >> (3 * h)) & 7 != m.status[h]:
            errors.append(f"status[{h}] RTL={(status >> (3 * h)) & 7} ISS={m.status[h]}")
        pc = u(dut.u_core.pc[h]) * 4
        if pc != m.pc[h]:
            errors.append(f"pc[{h}] RTL={pc:#x} ISS={m.pc[h]:#x}")
        for r in range(1, 16):
            v = u(regfile_arrays(dut.u_core.u_rf)[0][16 * h + r])
            # the write port is registered: the last retirement's write may still be in the
            # write stage, and lands at the next clock edge
            if pend == (h, r):
                v = u(dut.u_core.wb_data)
            if v != m.regs[h][r]:
                errors.append(f"x{r}[{h}] RTL={v:#x} ISS={m.regs[h][r]:#x}")
    dm = _mem(dut, "u_dmem")
    for i in range(1024):
        v = u(dm[i])
        if v != m.dmem[i]:
            errors.append(f"dmem[{i:#x}] RTL={v:#x} ISS={m.dmem[i]:#x}")
            break
    if u(dut.u_periph.u_mmio.gpio_out) != m.gpio_out:
        errors.append("gpio_out differs")
    if u(dut.u_periph.u_mmio.gpio_oe) != m.gpio_oe:
        errors.append("gpio_oe differs")
    if errors:
        raise LockstepError("final state differs:\n  " + "\n  ".join(errors[:20]))
