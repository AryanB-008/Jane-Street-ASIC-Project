# mtload — Metronome loader and debugger

Talks to the chip's SPI load/debug port (see `docs/info.md` for the protocol).

```
python -m mtload --backend sim prog.elf        # (sim backend is used from cocotb tests)
```

Backends implement one coroutine, `transfer(tx: bytes) -> bytes` (one full-duplex SPI frame
with CS_n held low):
- `SimBackend(dut, div=8)` — cocotb, bit-bangs the pins of the Tiny Tapeout top `tb`.
- `FpgaUartBackend` — Boolean Board through a UART→SPI bridge (Plan 3; framing documented
  in the class).
- `Rp2350Backend` — Tiny Tapeout demo board (Plan 3).

`FpgaUartBackend(port)` is implemented (fpga/README.md has the board steps; needs pyserial):
`python -m mtload --backend fpga-uart --port /dev/ttyUSB1 prog.elf` (with `PYTHONPATH=tools/mtload`).
Tests: `python -m pytest tools/mtload/tests`.
