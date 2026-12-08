"""Metronome loader/debugger over the SPI load/debug port.

All methods are coroutines, because the simulation backend (cocotb) is asynchronous; hardware
backends implement `transfer` with asyncio too.
"""
import struct

from .protocol import (CMD_READ, CMD_WRITE, DBG_CTRL, DBG_ID, DBG_PC, DBG_REG, DBG_STATUS,
                       DBG_STEP, DMEM_SPI, ID_VALUE, IMEM_SPI, STATUS_NAMES, core_to_spi)

__all__ = ["Loader", "ID_VALUE", "STATUS_NAMES", "core_to_spi"]


class Loader:
    def __init__(self, backend, max_chunk=256):
        self.backend = backend
        self.max_chunk = max_chunk

    # ---- raw access ----------------------------------------------------------------------
    async def write(self, addr: int, data: bytes):
        for off in range(0, len(data), self.max_chunk):
            a = addr + off
            frame = bytes([CMD_WRITE, (a >> 16) & 0xFF, (a >> 8) & 0xFF, a & 0xFF])
            await self.backend.transfer(frame + data[off:off + self.max_chunk])

    async def read(self, addr: int, n: int) -> bytes:
        out = b""
        for off in range(0, n, self.max_chunk):
            a, k = addr + off, min(self.max_chunk, n - off)
            frame = bytes([CMD_READ, (a >> 16) & 0xFF, (a >> 8) & 0xFF, a & 0xFF, 0]) + bytes(k)
            out += (await self.backend.transfer(frame))[5:]
        return out

    async def write_word(self, addr: int, value: int):
        await self.write(addr, struct.pack("<I", value & 0xFFFF_FFFF))

    async def read_word(self, addr: int) -> int:
        return struct.unpack("<I", await self.read(addr, 4))[0]

    # ---- debug ---------------------------------------------------------------------------
    async def chip_id(self) -> int:
        return await self.read_word(DBG_ID)

    async def status(self) -> list:
        s = await self.read_word(DBG_STATUS)
        return [(s >> (3 * h)) & 7 for h in range(4)]

    async def running(self) -> int:
        return await self.read_word(DBG_CTRL)

    async def run(self, mask: int = 0xF):
        """Run the threads in mask; every other running thread is halted."""
        await self.write_word(DBG_CTRL, mask)

    async def halt(self):
        await self.write_word(DBG_CTRL, 0)

    async def step(self, h: int):
        await self.write_word(DBG_STEP, 1 << h)

    async def read_pc(self, h: int) -> int:
        return await self.read_word(DBG_PC + 4 * h)

    async def write_pc(self, h: int, pc: int):
        await self.write_word(DBG_PC + 4 * h, pc)

    async def read_reg(self, h: int, r: int) -> int:
        return await self.read_word(DBG_REG + 0x40 * h + 4 * r)

    async def write_reg(self, h: int, r: int, value: int):
        await self.write_word(DBG_REG + 0x40 * h + 4 * r, value)

    # ---- programs ------------------------------------------------------------------------
    async def load_elf(self, path, entry_threads=0xF):
        """Halt everything, write every loadable segment (with .bss zeroed) and point the PCs
        of `entry_threads` at the ELF entry. Does not start the program (call run())."""
        from elftools.elf.elffile import ELFFile
        await self.halt()
        with open(path, "rb") as f:
            elf = ELFFile(f)
            entry = elf.header.e_entry
            for seg in elf.iter_segments():
                if seg.header.p_type != "PT_LOAD" or seg.header.p_memsz == 0:
                    continue
                data = seg.data() + bytes(seg.header.p_memsz - seg.header.p_filesz)
                await self.write(core_to_spi(seg.header.p_paddr), data)
        for h in range(4):
            if entry_threads >> h & 1:
                await self.write_pc(h, entry)
        return entry


__all__ += ["CMD_READ", "CMD_WRITE", "IMEM_SPI", "DMEM_SPI"]
