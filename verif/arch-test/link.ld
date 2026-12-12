/* ACT4 linker script for Metronome: Harvard, code in IMEM at 0, everything else in DMEM at
   0x1000_0000. The chip has 4 KB of each; the arch tests are larger (RVTEST_CODE_END alone
   aligns to 4 KB; E-jal-00 is 129 KB because it tests far jumps), so the ACT runs use 256 KB
   of IMEM and 64 KB of DMEM: the bench (verif/arch-test/tb_arch.v) builds mt_core with
   IAW = 16, DAW = 14 and the ISS gets memories of the same size. See README.md. */
OUTPUT_ARCH( "riscv" )
ENTRY(rvtest_entry_point)

MEMORY
{
  imem (rx) : ORIGIN = 0x00000000, LENGTH = 256K
  dmem (rw) : ORIGIN = 0x10000000, LENGTH = 64K
}

PROVIDE(__stack_size = 0x400);
PROVIDE(__num_harts = 1);

SECTIONS
{
  .text.init 0 : { *(.text.init) } > imem
  .text.rvtest . : { *(.text.rvtest) *(.text.rvtest.*) } > imem
  .text.rvmodel . : { *(.text.rvmodel) *(.text.rvmodel.*) *(.text) *(.text.*) } > imem

  .rodata : { *(.rodata) *(.rodata.*) *(.srodata) *(.srodata.*) } > dmem
  .data   : { *(.data) *(.data.*) *(.sdata) *(.sdata.*) *(.tohost) } > dmem
  . = ALIGN(16);
  .bss : {
    __bss_start = .;
    *(.sbss) *(.sbss.*) *(.bss) *(.bss.*) *(COMMON)
    . = ALIGN(16);
    __bss_end = .;
  } > dmem
  . = ALIGN(16);
  __stack_bottom = .;
  . += __stack_size * __num_harts;
  __stack_top = .;
  _end = .;
  ASSERT(_end <= ORIGIN(dmem) + LENGTH(dmem), "ACT data does not fit in DMEM")

  /DISCARD/ : { *(.riscv.attributes) *(.comment) }
}
