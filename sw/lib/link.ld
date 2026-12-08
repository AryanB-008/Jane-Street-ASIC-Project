/* Metronome linker script: Harvard. Code in IMEM, everything else in DMEM. */
OUTPUT_ARCH(riscv)
ENTRY(_start)

MEMORY {
  IMEM (rx)  : ORIGIN = 0x00000000, LENGTH = 4K
  DMEM (rw)  : ORIGIN = 0x10000000, LENGTH = 4K
}

__stack_size = 512;                 /* per thread; must match the shift in crt0.S */
__stack_top = ORIGIN(DMEM) + LENGTH(DMEM);
__stacks_bottom = __stack_top - 4 * __stack_size;

SECTIONS {
  .text : {
    KEEP(*(.text.start))
    *(.text .text.*)
  } > IMEM

  /* The core never reads data from IMEM, so constants live in DMEM too. */
  .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > DMEM
  .data   : { *(.data .data.* .sdata .sdata.*) } > DMEM
  .bss (NOLOAD) : { *(.bss .bss.* .sbss .sbss.* COMMON) } > DMEM
  __data_end = .;

  /DISCARD/ : { *(.comment) *(.riscv.attributes) *(.note*) *(.eh_frame*) }
}

ASSERT(__stack_size == 512, "crt0.S assumes 512-byte stacks")
ASSERT(__data_end <= __stacks_bottom, "DMEM data overlaps the thread stacks")
