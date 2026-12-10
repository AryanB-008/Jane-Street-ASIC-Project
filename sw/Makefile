# Build C programs for Metronome.
#   make -C sw build/<name>.elf build/<name>.imem.hex build/<name>.dmem.hex
# for any sw/tests/<name>.c or sw/examples/<name>.c.  `make -C sw all` builds every test.
CC      = riscv-none-elf-gcc
SIZE    = riscv-none-elf-size
PYTHON ?= python
ARCH    = -march=rv32e_zicsr -mabi=ilp32e
CFLAGS  = $(ARCH) -Os -ffreestanding -nostdlib -nostartfiles -mno-relax -msmall-data-limit=0 \
          -ffunction-sections -fdata-sections -Wall -Wextra -Werror -g -Iinclude
LDFLAGS = -T lib/link.ld -Wl,--gc-sections -Wl,--no-relax
RT      = lib/crt0.S $(wildcard lib/*.c)   # every driver in lib/ (unused code is dropped by --gc-sections)
B       = build
vpath %.c tests examples

all: $(patsubst tests/%.c,$(B)/%.elf,$(wildcard tests/*.c)) \
     $(patsubst examples/%.c,$(B)/%.elf,$(wildcard examples/*.c))

$(B)/%.elf: %.c $(RT) lib/link.ld include/metronome.h | $(B)
	$(CC) $(CFLAGS) $(LDFLAGS) $(RT) $< -lgcc -o $@

$(B)/%.imem.hex $(B)/%.dmem.hex: $(B)/%.elf
	PYTHONPATH=../model $(PYTHON) -m metronome.elf $< $(B)/$*

$(B):
	mkdir -p $@

clean:
	rm -rf $(B)
.PHONY: all clean
.SECONDARY:
