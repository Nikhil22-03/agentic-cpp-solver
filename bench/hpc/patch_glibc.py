"""Let vLLM 0.11.0's _moe_C extension load on glibc 2.28 (Rocky Linux 8).

It asks libm for log2 as GLIBC_2.29. glibc 2.28 has the same function as GLIBC_2.2.5; the 2.29
version only dropped the old errno wrapper. This points that one version requirement at GLIBC_2.2.5.
"""
import shutil
import struct
import sys
from pathlib import Path

OLD, NEW = b"GLIBC_2.29", b"GLIBC_2.2.5"
SHT_GNU_VERNEED = 0x6FFFFFFE


def elf_hash(name):
    h = 0
    for c in name:
        h = (h << 4) + c
        g = h & 0xF0000000
        h = (h ^ (g >> 24)) & ~g & 0xFFFFFFFF
    return h


path = Path(sys.argv[1])
data = bytearray(path.read_bytes())
assert data[:6] == b"\x7fELF\x02\x01", "expected 64-bit little-endian ELF"
shoff, = struct.unpack_from("<Q", data, 0x28)
shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shentsize) for i in range(shnum)]
need = next(s for s in sections if s[1] == SHT_GNU_VERNEED)
strtab, strsize = sections[need[6]][4:6]
new_offset = data.index(b"\0" + NEW + b"\0", strtab, strtab + strsize) + 1 - strtab
changed, entry = 0, need[4]
while True:
    _, count, file, aux, following = struct.unpack_from("<HHIII", data, entry)
    library = bytes(data[strtab + file:data.index(0, strtab + file)])
    position = entry + aux
    for _ in range(count):
        _, _, _, name, step = struct.unpack_from("<IHHII", data, position)
        if data[strtab + name:data.index(0, strtab + name)] == OLD:
            assert library == b"libm.so.6", library
            struct.pack_into("<I", data, position, elf_hash(NEW))
            struct.pack_into("<I", data, position + 8, new_offset)
            changed += 1
        position += step
    if not following:
        break
    entry += following
if changed:
    shutil.copy2(path, path.with_name(path.name + ".orig"))
    path.write_bytes(data)
print(f"patched {changed} version requirement(s) in {path.name}")
