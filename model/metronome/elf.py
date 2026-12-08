"""Turn a Metronome ELF into IMEM and DMEM word images.

    python -m metronome.elf prog.elf out/prog   ->  out/prog.imem.hex, out/prog.dmem.hex
(one 32-bit hex word per line, full memory size, $readmemh compatible)
"""
import sys

from elftools.elf.elffile import ELFFile

IMEM_BASE, DMEM_BASE = 0x0000_0000, 0x1000_0000


def load_elf(path, imem_words=1024, dmem_words=1024):
    """Return (imem words, dmem words with .bss zeroed, entry address)."""
    mem = {IMEM_BASE: bytearray(imem_words * 4), DMEM_BASE: bytearray(dmem_words * 4)}
    with open(path, "rb") as f:
        elf = ELFFile(f)
        entry = elf.header.e_entry
        for seg in elf.iter_segments():
            if seg.header.p_type != "PT_LOAD" or seg.header.p_memsz == 0:
                continue
            addr = seg.header.p_paddr
            data = seg.data() + bytes(seg.header.p_memsz - seg.header.p_filesz)
            base = DMEM_BASE if addr >= DMEM_BASE else IMEM_BASE
            off = addr - base
            if off + len(data) > len(mem[base]):
                raise ValueError(f"segment at {addr:#x} does not fit in memory")
            mem[base][off:off + len(data)] = data

    def words(b):
        return [int.from_bytes(b[i:i + 4], "little") for i in range(0, len(b), 4)]
    return words(mem[IMEM_BASE]), words(mem[DMEM_BASE]), entry


def symbol(path, name):
    """Address of a symbol in the ELF."""
    with open(path, "rb") as f:
        sym = ELFFile(f).get_section_by_name(".symtab").get_symbol_by_name(name)
        if not sym:
            raise KeyError(name)
        return sym[0].entry.st_value


def write_hex(words, path):
    with open(path, "w") as f:
        f.writelines(f"{w:08x}\n" for w in words)


if __name__ == "__main__":
    im, dm, _ = load_elf(sys.argv[1])
    write_hex(im, sys.argv[2] + ".imem.hex")
    write_hex(dm, sys.argv[2] + ".dmem.hex")
