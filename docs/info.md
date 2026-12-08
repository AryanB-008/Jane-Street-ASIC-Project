## How it works

Metronome is a protocol emulator you program in C. It contains a small 4-thread RISC-V
processor (RV32E, one instruction per clock, threads take turns in a fixed order, so each thread
runs every 4th clock and never slows the others down). Programs are written in C, compiled with
a stock RISC-V GCC, and loaded over SPI. Timing comes from hardware, not instruction counting:
a store to `WAIT_UNTIL` pauses only that thread until an exact clock cycle, so a C program can
change a pin on a precise cycle (see `sw/examples/blink.c`). Timed ports for protocols (shift
registers, line coding, CRC) arrive in a later revision.

Memories: 4 KB instruction SRAM and 4 KB data SRAM (IHP macros).

## How to test

Everything goes through the SPI load/debug port (mode 0, MSB first, SCK at most clk/4):

| Frame | Bytes |
|---|---|
| WRITE | `0x02`, address (3 bytes, MSB first), data bytes… |
| READ  | `0x03`, address (3 bytes), 1 dummy byte, then data bytes on MISO… |

The address auto-increments per byte; 32-bit values are little-endian.

| SPI address | Contents |
|---|---|
| `0x00_0000` | instruction memory (4 KB) |
| `0x40_0000` | data memory (4 KB; the core sees it at `0x1000_0000`) |
| `0x80_0000` | `DBG_CTRL`: write a run mask (bit h = 1 runs thread h, 0 halts it); read = running threads |
| `0x80_0004` | `DBG_STEP`: write bit h to execute one instruction on halted thread h |
| `0x80_0010 + 4h` | `DBG_PC[h]`: PC of thread h (writable while it is stopped) |
| `0x80_0020` | `DBG_STATUS`: 3 bits per thread: 0 running, 1 halted, 2 ebreak, 3 illegal instruction, 4 misaligned, 5 access error |
| `0x80_0030` | `DBG_ID`: reads `0x4D540001` |
| `0x80_0100 + 0x40h + 4r` | register x_r of thread h (while stopped) |

Memories can only be read or written while no thread is running. Debug registers are written
as whole 32-bit words.

To run a program: write the ELF's segments to memory (`.bss` as zeros), set `DBG_PC[0]` to
the entry point, write `1` to `DBG_CTRL`, and poll `DBG_STATUS`. The Python loader in
`tools/mtload` does all of this. Quick check after reset: read `DBG_ID` and expect
`0x4D540001`, and `DBG_STATUS` should read `0x249` (all four threads halted).

## External hardware

An SPI host (the demo board's RP2350, or any USB-SPI adapter) for loading programs. For the
blink example, an LED or logic analyzer on `uo_out[0]`.
