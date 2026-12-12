# Build C programs for Metronome.
#   make -C sw build/<name>.elf build/<name>.imem.hex build/<name>.dmem.hex
# for any sw/tests/<name>.c or sw/examples/<name>.c.  `make -C sw all` builds every test.
CC      = riscv-none-elf-gcc
SIZE    = riscv-none-elf-size
PYTHON ?= python
ARCH    = -march=rv32e_zicsr -mabi=ilp32e
CFLAGS  = $(ARCH) -Os -ffreestanding -nostdlib -nostartfiles -mno-relax -msmall-data-limit=0 \
          -ffunction-sections -fdata-sections -Wall -Wextra -Werror -g -Iinclude \
          -flto -fno-ipa-reference-addressable -fno-unwind-tables -fno-asynchronous-unwind-tables
# -flto: link-time optimization (inlines and trims across files; IMEM is only 4 KB).
# -fno-ipa-reference-addressable: the host reads and writes globals in DMEM by their ELF
#   symbols, but the linker tells LTO nobody outside the program uses them; with this
#   analysis on, LTO would drop globals that the C code only writes (result buffers) and
#   could fold globals it only reads (host-set parameters) to their initial values.
LDFLAGS = -T lib/link.ld -Wl,--gc-sections -Wl,--no-relax
# Every driver in lib/ (unused code is dropped by --gc-sections). lib/mem.c (memset, memcpy,
# memmove, memcmp) is built apart as a plain object, see the rule below.
RT      = lib/crt0.S $(filter-out lib/mem.c,$(wildcard lib/*.c))
MEM     = $(B)/mem.o
B       = build
vpath %.c tests examples

all: $(patsubst tests/%.c,$(B)/%.elf,$(wildcard tests/*.c)) \
     $(patsubst examples/%.c,$(B)/%.elf,$(wildcard examples/*.c))

$(B)/%.elf: %.c $(RT) $(MEM) lib/link.ld $(wildcard include/*.h) Makefile | $(B)
	$(CC) $(CFLAGS) $(LDFLAGS) $(RT) $< $(MEM) -lgcc -o $@

# GCC can emit memset/memcpy calls after link-time optimization has run, so these must be a
# normal (non-LTO) object; and their own loops must not be turned back into such calls.
# (Written under a temporary name, then renamed: test suites run make in parallel.)
$(MEM): lib/mem.c | $(B)
	$(CC) $(filter-out -flto,$(CFLAGS)) -fno-lto -fno-tree-loop-distribute-patterns -c $< \
	    -o $@.$$$$ && mv -f $@.$$$$ $@

$(B)/%.imem.hex $(B)/%.dmem.hex: $(B)/%.elf
	PYTHONPATH=../model $(PYTHON) -m metronome.elf $< $(B)/$*

$(B):
	mkdir -p $@

clean:
	rm -rf $(B)
.PHONY: all clean
.SECONDARY:
