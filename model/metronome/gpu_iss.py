"""Batched Metronome ISS on the GPU (PyTorch), plus coverage measurement.

A second, independently written implementation of the rules in Plan 1 ("Core rules" and the
refinements pinned in Task 2). It runs tens of thousands of programs at once, one program
per lane, all lanes in the same clock cycle. Two uses:

1. Cross-check: on the same programs it must reach exactly the same final state as the
   Python ISS (iss.py), which is the oracle for the RTL. Two independent models agreeing is
   much stronger evidence than one model agreeing with itself.
2. Coverage-directed test selection: for every program it records which behaviours it
   exercised (each instruction, branch taken/not taken, each fault kind, WAIT_UNTIL replays,
   loads of data another thread stored, per-thread instruction-class pairs, ...). A greedy
   set cover then picks the few seeds that together cover the most, for the slow RTL lockstep.

Scope: the MMIO the random generator uses (THREAD_ENABLE/START_PC reads and writes, GPIO,
NOW, WAIT_UNTIL). Programs start with every thread in the mask enabled at cycle 0, now = 0.
"""
import torch

M = 0xFFFF_FFFF
NT = 4
DMEM_BASE, MMIO_BASE = 0x1000_0000, 0x2000_0000
RUNNING, HALTED, EBREAK, ILLEGAL, MISALIGNED, ACCESS = range(6)

# Instruction kinds (feature ids). Order matters only for reporting.
OPS = ["lui", "auipc", "jal", "jalr", "beq", "bne", "blt", "bge", "bltu", "bgeu",
       "lb", "lh", "lw", "lbu", "lhu", "sb", "sh", "sw",
       "addi", "slti", "sltiu", "xori", "ori", "andi", "slli", "srli", "srai",
       "add", "sub", "sll", "slt", "sltu", "xor", "srl", "sra", "or", "and",
       "fence", "ebreak", "csrrs", "illegal"]
OPI = {n: i for i, n in enumerate(OPS)}
CLASSES = ["alu", "load", "store", "branch", "jump", "upper", "csr", "mmio", "fence", "end"]
# feature layout
F_OP = 0                                   # executed op
F_BR = F_OP + len(OPS)                     # branch taken (6) then not taken (6)
F_FAULT = F_BR + 12                        # fault kinds 3,4,5 (data mis, data acc, tgt mis, tgt acc split)
F_MISC = F_FAULT + 5
MISC = ["wait_replay", "wait_immediate", "load_other_thread_store", "x0_write",
        "mmio_load", "mmio_store", "subword_mmio_store", "gpio_oe_write", "all_threads_ended",
        "store_load_same_thread"]
F_PAIR = F_MISC + len(MISC)
NCLS_FROM = len(CLASSES) - 1               # nothing follows "end" (the thread has stopped)
F_LSOFF = F_PAIR + NCLS_FROM * len(CLASSES)  # load/store op x byte offset (8 ops x 4)
LSOPS = ["lb", "lh", "lw", "lbu", "lhu", "sb", "sh", "sw"]
F_ZERO = F_LSOFF + len(LSOPS) * 4          # op produced a zero result (per op)
F_DEP = F_ZERO + len(OPS)                  # reads the register the thread's previous insn wrote
F_SAME = F_DEP + 1                         # rs1 == rs2 (non-zero) on a two-register op
F_SH = F_SAME + 1                          # shift by 0 / by 31
F_PORT = F_SH + 2                          # timed-port features (PORT_FEATS below)
PREG = ["CFG", "PERIOD", "WIDTH", "TX", "RX", "STATUS", "START_AT", "OUT_VAL", "OUT_AT", "WAIT",
        "EVENT_TIME", "CRC_POLY", "CRC_VALUE", "CRC_CFG", "unmapped"]
PREG_OFF = [0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28, 0x40, 0x44, 0x48]
PORT_FEATS = ([f"port_read:{r}" for r in PREG] + [f"port_write:{r}" for r in PREG] +
              ["replay:tx_full", "replay:rx_empty", "replay:out_at_pending",
               "replay:event_pending", "port:subword_store", "port:other_port_access",
               "gpio_in:read_nonzero", "gpio_in:read_on_change_cycle"] +
              [f"start:port{k}" for k in range(4)] +
              [f"start:spi_mode{m}" for m in range(4)] +
              ["start:no_clock", "start:lsb_first", "start:msb_first", "start:idle_high",
               "start:od_uio", "start:od_uo", "start:width_1", "start:width_32",
               "start:period_2", "start:period_odd", "start:start_at_on_time",
               "start:start_at_late", "start:back_to_back", "start:after_idle_gap"] +
              ["out_at:late", "out_at:on_time", "out_at:level_change",
               "wait:fired_low", "wait:fired_high", "wait:fired_rise", "wait:fired_fall",
               "wait:timeout", "wait:fired_at_arm_cycle", "wait:rearm_while_armed",
               "rx:push", "rx:overflow", "rx:in_pin_uo_loopback", "rx:in_pin_uio",
               "rx:in_pin_input_only", "rx:in_pin_unbonded",
               "w1c:clear_late", "w1c:clear_timeout", "w1c:clear_overflow",
               "crc:feed_tx", "crc:feed_rx", "crc:step_reflected", "crc:step_normal",
               "crc:value_write_beats_bit", "crc:step_w32", "crc:step_w_lt8",
               "crc:cfg_write_same_cycle_as_bit",
               "pin:conflict_lower_port_wins", "pin:clk_on_own_out_pin", "pin:claim_ge15_ignored",
               "pin:od_release", "pin:od_drive0", "pin:port_drives_uo", "pin:port_drives_uio",
               "busy:2_ports", "busy:3_ports", "busy:4_ports", "rx:pop_subword"] +
              [f"write_while_busy:{r}" for r in ("TX", "START_AT", "OUT_VAL", "OUT_AT", "WAIT",
                                                 "STATUS", "CRC_POLY", "CRC_VALUE", "CRC_CFG")] +
              [f"port{k}:{e}" for k in range(4) for e in ("start", "rx_push", "wait_fired",
                                                          "wait_timeout", "out_at_fired",
                                                          "crc_step", "late")] +
              # Plan 3 Task 1: start on event, STATUS[10], OUT_AT at the wrap edge, GPIO aliases
              ["soe:armed", "soe:event_arms_start", "soe:start_on_time", "soe:start_late",
               "soe:timeout_keeps_hold", "soe:hold_ended_by_start_at",
               "soe:hold_ended_by_wait", "soe:word_held", "soe:event_at_arm_cycle",
               "status:wait_armed_read", "out_at:wrap_edge",
               "gpio:out_set", "gpio:out_clr", "gpio:oe_set", "gpio:oe_clr",
               "gpio:alias_subword"] +
              # edge capture (Plan 3 Task 2)
              ["sniff:push_rise", "sniff:push_fall", "sniff:overflow", "sniff:while_busy",
               "sniff:uo_loopback_pin", "sniff:input_pin", "sniff:enabled_off",
               "sniff:push_and_pop_same_cycle"] +
              # external clock (Plan 3 Task 3)
              ["ext:sample", "ext:advance", "ext:drive_before_sample", "ext:word_end",
               "ext:back_to_back", "ext:rx_push", "ext:rx_overflow", "ext:stretch_set",
               "ext:stretch_release", "ext:stretch_holds_pin", "ext:frame_start",
               "ext:frame_stop", "ext:abort", "ext:w1c_start", "ext:w1c_stop",
               "ext:mode0", "ext:mode1", "ext:mode2", "ext:mode3", "ext:lsb_first",
               "ext:crc_feed", "ext:clk_uo_loopback", "ext:clk_input_pin",
               "ext:edge_at_load_cycle"])
PF = {nm: F_PORT + i for i, nm in enumerate(PORT_FEATS)}
NFEAT = F_PORT + len(PORT_FEATS)


def feature_names():
    names = [f"op:{o}" for o in OPS]
    names += [f"taken:{b}" for b in OPS[4:10]] + [f"not_taken:{b}" for b in OPS[4:10]]
    names += ["fault:illegal", "fault:data_misaligned", "fault:data_access",
              "fault:target_misaligned", "fault:target_access"]
    names += [f"misc:{m}" for m in MISC]
    names += [f"pair:{a}->{b}" for a in CLASSES[:-1] for b in CLASSES]
    names += [f"offset:{o}+{k}" for o in LSOPS for k in range(4)]
    names += [f"zero_result:{o}" for o in OPS]
    names += ["dep:reads_previous_rd", "operands:rs1_eq_rs2", "shift:by_0", "shift:by_31"]
    names += PORT_FEATS
    return names


def _s32(x):
    return torch.where(x >= 0x8000_0000, x - 0x1_0000_0000, x)


class BatchISS:
    def __init__(self, imem, dmem=None, start_pc=None, mask=0xF, device=None,
                 imem_words=1024, dmem_words=1024, ports=False, inputs=None):
        """ports=True adds the timed ports, the pin mux and a per-lane hash of the pads in
        every cycle (trace_hash). inputs: per lane a {cycle: gpio_in} dict (or None), applied
        from that cycle on, like test_ports.run / lockstep.run_lockstep."""
        dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.dev = dev
        imem = torch.as_tensor(imem, dtype=torch.int64, device=dev)
        n = imem.shape[0]
        self.n = n
        self.imem = torch.zeros(n, imem_words, dtype=torch.int64, device=dev)
        self.imem[:, :imem.shape[1]] = imem
        self.dmem = torch.zeros(n, dmem_words, dtype=torch.int64, device=dev)
        if dmem is not None:
            d = torch.as_tensor(dmem, dtype=torch.int64, device=dev)
            self.dmem[:, :d.shape[1]] = d
        self.imem_bytes, self.dmem_bytes = imem_words * 4, dmem_words * 4
        self.pc_mask = (self.imem_bytes - 1) & ~3
        self.regs = torch.zeros(n, NT, 16, dtype=torch.int64, device=dev)
        sp = torch.zeros(n, NT, dtype=torch.int64, device=dev)
        if start_pc is not None:
            sp[:] = torch.as_tensor(start_pc, dtype=torch.int64, device=dev)
        self.start_pc = sp & self.pc_mask
        self.pc = self.start_pc.clone()
        m = torch.as_tensor(mask, dtype=torch.int64, device=dev).expand(n)
        bits = torch.stack([(m >> h) & 1 for h in range(NT)], 1)
        self.status = torch.where(bits == 1, RUNNING, HALTED).to(torch.int64)
        self.gpio_out = torch.zeros(n, dtype=torch.int64, device=dev)
        self.gpio_oe = torch.zeros(n, dtype=torch.int64, device=dev)
        self.cycle = 0
        self.now = 0
        self.feat = torch.zeros(n, NFEAT, dtype=torch.bool, device=dev)
        self.last_class = torch.full((n, NT), -1, dtype=torch.int64, device=dev)
        self.last_rd = torch.zeros((n, NT), dtype=torch.int64, device=dev)
        self.last_writer = torch.full((n, dmem_words), -1, dtype=torch.int64, device=dev)
        self.retired = torch.zeros(n, dtype=torch.int64, device=dev)
        self.ar = torch.arange(n, device=dev)
        self.gpio_in = torch.zeros(n, dtype=torch.int64, device=dev)
        self.in_cyc = None
        if inputs is not None:
            k = max([1] + [len(d) for d in inputs if d])
            cy = torch.full((n, k), -1, dtype=torch.int64)
            va = torch.zeros((n, k), dtype=torch.int64)
            for i, d in enumerate(inputs):
                for j, (cc, vv) in enumerate(sorted((d or {}).items())):
                    cy[i, j], va[i, j] = cc, vv
            self.in_cyc, self.in_val = cy.to(dev), va.to(dev)
            self.in_last = int(cy.max())
        self.ports = ports
        if ports:
            self._port_init()

    # ------------------------------------------------------------------ helpers
    def _hit(self, mask, fid):
        if isinstance(fid, int):
            self.feat[:, fid] |= mask
        else:   # per-lane feature index
            self.feat[self.ar[mask], fid[mask]] = True

    def running_any(self):
        return bool((self.status == RUNNING).any())

    # ------------------------------------------------------------------ one clock
    def step(self):
        c = self.cycle
        if self.in_cyc is not None and c <= self.in_last:
            hit = self.in_cyc == c
            self.gpio_in = torch.where(hit.any(1), (self.in_val * hit).sum(1), self.gpio_in)
        if self.ports:
            # registered pads: the pins show the mux output of the previous cycle
            self.pad_out_val, self.pad_out_oe = self.pad_val, self.pad_oe
            self.pad_val, self.pad_oe = self._pads()
            self.trace_hash = (self.trace_hash * HASH_MUL +
                               (self.pad_out_val | (self.pad_out_oe << 15)) + 1)
        if c >= 3:
            self._execute((c - 3) % NT)
        if self.ports:
            self._port_tick()
        self.cycle += 1
        self.now = (self.now + 1) & M

    def run(self, max_cycles=20000):
        while self.cycle < max_cycles and self.running_any():
            self.step()
        # every thread stopped: flag lanes where all threads ended normally
        self._hit((self.status == EBREAK).all(1), F_MISC + MISC.index("all_threads_ended"))
        return self

    def run_cycles(self, cycles):
        """Exactly `cycles` clocks (port programs are compared at a fixed cycle count)."""
        while self.cycle < cycles:
            self.step()
        self._hit((self.status == EBREAK).all(1), F_MISC + MISC.index("all_threads_ended"))
        return self

    def _execute(self, h):
        st = self.status[:, h]
        act = st == RUNNING
        if not bool(act.any()):
            return
        pc = self.pc[:, h]
        w = self.imem[self.ar, (pc >> 2).clamp(0, self.imem.shape[1] - 1)]
        regs = self.regs[:, h, :]
        opc = w & 0x7F
        rd = (w >> 7) & 0x1F
        f3 = (w >> 12) & 7
        rs1 = (w >> 15) & 0x1F
        rs2 = (w >> 20) & 0x1F
        f7 = w >> 25
        sx = lambda v, b: torch.where((v >> (b - 1)) & 1 == 1, v - (1 << b), v)  # noqa: E731
        imm_i = sx(w >> 20, 12)
        imm_s = sx((f7 << 5) | rd, 12)
        imm_b = sx((((w >> 31) & 1) << 12) | (((w >> 7) & 1) << 11) | (((w >> 25) & 0x3F) << 5)
                   | (((w >> 8) & 0xF) << 1), 13)
        imm_u = sx(w & 0xFFFF_F000, 32)
        imm_j = sx((((w >> 31) & 1) << 20) | (((w >> 12) & 0xFF) << 12) | (((w >> 20) & 1) << 11)
                   | (((w >> 21) & 0x3FF) << 1), 21)
        rdok, r1ok, r2ok = rd < 16, rs1 < 16, rs2 < 16

        is_lui, is_auipc, is_jal = opc == 0x37, opc == 0x17, opc == 0x6F
        is_jalr, is_br, is_ld = opc == 0x67, opc == 0x63, opc == 0x03
        is_st, is_oi, is_op = opc == 0x23, opc == 0x13, opc == 0x33
        is_fence, is_sys = opc == 0x0F, opc == 0x73
        is_ebreak = w == 0x0010_0073
        csr = w >> 20
        csr_ok = (csr == 0xC00) | (csr == 0xC01) | (csr == 0xF14)

        # op id per lane (illegal by default)
        op = torch.full_like(w, OPI["illegal"])

        def setop(cond, name):
            op.masked_fill_(cond, OPI[name])
        setop(is_lui & rdok, "lui")
        setop(is_auipc & rdok, "auipc")
        setop(is_jal & rdok, "jal")
        setop(is_jalr & (f3 == 0) & rdok & r1ok, "jalr")
        for k, nm in {0: "beq", 1: "bne", 4: "blt", 5: "bge", 6: "bltu", 7: "bgeu"}.items():
            setop(is_br & (f3 == k) & r1ok & r2ok, nm)
        for k, nm in {0: "lb", 1: "lh", 2: "lw", 4: "lbu", 5: "lhu"}.items():
            setop(is_ld & (f3 == k) & rdok & r1ok, nm)
        for k, nm in {0: "sb", 1: "sh", 2: "sw"}.items():
            setop(is_st & (f3 == k) & r1ok & r2ok, nm)
        oi = is_oi & rdok & r1ok
        for k, nm in {0: "addi", 2: "slti", 3: "sltiu", 4: "xori", 6: "ori", 7: "andi"}.items():
            setop(oi & (f3 == k), nm)
        setop(oi & (f3 == 1) & (f7 == 0), "slli")
        setop(oi & (f3 == 5) & (f7 == 0), "srli")
        setop(oi & (f3 == 5) & (f7 == 0x20), "srai")
        oo = is_op & rdok & r1ok & r2ok
        for (k7, k3), nm in {(0, 0): "add", (0x20, 0): "sub", (0, 1): "sll", (0, 2): "slt",
                             (0, 3): "sltu", (0, 4): "xor", (0, 5): "srl", (0x20, 5): "sra",
                             (0, 6): "or", (0, 7): "and"}.items():
            setop(oo & (f7 == k7) & (f3 == k3), nm)
        setop(is_fence & (f3 == 0), "fence")
        setop(is_sys & is_ebreak, "ebreak")
        setop(is_sys & (f3 == 2) & (rs1 == 0) & csr_ok & rdok, "csrrs")
        O = lambda nm: op == OPI[nm]  # noqa: E731

        r1 = regs.gather(1, (rs1 & 15).unsqueeze(1)).squeeze(1)
        r2 = regs.gather(1, (rs2 & 15).unsqueeze(1)).squeeze(1)

        # ---- ALU (register or immediate second operand)
        alu_imm = is_oi
        b = torch.where(alu_imm, imm_i & M, r2)
        sh = torch.where(alu_imm, rs2, r2 & 31)
        res = torch.zeros_like(w)
        add_ = (r1 + b) & M
        res = torch.where(O("add") | O("addi"), add_, res)
        res = torch.where(O("sub"), (r1 - r2) & M, res)
        res = torch.where(O("sll") | O("slli"), (r1 << sh) & M, res)
        res = torch.where(O("slt") | O("slti"), (_s32(r1) < _s32(b)).long(), res)
        res = torch.where(O("sltu") | O("sltiu"), (r1 < b).long(), res)
        res = torch.where(O("xor") | O("xori"), r1 ^ b, res)
        res = torch.where(O("or") | O("ori"), r1 | b, res)
        res = torch.where(O("and") | O("andi"), r1 & b, res)
        res = torch.where(O("srl") | O("srli"), r1 >> sh, res)
        res = torch.where(O("sra") | O("srai"), (_s32(r1) >> sh) & M, res)
        res = torch.where(O("lui"), imm_u & M, res)
        res = torch.where(O("auipc"), (pc + imm_u) & M, res)
        res = torch.where(O("jal") | O("jalr"), (pc + 4) & M, res)
        res = torch.where(O("csrrs"), torch.where(csr == 0xF14, torch.full_like(w, h),
                                                  torch.full_like(w, self.now)), res)

        # ---- branches and next PC
        eq = r1 == r2
        lt = _s32(r1) < _s32(r2)
        ltu = r1 < r2
        taken = (O("beq") & eq) | (O("bne") & ~eq) | (O("blt") & lt) | (O("bge") & ~lt) | \
                (O("bltu") & ltu) | (O("bgeu") & ~ltu)
        is_branch = O("beq") | O("bne") | O("blt") | O("bge") | O("bltu") | O("bgeu")
        nxt = (pc + 4) & M
        nxt = torch.where(O("jal") | taken, (pc + torch.where(O("jal"), imm_j, imm_b)) & M, nxt)
        nxt = torch.where(O("jalr"), ((r1 + imm_i) & M) & ~1, nxt)
        nxt = torch.where(O("ebreak"), pc, nxt)

        # ---- memory
        is_load = O("lb") | O("lh") | O("lw") | O("lbu") | O("lhu")
        is_store = O("sb") | O("sh") | O("sw")
        size = torch.where(O("lb") | O("lbu") | O("sb"), 1,
                           torch.where(O("lh") | O("lhu") | O("sh"), 2, 4))
        addr = (r1 + torch.where(is_store, imm_s, imm_i)) & M
        mem = is_load | is_store
        mis_d = mem & ((addr % size) != 0)
        in_dmem = (addr >= DMEM_BASE) & (addr < DMEM_BASE + self.dmem_bytes)
        in_mmio = (addr >= MMIO_BASE) & (addr < MMIO_BASE + 0x1_0000)
        acc_d = mem & ~(in_dmem | in_mmio)
        mis_t = (nxt & 3) != 0
        acc_t = nxt >= self.imem_bytes

        fault = torch.zeros_like(w)
        fault = torch.where(acc_t, ACCESS, fault)
        fault = torch.where(mis_t, MISALIGNED, fault)
        fault = torch.where(acc_d, ACCESS, fault)
        fault = torch.where(mis_d, MISALIGNED, fault)
        fault = torch.where(O("illegal"), ILLEGAL, fault)
        ok = fault == 0

        widx = ((addr - DMEM_BASE) >> 2).clamp(0, self.dmem.shape[1] - 1)
        mwa = (addr & 0xFFFF) >> 2                       # MMIO word offset
        running_mask = sum((self.status[:, t] == RUNNING).long() << t for t in range(NT))
        spc_sel = (mwa >= 4) & (mwa < 8)
        spc_val = self.start_pc.gather(1, (mwa - 4).clamp(0, 3).unsqueeze(1)).squeeze(1)
        mmio_r = torch.zeros_like(w)
        mmio_r = torch.where(mwa == 0, running_mask, mmio_r)
        mmio_r = torch.where(spc_sel, spc_val, mmio_r)
        mmio_r = torch.where(mwa == 0x40, self.gpio_out, mmio_r)
        mmio_r = torch.where(mwa == 0x41, self.gpio_oe, mmio_r)
        # GPIO_IN: pins 7..19 are the (synchronized) inputs; uo_out bits 0..6 read back GPIO_OUT
        mmio_r = torch.where(mwa == 0x42, (self.gpio_in & 0xF_FF80) | (self.gpio_out & 0x7F),
                             mmio_r)
        # timed ports: 0x2000_1000 + 0x100*k
        lo16 = addr & 0xFFFF
        is_port = in_mmio & (lo16 >= 0x1000) & (lo16 < 0x1400)
        pk = ((lo16 >> 8) - 0x10).clamp(0, 3)
        poff = addr & 0xFC
        port_ld = is_load & is_port & ~mis_d     # the access happens (alignment checked first)
        port_st = is_store & is_port & ~mis_d
        port_nr = torch.zeros_like(is_port)
        if self.ports:
            pr, port_nr, nr_kinds = self._port_read(pk, poff, port_ld, port_st)
            mmio_r = torch.where(is_port, pr, mmio_r)
        mmio_r = torch.where(mwa == 0x80, torch.full_like(w, self.now), mmio_r)
        dword = self.dmem[self.ar, widx]
        raw = torch.where(in_mmio, mmio_r, dword)
        lsh = (raw >> (8 * (addr & 3)))
        lval = torch.where(size == 1, lsh & 0xFF, torch.where(size == 2, lsh & 0xFFFF, lsh & M))
        lval = torch.where(O("lb") & (lval >= 0x80), lval - 0x100, lval)
        lval = torch.where(O("lh") & (lval >= 0x8000), lval - 0x1_0000, lval)
        lval = lval & M
        res = torch.where(is_load, lval, res)

        # store data / byte mask
        bmask = torch.where(size == 1, 0xFF, torch.where(size == 2, 0xFFFF, M)) << (8 * (addr & 3))
        bmask = bmask & M
        sdata = (r2 << (8 * (addr & 3))) & bmask

        # WAIT_UNTIL (only blocking register)
        # (a blocking access replays before the jump-target checks, as in iss.py)
        is_wait = is_store & in_mmio & (mwa == 0x81) & ~mis_d
        not_ready = is_wait & (((self.now - sdata) & M) >= 0x8000_0000)
        replay = act & (not_ready | port_nr)
        do = act & ~replay                 # commits or traps
        good = do & ok
        trap = do & ~ok

        # ---- commit
        writes_rd = ~(is_branch | is_store | O("fence") | O("ebreak") | O("illegal"))
        wr = good & writes_rd & (rd != 0)
        new_regs = regs.clone()
        new_regs[self.ar[wr], (rd & 15)[wr]] = res[wr]
        self.regs[:, h, :] = new_regs
        self.pc[:, h] = torch.where(good, nxt, pc)
        self.status[:, h] = torch.where(trap, fault, torch.where(good & O("ebreak"), EBREAK, st))

        sd = good & is_store & in_dmem
        old = self.dmem[self.ar, widx]
        self.dmem[self.ar, widx] = torch.where(sd, (old & ~bmask & M) | sdata, old)
        sm = good & is_store & in_mmio
        merged_out = ((self.gpio_out & ~bmask & M) | sdata) & 0xF_FFFF
        merged_oe = ((self.gpio_oe & ~bmask & M) | sdata) & 0xFF
        self.gpio_out = torch.where(sm & (mwa == 0x40), merged_out, self.gpio_out)
        self.gpio_oe = torch.where(sm & (mwa == 0x41), merged_oe, self.gpio_oe)
        # write-1-to-set / write-1-to-clear aliases (0x110 OUT_SET, 0x114 OUT_CLR, 0x118 OE_SET,
        # 0x11C OE_CLR); sdata already has the unwritten bytes as 0
        self.gpio_out = torch.where(sm & (mwa == 0x44), (self.gpio_out | sdata) & 0xF_FFFF,
                                    self.gpio_out)
        self.gpio_out = torch.where(sm & (mwa == 0x45), self.gpio_out & ~sdata & 0xF_FFFF,
                                    self.gpio_out)
        self.gpio_oe = torch.where(sm & (mwa == 0x46), (self.gpio_oe | sdata) & 0xFF, self.gpio_oe)
        self.gpio_oe = torch.where(sm & (mwa == 0x47), self.gpio_oe & ~sdata & 0xFF, self.gpio_oe)
        if self.ports:
            for a_, nm_ in ((0x44, "out_set"), (0x45, "out_clr"), (0x46, "oe_set"), (0x47, "oe_clr")):
                self._hit(sm & (mwa == a_), PF["gpio:" + nm_])
            self._hit(sm & (mwa >= 0x44) & (mwa <= 0x47) & (size < 4), PF["gpio:alias_subword"])
        for t in range(NT):
            sel = sm & spc_sel & (mwa - 4 == t)
            cur = self.start_pc[:, t]
            self.start_pc[:, t] = torch.where(sel, (((cur & ~bmask & M) | sdata)) & self.pc_mask,
                                              cur)
        te = sm & (mwa == 0)
        for t in range(NT):
            go = te & (((sdata >> t) & 1) == 1) & (self.status[:, t] != RUNNING)
            self.pc[:, t] = torch.where(go, self.start_pc[:, t], self.pc[:, t])
            self.status[:, t] = torch.where(go, RUNNING, self.status[:, t])
        self.retired += do.long()
        if self.ports:
            self._port_commit(h, pk, poff, good & port_ld, good & port_st, sdata, size)
            for nm, m_ in nr_kinds.items():
                self._hit(act & m_, PF["replay:" + nm])
            rd_in = good & is_load & in_mmio & (mwa == 0x42)
            self._hit(rd_in & ((self.gpio_in & 0xF_FF80) != 0), PF["gpio_in:read_nonzero"])
            if self.in_cyc is not None:
                # a GPIO_IN read in the very cycle an input changes (it sees the new level)
                self._hit(rd_in & (self.in_cyc == self.cycle).any(1),
                          PF["gpio_in:read_on_change_cycle"])

        # ---- coverage
        self._hit(do, op)
        bi = op - OPI["beq"]
        self._hit(good & is_branch & taken, F_BR + bi)
        self._hit(good & is_branch & ~taken, F_BR + 6 + bi)
        kind = torch.where(O("illegal"), 0, torch.where(mis_d, 1, torch.where(acc_d, 2,
                           torch.where(mis_t, 3, 4))))
        self._hit(trap, F_FAULT + kind)
        self._hit(replay, F_MISC + MISC.index("wait_replay"))
        # a WAIT_UNTIL whose time had already passed (strictly) when it executed
        self._hit(good & is_wait & (((self.now - sdata) & M) > 0),
                  F_MISC + MISC.index("wait_immediate"))
        lw_ = self.last_writer[self.ar, widx]
        self._hit(good & is_load & in_dmem & (lw_ >= 0) & (lw_ != h),
                  F_MISC + MISC.index("load_other_thread_store"))
        self._hit(good & is_load & in_dmem & (lw_ == h),
                  F_MISC + MISC.index("store_load_same_thread"))
        self.last_writer[self.ar, widx] = torch.where(sd, torch.full_like(w, h), lw_)
        self._hit(good & writes_rd & (rd == 0) & ~O("fence"), F_MISC + MISC.index("x0_write"))
        self._hit(good & is_load & in_mmio, F_MISC + MISC.index("mmio_load"))
        self._hit(good & is_store & in_mmio, F_MISC + MISC.index("mmio_store"))
        self._hit(good & is_store & in_mmio & (size < 4), F_MISC + MISC.index("subword_mmio_store"))
        self._hit(sm & (mwa == 0x41), F_MISC + MISC.index("gpio_oe_write"))
        cls = torch.full_like(w, CLASSES.index("alu"))
        cls = torch.where(is_load, torch.where(in_mmio, CLASSES.index("mmio"), CLASSES.index("load")), cls)
        cls = torch.where(is_store, torch.where(in_mmio, CLASSES.index("mmio"), CLASSES.index("store")), cls)
        cls = torch.where(is_branch, CLASSES.index("branch"), cls)
        cls = torch.where(O("jal") | O("jalr"), CLASSES.index("jump"), cls)
        cls = torch.where(O("lui") | O("auipc"), CLASSES.index("upper"), cls)
        cls = torch.where(O("csrrs"), CLASSES.index("csr"), cls)
        cls = torch.where(O("fence"), CLASSES.index("fence"), cls)
        cls = torch.where(O("ebreak") | O("illegal"), CLASSES.index("end"), cls)
        prev = self.last_class[:, h]
        self._hit(good & (prev >= 0), F_PAIR + prev.clamp(min=0) * len(CLASSES) + cls)
        self.last_class[:, h] = torch.where(good, cls, prev)
        lso = torch.full_like(w, -1)
        for i, nm in enumerate(LSOPS):
            lso = torch.where(O(nm), i, lso)
        self._hit(do & (lso >= 0), F_LSOFF + lso.clamp(min=0) * 4 + (addr & 3))
        self._hit(good & writes_rd & (res == 0), F_ZERO + op)
        uses1 = ~(O("lui") | O("auipc") | O("jal") | O("fence") | O("ebreak") | O("csrrs") |
                  O("illegal"))
        uses2 = is_branch | is_store | is_op
        prd = self.last_rd[:, h]
        self._hit(good & (prd != 0) & ((uses1 & (rs1 == prd)) | (uses2 & (rs2 == prd))), F_DEP)
        self.last_rd[:, h] = torch.where(good, torch.where(writes_rd, rd, 0), prd)
        self._hit(good & uses2 & (rs1 == rs2) & (rs1 != 0), F_SAME)
        shifts = O("sll") | O("slli") | O("srl") | O("srli") | O("sra") | O("srai")
        self._hit(good & shifts & (sh == 0), F_SH)
        self._hit(good & shifts & (sh == 31), F_SH + 1)


def greedy_cover(feat, max_pick=None):
    """Greedy set cover on a [N, F] bool tensor. Returns (picked lane indices, covered mask)."""
    feat = feat.clone()
    covered = torch.zeros(feat.shape[1], dtype=torch.bool, device=feat.device)
    picked = []
    while max_pick is None or len(picked) < max_pick:
        gain = (feat & ~covered).sum(1)
        best = int(gain.argmax())
        if int(gain[best]) == 0:
            break
        picked.append(best)
        covered |= feat[best]
    return picked, covered


# ====================================================================== timed ports
# An independent implementation of the port rules (Plan 2 "Pinned decisions", the ports.py
# docstring and crc.py's documented rule), vectorised over lanes x 4 ports.
HASH_MUL = 0x100000001B3                   # pad-trace hash: h = h*MUL + pads + 1 (mod 2^64)
PSTATE = ["cfg", "period", "width", "txlen", "rxlen", "late", "timed_out", "rx_ovf",
          "st_armed", "st_time", "out_val", "out_level", "oat_pend", "oat_time", "oat_val",
          "w_armed", "w_fired", "w_cond", "w_hasdl", "w_dl", "w_armcyc", "event_time",
          "prev_in", "busy", "t0", "word", "rxword", "crc_cfg", "crc_poly", "crc_val",
          "cw_cfg", "cw_poly", "cw_val", "cw_cfg_f", "cw_poly_f", "cw_val_f",
          "soe", "st_ev", "oat_now",
          # external clock: CFG at the start of the cycle, last clock level, bit sampled,
          # bit index, cycles since t0 (mod P), stretch, START / STOP flags
          "ecfg", "prev_ck", "smp", "xbit", "xph", "stretch", "f_start", "f_stop"]


def _reached(now, t):
    """(int32)(now - t) >= 0"""
    return ((now - t) & M) < 0x8000_0000


def crc_width_mask(cfg):
    return (torch.ones_like(cfg) << ((cfg & 31) + 1)) - 1


def crc_next(cfg, poly, val, bit):
    """THE CRC rule (one message bit), as documented in model/metronome/crc.py:
    normal:    fb = value[w-1] ^ bit; value' = ((value << 1) ^ (fb ? poly : 0)) & mask(w)
    reflected: fb = value[0] ^ bit;   value' = ((value >> 1) ^ (fb ? poly : 0)) & mask(w)
    (in reflected mode the POLY register already holds the bit-reversed polynomial; the
    hardware does not reverse it). The rule lives only here."""
    w = (cfg & 31) + 1
    m = crc_width_mask(cfg)
    v = val & m
    rpoly = poly                     # pre-reflected by software (crc.py, 2026-12-11)
    fb_r = (v ^ bit) & 1
    fb_n = ((v >> (w - 1)) ^ bit) & 1
    nr = (v >> 1) ^ torch.where(fb_r == 1, rpoly, 0)
    nn = (v << 1) ^ torch.where(fb_n == 1, poly, 0)
    return torch.where(((cfg >> 5) & 1) == 1, nr, nn) & m


def _port_init(self):
    z = lambda: torch.zeros(self.n, 4, dtype=torch.int64, device=self.dev)  # noqa: E731
    self.P = {k: z() for k in PSTATE}
    self.P["period"] += 2
    self.P["width"] += 8
    self.txq = torch.zeros(self.n, 4, 4, dtype=torch.int64, device=self.dev)
    self.rxq = torch.zeros(self.n, 4, 4, dtype=torch.int64, device=self.dev)
    zz = torch.zeros(self.n, dtype=torch.int64, device=self.dev)
    self.pad_val, self.pad_oe, self.pad_out_val, self.pad_out_oe = zz, zz, zz, zz
    self.trace_hash = zz.clone()
    self.sn_popped = torch.zeros(self.n, 4, dtype=torch.bool, device=self.dev)  # coverage only


def _pg(self, name, pk):
    return self.P[name][self.ar, pk]


def _pset(self, name, pk, m, val):
    t = self.P[name]
    old = t[self.ar, pk]
    t[self.ar, pk] = torch.where(m, val, old)


def _port_status(P):
    return (P["txlen"] | (P["rxlen"] << 3) | (P["busy"] << 6) | (P["late"] << 7) |
            (P["timed_out"] << 8) | (P["rx_ovf"] << 9) |
            (((P["w_armed"] == 1) & (P["w_fired"] == 0)).long() << 10) |
            (P["f_start"] << 11) | (P["f_stop"] << 12))


def _port_read(self, pk, poff, ld, st):
    """Value of a port register read (state at the start of the cycle) and which accesses
    are not ready (blocking: replay with no side effect)."""
    g = lambda nm: self._pg(nm, pk)  # noqa: E731
    stat = _port_status({k: g(k) for k in ("txlen", "rxlen", "busy", "late", "timed_out",
                                            "rx_ovf", "w_armed", "w_fired",
                                            "f_start", "f_stop")})
    crc_cfg = g("crc_cfg")
    vals = {0x00: g("cfg"), 0x04: g("period"), 0x08: g("width"),
            0x10: self.rxq[self.ar, pk, 0], 0x14: stat, 0x1C: g("out_val"),
            0x28: g("event_time"), 0x40: g("crc_poly"),
            0x44: g("crc_val") & crc_width_mask(crc_cfg), 0x48: crc_cfg}
    pr = torch.zeros_like(pk)
    for o, v in vals.items():
        pr = torch.where(poff == o, v, pr)
    kinds = {
        "rx_empty": ld & (poff == 0x10) & (g("rxlen") == 0),
        "event_pending": ld & (poff == 0x28) & (g("w_armed") == 1) & (g("w_fired") == 0),
        "tx_full": st & (poff == 0x0C) & (g("txlen") >= 4),
        "out_at_pending": st & (poff == 0x20) & (g("oat_pend") == 1),
    }
    nr = kinds["rx_empty"] | kinds["event_pending"] | kinds["tx_full"] | kinds["out_at_pending"]
    return pr, nr, kinds


def _port_commit(self, h, pk, poff, ld, st, v, size):
    """Committed port accesses (at most one per lane per cycle), applied before the tick."""
    P, ar, now = self.P, self.ar, self.now
    g = lambda nm: self._pg(nm, pk)  # noqa: E731
    S = lambda nm, m, val: self._pset(nm, pk, m, val)  # noqa: E731
    # coverage of the access itself
    known = torch.zeros_like(ld)
    for i, o in enumerate(PREG_OFF):
        self._hit(ld & (poff == o), F_PORT + i)
        self._hit(st & (poff == o), F_PORT + len(PREG) + i)
        known |= poff == o
    self._hit(ld & ~known, PF["port_read:unmapped"])
    self._hit(st & ~known, PF["port_write:unmapped"])
    self._hit(st & (size < 4), PF["port:subword_store"])
    self._hit((ld | st) & (pk != h), PF["port:other_port_access"])
    # RX pop
    pop = ld & (poff == 0x10)
    self._hit(pop & (size < 4), PF["rx:pop_subword"])
    for r in ("TX", "START_AT", "OUT_VAL", "OUT_AT", "WAIT", "STATUS", "CRC_POLY", "CRC_VALUE",
              "CRC_CFG"):
        self._hit(st & (poff == PREG_OFF[PREG.index(r)]) & (g("busy") == 1),
                  PF["write_while_busy:" + r])
    rq = self.rxq[ar, pk]
    self.rxq[ar, pk] = torch.where(pop.unsqueeze(1), torch.roll(rq, -1, 1), rq)
    self.sn_popped[ar, pk] |= pop
    S("rxlen", pop, g("rxlen") - 1)
    w = lambda o: st & (poff == o)  # noqa: E731
    m = w(0x00)
    S("cfg", m, v & 0xC07F_FFFF)              # [22:0] (EXTCLK, FRAME), [30] SNIFF, [31] enable
    S("out_level", m, (v >> 16) & 1)
    S("period", w(0x04), torch.clamp(v & 0xFFFF, min=2))
    S("width", w(0x08), torch.clamp(v & 63, 1, 32))
    m = w(0x0C)                                            # TX push
    tl = g("txlen")
    tq = self.txq[ar, pk]
    slot = torch.nn.functional.one_hot(tl.clamp(max=3), 4).bool() & m.unsqueeze(1)
    self.txq[ar, pk] = torch.where(slot, v.unsqueeze(1), tq)
    S("txlen", m, tl + 1)
    m = w(0x14)                                            # STATUS: write 1 to clear
    for bit, nm, f in ((7, "late", "w1c:clear_late"), (8, "timed_out", "w1c:clear_timeout"),
                       (9, "rx_ovf", "w1c:clear_overflow"), (11, "f_start", "ext:w1c_start"),
                       (12, "f_stop", "ext:w1c_stop")):
        c = m & (((v >> bit) & 1) == 1)
        self._hit(c & (g(nm) == 1), PF[f])
        S(nm, c, 0)
    m = w(0x18)
    self._hit(m & (g("soe") == 1), PF["soe:hold_ended_by_start_at"])
    S("st_armed", m, 1)
    S("st_time", m, v)
    S("st_ev", m, 0)
    S("soe", m, 0)                                          # cancels a start on event
    S("out_val", w(0x1C), v & 1)
    m = w(0x20)                                            # OUT_AT
    late = m & _reached(now, v)
    self._hit(late, PF["out_at:late"])
    S("oat_val", m, g("out_val"))
    S("oat_pend", m, 1)
    S("oat_time", m, v)
    S("late", late, 1)
    S("oat_now", m, late.long())        # late: acts next cycle, whatever the distance to T
    self._hit(m & ~_reached(now + 1, v) & late, PF["out_at:wrap_edge"])
    self._hit(ld & (poff == 0x14) & (g("w_armed") == 1) & (g("w_fired") == 0),
              PF["status:wait_armed_read"])
    m = w(0x24)                                            # WAIT
    self._hit(m & (g("w_armed") == 1) & (g("w_fired") == 0), PF["wait:rearm_while_armed"])
    to = (v >> 16) & 0xFFFF
    S("w_dl", m, (now + to * g("period")) & M)
    S("w_hasdl", m, (to != 0).long())
    S("w_armed", m, 1)
    S("w_fired", m, 0)
    S("w_cond", m, v & 3)
    soe_new = (v >> 2) & 1
    self._hit(m & (soe_new == 1), PF["soe:armed"])
    self._hit(m & (soe_new == 0) & (g("soe") == 1), PF["soe:hold_ended_by_wait"])
    S("soe", m, soe_new)
    S("w_armcyc", m, torch.full_like(v, now))
    S("timed_out", m, 0)
    for o, nm in ((0x40, "poly"), (0x44, "val"), (0x48, "cfg")):   # CRC: applied in the tick
        S("cw_" + nm, w(o), v)
        S("cw_" + nm + "_f", w(o), 1)


def _port_data_clk(self):
    """Out-pin and clock-pin levels of every port in the current cycle (state at its start)."""
    P = self.P
    cfg, per, busy = P["cfg"], P["period"], P["busy"] == 1
    off = (self.now - P["t0"]) & M
    ext = ((cfg >> 21) & 1) == 1
    i, ph = torch.where(ext, P["xbit"], off // per), off % per
    pos = torch.where(((cfg >> 15) & 1) == 1, i, P["width"] - 1 - i).clamp(0, 31)
    dout = torch.where(busy, (P["word"] >> pos) & 1, P["out_level"])
    cpol = (cfg >> 18) & 1
    active = torch.where(((cfg >> 19) & 1) == 0, ph >= per // 2, ph < per // 2).long()
    cout = torch.where(busy, cpol ^ active, cpol)
    cout = torch.where(ext, 1 - P["stretch"], cout)      # external clock: hold low = stretch
    return dout, cout


def _pads(self):
    """Pin mux for this cycle: GPIO registers, overridden by enabled ports (lower k wins)."""
    P = self.P
    dout, cout = self._port_data_clk()
    val = self.gpio_out & 0x7FFF
    oe = self.gpio_oe & 0xFF
    claimed = torch.zeros_like(val)
    for k in range(4):
        cfg = P["cfg"][:, k]
        en = ((cfg >> 31) & 1) == 1
        od = ((cfg >> 20) & 1) == 1
        outp = cfg & 31
        clkp = torch.where(((cfg >> 17) & 1) == 1, (cfg >> 10) & 31, 31)
        self._hit(en & (clkp == outp) & (outp < 15), PF["pin:clk_on_own_out_pin"])
        for pin, lvl in ((outp, dout[:, k]), (clkp, cout[:, k])):
            pc = pin.clamp(max=14)
            bit = torch.ones_like(pin) << pc
            free = ((claimed >> pc) & 1) == 0
            self._hit(en & (pin >= 15) & (pin != 31), PF["pin:claim_ge15_ignored"])
            self._hit(en & (pin < 15) & ~free, PF["pin:conflict_lower_port_wins"])
            take = en & (pin < 15) & free
            claimed = torch.where(take, claimed | bit, claimed)
            odm = take & od & (pin >= 7)
            pp = take & ~odm
            ubit = torch.ones_like(pin) << (pin - 7).clamp(0, 7)
            val = torch.where(take, val & ~bit, val)
            val = torch.where(pp, val | (lvl << pc), val)
            oe = torch.where(odm, (oe & ~ubit) | torch.where(lvl == 0, ubit, 0), oe)
            oe = torch.where(pp & (pin >= 7), oe | ubit, oe)
            self._hit(odm & (lvl == 1), PF["pin:od_release"])
            self._hit(odm & (lvl == 0), PF["pin:od_drive0"])
            self._hit(pp & (pin < 7), PF["pin:port_drives_uo"])
            self._hit(pp & (pin >= 7), PF["pin:port_drives_uio"])
            if pin is clkp:
                self._hit(take & (((cfg >> 21) & 1) == 1) & (lvl == 0),
                          PF["ext:stretch_holds_pin"])
    return val, oe


def _port_tick(self):
    """End of the cycle: watcher, shifter (sample, CRC bit, end), CRC, start, OUT_AT."""
    P, n = self.P, self.now
    n1 = (n + 1) & M
    hit = lambda m, f: self._hit(m.any(1), PF[f])  # noqa: E731
    cfg = P["cfg"]
    inpin = (P["ecfg"] >> 5) & 31        # CFG as it was at the start of this cycle, as in the RTL
    pin_in = torch.where(inpin < 7, (self.pad_val.unsqueeze(1) >> inpin) & 1,
                         torch.where(inpin < 20, (self.gpio_in.unsqueeze(1) >> inpin) & 1, 0))
    # ---- external clock (Plan 3 Task 3): clock pin and mode bits from CFG as it was at the
    # start of this cycle (before this cycle's write)
    ecfg = P["ecfg"]
    xon = ((ecfg >> 21) & 1) == 1
    ckp = (ecfg >> 10) & 31
    ck = torch.where(ckp < 7, (self.pad_val.unsqueeze(1) >> ckp) & 1,
                     torch.where(ckp < 20, (self.gpio_in.unsqueeze(1) >> ckp) & 1, 0))
    toggled = xon & (ck != P["prev_ck"])
    s_level = 1 - (((ecfg >> 18) ^ (ecfg >> 19)) & 1)
    e_samp = toggled & (ck == s_level)
    e_drive = toggled & (ck != s_level)
    framing = (xon & (((ecfg >> 22) & 1) == 1) & (ck == 1) & (P["prev_ck"] == 1) &
               (pin_in != P["prev_in"]))
    P["prev_ck"] = ck
    hit(framing & (pin_in == 0), "ext:frame_start")
    hit(framing & (pin_in == 1), "ext:frame_stop")
    P["f_start"] = torch.where(framing & (pin_in == 0), 1, P["f_start"])
    P["f_stop"] = torch.where(framing & (pin_in == 1), 1, P["f_stop"])
    x_was_busy = P["busy"] == 1
    x_half = P["xph"] == P["period"] // 2
    # watcher
    armed = (P["w_armed"] == 1) & (P["w_fired"] == 0)
    cond, prev = P["w_cond"], P["prev_in"]
    cnd = (((cond == 0) & (pin_in == 0)) | ((cond == 1) & (pin_in == 1)) |
           ((cond == 2) & (prev == 0) & (pin_in == 1)) | ((cond == 3) & (prev == 1) & (pin_in == 0)))
    fire = armed & cnd
    tmo = armed & ~cnd & (P["w_hasdl"] == 1) & (P["w_dl"] == n)
    for c, nm in enumerate(["low", "high", "rise", "fall"]):
        hit(fire & (cond == c), "wait:fired_" + nm)
    hit(tmo, "wait:timeout")
    hit((fire | tmo) & (P["w_armcyc"] == n), "wait:fired_at_arm_cycle")
    # start on event: the hit arms START_AT for n + PERIOD (a timeout keeps the hold)
    ev = fire & (P["soe"] == 1)
    hit(ev, "soe:event_arms_start")
    hit(ev & (P["w_armcyc"] == n), "soe:event_at_arm_cycle")
    hit(tmo & (P["soe"] == 1), "soe:timeout_keeps_hold")
    P["st_armed"] = torch.where(ev, 1, P["st_armed"])
    P["st_time"] = torch.where(ev, (n + P["period"]) & M, P["st_time"])
    P["st_ev"] = torch.where(ev, 1, P["st_ev"])
    P["soe"] = torch.where(ev, 0, P["soe"])
    P["w_fired"] = torch.where(fire | tmo, 1, P["w_fired"])
    P["event_time"] = torch.where(fire | tmo, n, P["event_time"])
    P["timed_out"] = torch.where(tmo, 1, P["timed_out"])
    # edge capture (Plan 3 Task 2): this cycle's level against last cycle's, before prev moves
    sn_edge = (((cfg >> 30) & 1) == 1) & (pin_in != prev)
    P["prev_in"] = pin_in
    # shifter
    busy = P["busy"] == 1
    per, width = P["period"], P["width"]
    off = (n - P["t0"]) & M
    xb, tb = busy & xon, busy & ~xon            # external-clock / timed transfer running
    i, ph = torch.where(xon, P["xbit"], off // per), off % per
    pos = torch.where(((cfg >> 15) & 1) == 1, i, width - 1 - i).clamp(0, 31)
    feed = (P["crc_cfg"] >> 7) & 3
    c1 = torch.where(xon, xb & e_samp, tb & (ph == 0)) & (feed == 1)
    crc_bit = torch.where(c1, (P["word"] >> pos) & 1, 0)
    samp = torch.where(xon, xb & e_samp, tb & (ph == per // 2))
    conn = ((cfg >> 5) & 31) != 31
    P["rxword"] = torch.where(samp & conn, P["rxword"] | (pin_in << pos), P["rxword"])
    c2 = samp & (feed == 2)
    crc_bit = torch.where(c2, pin_in, crc_bit)
    crc_has = c1 | c2
    last = samp & (i == width - 1) & conn & (((cfg >> 30) & 1) == 0)   # SNIFF owns the RX FIFO
    push = last & (P["rxlen"] < 4)
    ovf = last & (P["rxlen"] >= 4)
    slot = torch.nn.functional.one_hot(P["rxlen"].clamp(max=3), 4).bool() & push.unsqueeze(2)
    self.rxq = torch.where(slot, P["rxword"].unsqueeze(2), self.rxq)
    P["rxlen"] = P["rxlen"] + push.long()
    P["rx_ovf"] = torch.where(ovf, 1, P["rx_ovf"])
    # ---- edge capture: {new level, NOW[30:0]} for each in-pin change, or overflow
    sn_ok = sn_edge & (P["rxlen"] < 4)
    sn_ovf = sn_edge & (P["rxlen"] >= 4)
    slot = torch.nn.functional.one_hot(P["rxlen"].clamp(max=3), 4).bool() & sn_ok.unsqueeze(2)
    self.rxq = torch.where(slot, ((pin_in << 31) | (n & 0x7FFF_FFFF)).unsqueeze(2), self.rxq)
    P["rxlen"] = P["rxlen"] + sn_ok.long()
    P["rx_ovf"] = torch.where(sn_ovf, 1, P["rx_ovf"])
    hit(sn_ok & (pin_in == 1), "sniff:push_rise")
    hit(sn_ok & (pin_in == 0), "sniff:push_fall")
    hit(sn_ovf, "sniff:overflow")
    hit(sn_ok & busy, "sniff:while_busy")
    hit(sn_ok & (inpin < 7), "sniff:uo_loopback_pin")
    hit(sn_ok & (inpin >= 7) & (inpin < 20), "sniff:input_pin")
    hit(sn_ok & (((cfg >> 31) & 1) == 0), "sniff:enabled_off")
    hit(sn_ok & self.sn_popped, "sniff:push_and_pop_same_cycle")
    self.sn_popped = torch.zeros_like(self.sn_popped)
    hit(push, "rx:push")
    hit(ovf, "rx:overflow")
    hit(last & (inpin < 7), "rx:in_pin_uo_loopback")
    hit(last & (inpin >= 7) & (inpin < 15), "rx:in_pin_uio")
    hit(last & (inpin >= 15) & (inpin < 20), "rx:in_pin_input_only")
    hit(last & (inpin >= 20), "rx:in_pin_unbonded")
    adv = xb & e_drive & (P["smp"] == 1)
    x_end = adv & (P["xbit"] == width - 1)
    x_abort = xb & framing
    hit(xb & e_samp, "ext:sample")
    hit(adv & ~x_end, "ext:advance")
    hit(xb & e_drive & (P["smp"] == 0), "ext:drive_before_sample")
    hit(x_end, "ext:word_end")
    hit(x_abort, "ext:abort")
    hit(push & xb, "ext:rx_push")
    hit(ovf & xb, "ext:rx_overflow")
    hit(c1 & xb | (c2 & xb), "ext:crc_feed")
    hit(xb & e_samp & (((cfg >> 15) & 1) == 1), "ext:lsb_first")
    for md in range(4):
        hit(xb & e_samp & ((((ecfg >> 18) & 1) * 2 + ((ecfg >> 19) & 1)) == md), f"ext:mode{md}")
    hit(xb & e_samp & (ckp < 7), "ext:clk_uo_loopback")
    hit(xb & e_samp & (ckp >= 7) & (ckp < 20), "ext:clk_input_pin")
    hit(~busy & toggled & (P["txlen"] > 0), "ext:edge_at_load_cycle")
    P["smp"] = torch.where(xb & e_samp, 1, torch.where(adv, 0, P["smp"]))
    P["xbit"] = torch.where(adv & ~x_end, P["xbit"] + 1, P["xbit"])
    P["xph"] = torch.where(xb, (P["xph"] + 1) % per, P["xph"])
    end = (tb & (off == width * per - 1)) | x_end | x_abort
    P["busy"] = torch.where(end, 0, P["busy"])
    # CRC: this cycle's register writes and fed bit (writes and bit see the old state;
    # a VALUE write wins over a bit)
    ccfg = P["crc_cfg"]
    wv, wc, wp = P["cw_val_f"] == 1, P["cw_cfg_f"] == 1, P["cw_poly_f"] == 1
    hit(crc_has & (((ccfg >> 5) & 1) == 1) & ~wv, "crc:step_reflected")
    hit(crc_has & (((ccfg >> 5) & 1) == 0) & ~wv, "crc:step_normal")
    hit(crc_has & wv, "crc:value_write_beats_bit")
    hit(crc_has & wc, "crc:cfg_write_same_cycle_as_bit")
    hit(crc_has & ~wv & ((ccfg & 31) == 31), "crc:step_w32")
    hit(crc_has & ~wv & ((ccfg & 31) < 7), "crc:step_w_lt8")
    hit(c1, "crc:feed_tx")
    hit(c2, "crc:feed_rx")
    nv = torch.where(crc_has, crc_next(ccfg, P["crc_poly"], P["crc_val"], crc_bit), P["crc_val"])
    P["crc_val"] = torch.where(wv, P["cw_val"] & crc_width_mask(ccfg), nv)
    P["crc_cfg"] = torch.where(wc, P["cw_cfg"] & 0x1BF, ccfg)
    P["crc_poly"] = torch.where(wp, P["cw_poly"] & M, P["crc_poly"])
    for k in ("cw_val_f", "cw_cfg_f", "cw_poly_f"):
        P[k] = torch.zeros_like(P[k])
    # start of a transfer at n+1
    sa = P["st_armed"] == 1
    held = P["soe"] == 1
    hit(held & (P["txlen"] > 0) & ((P["busy"] == 0) | end), "soe:word_held")
    go = ((P["busy"] == 0) & (P["txlen"] > 0) & (((cfg >> 31) & 1) == 1) & ~held &
          (~sa | _reached(n1, P["st_time"])))
    late = go & sa & (P["st_time"] != n1)
    hit(go & sa & (P["st_ev"] == 1) & ~late, "soe:start_on_time")
    hit(late & (P["st_ev"] == 1), "soe:start_late")
    P["st_ev"] = torch.where(go, 0, P["st_ev"])
    for k in range(4):
        self._hit(go[:, k], PF[f"start:port{k}"])
    clk_en = ((cfg >> 17) & 1) == 1
    mode = ((cfg >> 18) & 1) * 2 + ((cfg >> 19) & 1)
    for md in range(4):
        hit(go & clk_en & (mode == md), f"start:spi_mode{md}")
    hit(go & ~clk_en, "start:no_clock")
    hit(go & (((cfg >> 15) & 1) == 1), "start:lsb_first")
    hit(go & (((cfg >> 15) & 1) == 0), "start:msb_first")
    hit(go & (((cfg >> 16) & 1) == 1), "start:idle_high")
    od = ((cfg >> 20) & 1) == 1
    hit(go & od & ((cfg & 31) >= 7) & ((cfg & 31) < 15), "start:od_uio")
    hit(go & od & ((cfg & 31) < 7), "start:od_uo")
    hit(go & (width == 1), "start:width_1")
    hit(go & (width == 32), "start:width_32")
    hit(go & (per == 2), "start:period_2")
    hit(go & (per % 2 == 1), "start:period_odd")
    hit(go & sa & ~late, "start:start_at_on_time")
    hit(late, "start:start_at_late")
    hit(go & end, "start:back_to_back")
    hit(go & x_end, "ext:back_to_back")
    hit(go & ~end, "start:after_idle_gap")
    P["late"] = torch.where(late, 1, P["late"])
    P["st_armed"] = torch.where(go, 0, P["st_armed"])
    P["busy"] = torch.where(go, 1, P["busy"])
    P["t0"] = torch.where(go, n1, P["t0"])
    P["word"] = torch.where(go, self.txq[:, :, 0], P["word"])
    P["rxword"] = torch.where(go, 0, P["rxword"])
    P["xbit"] = torch.where(go, 0, P["xbit"])
    P["smp"] = torch.where(go, 0, P["smp"])
    P["xph"] = torch.where(go, 0, P["xph"])
    # clock stretching: held from a drive edge that leaves the port without a transfer, let go
    # P//2 cycles into the next transfer
    running = P["busy"] == 1
    st_old = P["stretch"] == 1
    st_new = torch.where(running, xon & st_old & ~(x_was_busy & x_half), xon & (st_old | e_drive))
    hit(~st_old & st_new, "ext:stretch_set")
    hit(st_old & ~st_new & running, "ext:stretch_release")
    P["stretch"] = st_new.long()
    P["ecfg"] = cfg.clone()
    self.txq = torch.where(go.unsqueeze(2), torch.roll(self.txq, -1, 2), self.txq)
    P["txlen"] = P["txlen"] - go.long()
    # OUT_AT
    f = (P["oat_pend"] == 1) & (_reached(n1, P["oat_time"]) | (P["oat_now"] == 1))
    P["oat_now"] = torch.where(f, 0, P["oat_now"])
    hit(f & (P["oat_time"] == n1), "out_at:on_time")
    hit(f & (P["out_level"] != P["oat_val"]), "out_at:level_change")
    P["out_level"] = torch.where(f, P["oat_val"], P["out_level"])
    P["oat_pend"] = torch.where(f, 0, P["oat_pend"])
    for k in range(4):
        for e, m_ in (("start", go), ("rx_push", push), ("wait_fired", fire),
                      ("wait_timeout", tmo), ("out_at_fired", f), ("crc_step", crc_has),
                      ("late", late)):
            self._hit(m_[:, k], PF[f"port{k}:{e}"])
    nb = (P["busy"] == 1).sum(1)
    self._hit(nb >= 2, PF["busy:2_ports"])
    self._hit(nb >= 3, PF["busy:3_ports"])
    self._hit(nb == 4, PF["busy:4_ports"])


def port_snapshot(g, i):
    """Architectural port state of lane i, in the same form as python_port_snapshot()."""
    P = {k: g.P[k][i].tolist() for k in PSTATE}
    out = []
    for k in range(4):
        out.append((P["cfg"][k], P["period"][k], P["width"][k],
                    g.txq[i, k, :P["txlen"][k]].tolist(), g.rxq[i, k, :P["rxlen"][k]].tolist(),
                    P["late"][k], P["timed_out"][k], P["rx_ovf"][k], P["out_val"][k],
                    P["out_level"][k], P["oat_pend"][k], P["event_time"][k], P["busy"][k],
                    P["crc_cfg"][k], P["crc_poly"][k],
                    P["crc_val"][k] & ((1 << ((P["crc_cfg"][k] & 31) + 1)) - 1),
                    P["soe"][k], P["st_armed"][k],
                    P["st_time"][k] if P["st_armed"][k] else 0,
                    P["stretch"][k], P["f_start"][k], P["f_stop"][k]))
    return out


def python_port_snapshot(m):
    out = []
    for p in m.ports.ports:
        out.append((p.cfg, p.period, p.width, list(p.txq), list(p.rxq), p.late, p.timed_out,
                    p.rx_overflow, p.out_val, p.out_level, int(p.oat_pending), p.event_time,
                    int(p.busy), p.crc.cfg, p.crc.poly, p.crc.value,
                    int(p.soe), int(p.start_armed), p.start_time if p.start_armed else 0,
                    int(p.stretch), p.st_start, p.st_stop))
    return out


for _f in (_port_init, _pg, _pset, _port_read, _port_commit, _port_data_clk, _pads, _port_tick):
    setattr(BatchISS, _f.__name__, _f)
