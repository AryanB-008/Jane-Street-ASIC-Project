"""CLI: python -m mtload --backend {fpga-uart,rp2350} prog.elf  (hardware backends: Plan 3)."""
import argparse
import asyncio

from . import Loader, STATUS_NAMES
from .backends import FpgaUartBackend, Rp2350Backend
from .backends import DemoBoardBackend


def _run_demoboard(a, port):
    """--backend demoboard (or rp2350): Tiny Tapeout demo board, see DemoBoardBackend."""
    be = DemoBoardBackend(port, clock_hz=int(a.clock_mhz * 1e6), upload=not a.fw_on_board)

    async def go():
        ld = Loader(be)
        await ld.load_elf(a.elf)
        await ld.run(a.threads)
        print("status:", [STATUS_NAMES[s] for s in await ld.status()])
    try:
        asyncio.run(go())
    finally:
        be.close()


def main():
    ap = argparse.ArgumentParser(description="Load and run a program on Metronome")
    ap.add_argument("--backend", choices=["fpga-uart", "rp2350"], required=True)
    ap._option_string_actions["--backend"].choices.append("demoboard")   # TT demo board
    ap.add_argument("--clock-mhz", type=float, default=60.0,
                    help="demoboard: project clock in MHz (at most 60)")
    ap.add_argument("--fw-on-board", action="store_true",
                    help="demoboard: import mtload_fw from the board's flash instead of uploading")
    ap.add_argument("--port", default="/dev/ttyUSB1")
    ap.add_argument("--threads", type=lambda s: int(s, 0), default=1)
    ap.add_argument("elf")
    a = ap.parse_args()
    if a.backend in ("demoboard", "rp2350"):
        return _run_demoboard(a, a.port if a.port != ap.get_default("port") else None)
    be = FpgaUartBackend(a.port) if a.backend == "fpga-uart" else Rp2350Backend()

    async def go():
        ld = Loader(be)
        await ld.load_elf(a.elf)
        await ld.run(a.threads)
        print("status:", [STATUS_NAMES[s] for s in await ld.status()])
    asyncio.run(go())


if __name__ == "__main__":
    main()
