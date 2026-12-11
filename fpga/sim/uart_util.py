"""Testbench side of the UART link: a host that sends bytes into the FPGA's RX pin and
decodes the FPGA's TX pin, written independently of fpga/mt_uart.v (8N1, LSB first)."""
import os
import sys

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "tools", "mtload"))
sys.path.insert(0, os.path.join(REPO, "model"))

from mtload.backends import FpgaUartBackend  # noqa: E402


class UartHost:
    def __init__(self, clk, to_fpga, from_fpga, div):
        self.clk, self.to_fpga, self.from_fpga, self.div = clk, to_fpga, from_fpga, div
        self.rx = bytearray()
        self.ferr = 0
        to_fpga.value = 1
        cocotb.start_soon(self._monitor())

    async def send(self, data):
        for b in data:
            for bit in [0] + [(b >> i) & 1 for i in range(8)] + [1]:
                self.to_fpga.value = bit
                await ClockCycles(self.clk, self.div)

    async def _monitor(self):
        while True:
            await FallingEdge(self.from_fpga)
            await ClockCycles(self.clk, self.div // 2)
            if self.from_fpga.value != 0:
                continue                        # glitch
            v = 0
            for i in range(8):
                await ClockCycles(self.clk, self.div)
                v |= int(self.from_fpga.value) << i
            await ClockCycles(self.clk, self.div)
            if self.from_fpga.value != 1:
                self.ferr += 1
                continue
            self.rx.append(v)

    async def recv(self, n, timeout_cycles):
        waited = 0
        while len(self.rx) < n and waited < timeout_cycles:
            await ClockCycles(self.clk, self.div)
            waited += self.div
        r, self.rx[:] = bytes(self.rx[:n]), self.rx[n:]
        return r


class SimUartBackend(FpgaUartBackend):
    """The real FpgaUartBackend (framing, length checks) with its serial port replaced by the
    simulated UART pins."""

    def __init__(self, host):
        super().__init__(ser=host, baud=1)
        self.host = host

    async def _exchange(self, data, n):
        cocotb.start_soon(self.host.send(data))
        # all bytes go out, each reply byte follows its request byte by < 1 byte time
        return await self.host.recv(n, (len(data) + 4) * 10 * self.host.div * 2)
