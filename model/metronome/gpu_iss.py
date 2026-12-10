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
NFEAT = F_SH + 2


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
    return names


def _s32(x):
    return torch.where(x >= 0x8000_0000, x - 0x1_0000_0000, x)


class BatchISS:
    def __init__(self, imem, dmem=None, start_pc=None, mask=0xF, device=None,
                 imem_words=1024, dmem_words=1024):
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
        if c >= 3:
            self._execute((c - 3) % NT)
        self.cycle += 1
        self.now = (self.now + 1) & M

    def run(self, max_cycles=20000):
        while self.cycle < max_cycles and self.running_any():
            self.step()
        # every thread stopped: flag lanes where all threads ended normally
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
        # GPIO_IN: external inputs are 0 in these runs; uo_out bits 0..6 read back GPIO_OUT
        mmio_r = torch.where(mwa == 0x42, self.gpio_out & 0x7F, mmio_r)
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
        is_wait = is_store & in_mmio & (mwa == 0x81) & ok
        not_ready = is_wait & (((self.now - sdata) & M) >= 0x8000_0000)
        replay = act & not_ready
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
