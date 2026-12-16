# Formal checks (Plan 1, Task 7).
#   make -C formal            property jobs (isolation, spi_dbg, mmio; BMC + k-induction)
#   make -C formal rvfi       riscv-formal suite on the core (thread 0 vs the RISC-V spec)
# JOBS limits parallel solvers: they need RAM, and the desktop needs some too.
JOBS ?= $(shell ../scripts/jobs.sh 1500 1000 3)
NAMES = isolation spi_dbg mmio crc
NAMES += port pinmux ports
TASKS = $(foreach n,$(NAMES),$(n)_bmc $(n)_prove)

all:
	@$(MAKE) --no-print-directory -j$(JOBS) $(TASKS)
	@fail=0; for t in $(TASKS); do s=$$(cat $$t/status 2>/dev/null || echo MISSING); \
	  printf '%-18s %s\n' $$t "$$s"; case "$$s" in PASS*) ;; *) fail=1;; esac; done; exit $$fail

$(foreach n,$(NAMES),$(n)_bmc): %_bmc:
	-@sby -f $*.sby bmc >/dev/null 2>&1
$(foreach n,$(NAMES),$(n)_prove): %_prove: | %_bmc   # same .sby: run after its bmc (shared sby status files)
	-@sby -f $*.sby prove >/dev/null 2>&1

rvfi:
	./core_rvfi/run.sh $(JOBS)

clean:
	rm -rf $(TASKS)
.PHONY: all rvfi clean $(TASKS)
