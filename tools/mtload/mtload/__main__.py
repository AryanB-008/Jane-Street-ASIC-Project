"""CLI: python -m mtload --backend {fpga-uart,rp2350} prog.elf  (hardware backends: Plan 3)."""
import argparse
import asyncio

from . import Loader, STATUS_NAMES
from .backends import FpgaUartBackend, Rp2350Backend


def main():
    ap = argparse.ArgumentParser(description="Load and run a program on Metronome")
    ap.add_argument("--backend", choices=["fpga-uart", "rp2350"], required=True)
    ap.add_argument("--port", default="/dev/ttyUSB1")
    ap.add_argument("--threads", type=lambda s: int(s, 0), default=1)
    ap.add_argument("elf")
    a = ap.parse_args()
    be = FpgaUartBackend(a.port) if a.backend == "fpga-uart" else Rp2350Backend()

    async def go():
        ld = Loader(be)
        await ld.load_elf(a.elf)
        await ld.run(a.threads)
        print("status:", [STATUS_NAMES[s] for s in await ld.status()])
    asyncio.run(go())


if __name__ == "__main__":
    main()
