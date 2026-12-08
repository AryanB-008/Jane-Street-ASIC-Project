"""SPI load/debug protocol constants (must match src/mt_spi_dbg.v and docs/info.md)."""
CMD_WRITE = 0x02
CMD_READ = 0x03

IMEM_SPI = 0x00_0000
DMEM_SPI = 0x40_0000
DBG = 0x80_0000
DBG_CTRL = DBG + 0x000      # RW: write = run mask (1 run, 0 halt); read = running mask
DBG_STEP = DBG + 0x004      # WO: bit h steps halted thread h by one instruction
DBG_PC = DBG + 0x010        # RW (+4*h): PC of a stopped thread
DBG_STATUS = DBG + 0x020    # RO: 3 bits per thread
DBG_ID = DBG + 0x030        # RO: ID_VALUE
DBG_REG = DBG + 0x100       # RW (+0x40*h + 4*r): register r of thread h
ID_VALUE = 0x4D54_0001

STATUS_NAMES = ["RUNNING", "HALTED", "EBREAK", "ERR_ILLEGAL", "ERR_MISALIGNED", "ERR_ACCESS"]

CORE_IMEM = 0x0000_0000
CORE_DMEM = 0x1000_0000


def core_to_spi(addr: int) -> int:
    """Core address (as in the ELF) -> SPI address."""
    if addr >= CORE_DMEM:
        return DMEM_SPI + (addr - CORE_DMEM)
    return IMEM_SPI + addr
