#!/usr/bin/env python3
"""Read-only PBP/ELF inspection; no third-party Python packages or PSP SDK needed.

The small MIPS decoder is deliberately partial: unknown instructions remain
.word, never nop. No decompilation, emulation or binary modification is done.
"""
import argparse
import bisect
import csv
import hashlib
import json
from pathlib import Path
import re
import struct


def cstring(data, off):
    end = data.find(b"\0", off)
    if off < 0 or off >= len(data) or end < 0:
        raise ValueError("invalid string offset or missing terminator")
    return data[off:end].decode("utf-8", "replace")


def bounded(data, off, size):
    if off < 0 or size < 0 or off + size > len(data):
        raise ValueError(f"out-of-bounds read: offset={off:#x}, size={size:#x}")
    return data[off:off + size]


def sfo(data):
    magic, version, keys, vals, count = struct.unpack_from("<5I", bounded(data, 0, 20))
    if magic != 0x46535000:
        raise ValueError("invalid PARAM.SFO")
    out = {}
    for i in range(count):
        key, fmt, length, capacity, off = struct.unpack("<HHIII", bounded(data, 20 + i * 16, 16))
        v = bounded(data, vals + off, length)
        out[cstring(data, keys + key)] = (struct.unpack("<I", v)[0] if fmt == 0x404
                                         else v.rstrip(b"\0").decode("utf-8", "replace"))
    return out


class Image:
    def __init__(self, path):
        self.path = Path(path)
        self.original = self.path.read_bytes()
        self.pbp = []
        self.metadata = {}
        self.base = 0
        data = self.original
        if data[:4] == b"\0PBP":
            hdr = struct.unpack("<10I", bounded(data, 0, 40))
            offsets = list(hdr[2:]) + [len(data)]
            if offsets[0] < 40 or offsets != sorted(offsets):
                raise ValueError("invalid PBP offsets")
            names = ["PARAM.SFO", "ICON0.PNG", "ICON1.PMF", "PIC0.PNG", "PIC1.PNG",
                     "SND0.AT3", "DATA.PSP", "DATA.PSAR"]
            for i, name in enumerate(names):
                bounded(data, offsets[i], offsets[i + 1] - offsets[i])
                self.pbp.append(dict(name=name, offset=offsets[i], size=offsets[i + 1] - offsets[i]))
            self.metadata = sfo(data[offsets[0]:offsets[1]])
            self.base = offsets[6]
            data = data[offsets[6]:offsets[7]]
        self.data = data
        if data[:6] != b"\x7fELF\x01\x01":
            raise ValueError("DATA.PSP must be a plain little-endian ELF32 (encrypted PRX not supported)")
        hdr = struct.unpack("<16sHHIIIIIHHHHHH", bounded(data, 0, 52))
        if hdr[2] != 8:
            raise ValueError("ELF is not MIPS")
        self.entry, self.flags = hdr[4], hdr[7]
        if hdr[11] < 40:
            raise ValueError("invalid ELF section entry size")
        raw = [struct.unpack("<10I", bounded(data, hdr[6] + i * hdr[11], 40)) for i in range(hdr[12])]
        names = raw[hdr[13]]
        names = bounded(data, names[4], names[5])
        self.sections = []
        for sec in raw:
            name, typ, flags, addr, off, size, link, info, align, entsize = sec
            if typ != 8:
                bounded(data, off, size)
            self.sections.append(dict(name=cstring(names, name), type=typ, flags=flags,
                                      address=addr, offset=off, size=size, link=link, entsize=entsize))
        self.symbols = []
        for sec in self.sections:
            if sec["type"] != 2:
                continue
            st = self.sections[sec["link"]]
            strings = bounded(data, st["offset"], st["size"])
            if sec["entsize"] < 16 or sec["size"] % sec["entsize"]:
                raise ValueError("invalid ELF symbol table")
            for i in range(0, sec["size"], sec["entsize"]):
                n, addr, size, info, other, idx = struct.unpack("<IIIBBH", bounded(data, sec["offset"] + i, 16))
                if not n:
                    continue
                self.symbols.append(dict(name=cstring(strings, n), address=addr, size=size,
                                         type=info & 15, binding=info >> 4, section=idx))
        self.functions = sorted([s for s in self.symbols if s["type"] == 2 and 0 < s["section"] < len(self.sections)],
                                key=lambda s: s["address"])
        self.starts = [s["address"] for s in self.functions]
        self.labels = {}
        for sym in self.symbols:
            if sym["address"] and sym["section"] < len(self.sections):
                self.labels.setdefault(sym["address"], []).append(sym["name"])

    def section_at(self, addr):
        return next((s for s in self.sections if s["flags"] & 2 and s["address"] <= addr < s["address"] + s["size"]), None)

    def at(self, addr, size):
        sec = self.section_at(addr)
        if sec is None or sec["type"] == 8 or addr + size > sec["address"] + sec["size"]:
            raise ValueError(f"address not backed by file bytes: {addr:#x}")
        return bounded(self.data, sec["offset"] + addr - sec["address"], size)

    def label(self, addr):
        if addr in self.labels:
            return "/".join(self.labels[addr])
        i = bisect.bisect_right(self.starts, addr) - 1
        if i >= 0:
            f = self.functions[i]
            if addr < f["address"] + f["size"]:
                return f'{f["name"]}+0x{addr-f["address"]:x}'
        return ""

    def describe(self, addr):
        label = self.label(addr)
        if label:
            return f"0x{addr:08x} <{label}>"
        sec = self.section_at(addr)
        if sec and sec["type"] != 8:
            blob = self.at(addr, min(160, sec["address"] + sec["size"] - addr))
            st = blob.split(b"\0", 1)[0]
            if len(st) >= 3 and all(32 <= c < 127 or c in (9, 10, 13) for c in st):
                return f"0x{addr:08x} {st.decode('ascii')!r}"
            if len(blob) >= 4:
                value = struct.unpack_from("<I", blob)[0]
                val_float = struct.unpack_from("<f", blob)[0]
                return f"0x{addr:08x} [u32=0x{value:08x}, f32={val_float:.8g}]"
        return f"0x{addr:08x}"


REG = ("zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra").split()


def signed16(value):
    return (value & 0x7fff) - (value & 0x8000)


def decode(word, pc):
    """Return instruction text, direct target (if any), and control-flow flag.

    Covers the integer/FPU instructions used in the investigated routines.
    PSP VFPU and unrecognized encodings remain explicit raw words.
    """
    op, rs, rt, rd, sa, fn = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31, word >> 6 & 31, word & 63
    imm, simm = word & 65535, signed16(word)
    r, t, d = REG[rs], REG[rt], REG[rd]
    branch = (pc + 4 + simm * 4) & 0xffffffff
    if word == 0:
        return "nop", None, False
    if op in (2, 3):
        target = ((pc + 4) & 0xf0000000) | ((word & 0x3ffffff) << 2)
        return ("jal" if op == 3 else "j") + f" 0x{target:08x}", target, True
    if op == 0:
        if fn in (0, 2, 3):
            name = {0: "sll", 2: "rotr" if rs == 1 else "srl", 3: "sra"}[fn]
            return f"{name} {d}, {t}, {sa}", None, False
        if fn in (4, 6, 7):
            return f"{ {4:'sllv',6:'rotrv' if sa == 1 else 'srlv',7:'srav'}[fn]} {d}, {t}, {r}", None, False
        if fn == 8:
            return f"jr {r}", None, True
        if fn == 9:
            return f"jalr {d}, {r}", None, True
        if fn in (10, 11):
            return f"{ 'movz' if fn == 10 else 'movn'} {d}, {r}, {t}", None, False
        if fn in (12, 13):
            return f"{'syscall' if fn == 12 else 'break'} 0x{word >> 6 & 0xfffff:x}", None, False
        if fn == 15:
            return f"sync {sa}", None, False
        if fn in (16, 18):
            return f"{'mfhi' if fn == 16 else 'mflo'} {d}", None, False
        if fn in (17, 19):
            return f"{'mthi' if fn == 17 else 'mtlo'} {r}", None, False
        if fn in (24, 25, 26, 27):
            return f"{ {24:'mult',25:'multu',26:'div',27:'divu'}[fn]} {r}, {t}", None, False
        if fn in (32, 33, 34, 35, 36, 37, 38, 39, 42, 43):
            return f"{ {32:'add',33:'addu',34:'sub',35:'subu',36:'and',37:'or',38:'xor',39:'nor',42:'slt',43:'sltu'}[fn]} {d}, {r}, {t}", None, False
    if op == 1 and rt in (0, 1, 2, 3, 16, 17, 18, 19):
        return f"{ {0:'bltz',1:'bgez',2:'bltzl',3:'bgezl',16:'bltzal',17:'bgezal',18:'bltzall',19:'bgezall'}[rt]} {r}, 0x{branch:08x}", branch, True
    if op in (4, 5, 20, 21):
        return f"{ {4:'beq',5:'bne',20:'beql',21:'bnel'}[op]} {r}, {t}, 0x{branch:08x}", branch, True
    if op in (6, 7, 22, 23):
        return f"{ {6:'blez',7:'bgtz',22:'blezl',23:'bgtzl'}[op]} {r}, 0x{branch:08x}", branch, True
    if op in (8, 9, 10, 11):
        return f"{ {8:'addi',9:'addiu',10:'slti',11:'sltiu'}[op]} {t}, {r}, {simm}", None, False
    if op in (12, 13, 14):
        return f"{ {12:'andi',13:'ori',14:'xori'}[op]} {t}, {r}, 0x{imm:x}", None, False
    if op == 15:
        return f"lui {t}, 0x{imm:x}", None, False
    if op == 17:
        if rs in (0, 2, 4, 6):
            return f"{ {0:'mfc1',2:'cfc1',4:'mtc1',6:'ctc1'}[rs]} {t}, f{rd}", None, False
        if rs == 8:
            name = ("bc1t" if rt & 1 else "bc1f") + ("l" if rt & 2 else "")
            return f"{name} cc{rt >> 2}, 0x{branch:08x}", branch, True
        if rs in (16, 17, 20, 21):
            fmt = {16:'s',17:'d',20:'w',21:'l'}[rs]
            fs, ft, fd = rd, rt, sa
            if fn in (0, 1, 2, 3):
                return f"{ {0:'add',1:'sub',2:'mul',3:'div'}[fn]}.{fmt} f{fd}, f{fs}, f{ft}", None, False
            if fn in (4, 5, 6, 7, 12, 13, 14, 15, 32, 33, 36):
                name = {4:'sqrt',5:'abs',6:'mov',7:'neg',12:'round.w',13:'trunc.w',14:'ceil.w',15:'floor.w',32:'cvt.s',33:'cvt.d',36:'cvt.w'}[fn]
                return f"{name}.{fmt} f{fd}, f{fs}", None, False
            if 48 <= fn <= 63:
                cond = ['f','un','eq','ueq','olt','ult','ole','ule','sf','ngle','seq','ngl','lt','nge','le','ngt'][fn-48]
                return f"c.{cond}.{fmt} cc{sa >> 2}, f{fs}, f{ft}", None, False
    if op == 28:
        if fn == 2:
            return f"mul {d}, {r}, {t}", None, False
        if fn in (32, 33):
            return f"{'clz' if fn == 32 else 'clo'} {d}, {r}", None, False
    if op == 31:
        if fn == 0:
            return f"ext {t}, {r}, {sa}, {rd + 1}", None, False
        if fn == 4:
            return f"ins {t}, {r}, {sa}, {rd - sa + 1}", None, False
        if fn == 32 and sa in (2, 16, 24):
            return f"{ {2:'wsbh',16:'seb',24:'seh'}[sa]} {d}, {t}", None, False
    mem = {32:'lb',33:'lh',34:'lwl',35:'lw',36:'lbu',37:'lhu',38:'lwr',40:'sb',41:'sh',42:'swl',43:'sw',46:'swr',48:'ll',49:'lwc1',53:'ldc1',56:'sc',57:'swc1',61:'sdc1'}
    if op in mem:
        reg = f"f{rt}" if op in (49, 53, 57, 61) else t
        return f"{mem[op]} {reg}, {simm}({r})", None, False
    return f".word 0x{word:08x}  # unrecognized", None, False


def instructions(image, function):
    b = image.at(function['address'], function['size'])
    for i in range(0, len(b) - 3, 4):
        yield function['address'] + i, struct.unpack_from('<I', b, i)[0]


def disassemble(image, function):
    out = [f"\n{function['address']:08x} <{function['name']}> ({function['size']} bytes):"]
    # Conservative annotation of nearby LUI materializations. Clear at control
    # flow boundaries; these are hints, not dataflow analysis or proof of use.
    upper = {}
    gp = next((s['address'] for s in image.symbols if s['name'] == '_gp'), None)
    for pc, word in instructions(image, function):
        text, target, flow = decode(word, pc)
        note = []
        op, rs, rt = word >> 26, word >> 21 & 31, word >> 16 & 31
        if target is not None:
            note.append(image.label(target))
        if op == 15:
            upper[rt] = (word & 65535) << 16
        elif op in (9, 13, 32, 33, 35, 36, 37, 40, 41, 43, 49, 57):
            base = upper.get(rs)
            if rs == 28 and gp is not None:
                base = gp
            if base is not None:
                value = (base | (word & 65535)) if op == 13 else (base + signed16(word)) & 0xffffffff
                note.append('address hint: ' + image.describe(value))
            if op in (9, 13, 32, 33, 35, 36, 37):
                upper.pop(rt, None)
        else:
            # Unknown writes must never propagate a stale LUI value.
            upper.clear()
        out.append(f"  {pc:08x}: {word:08x}  {text}" + ("  # " + "; ".join(n for n in note if n) if any(note) else ""))
        if flow:
            upper.clear()
    return '\n'.join(out) + '\n'


def write_tsv(path, fields, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fields, delimiter='\t', extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def inspect(image, out):
    out.mkdir(parents=True, exist_ok=True)
    (out / 'DATA.PSP.elf').write_bytes(image.data)
    write_tsv(out / 'sections.tsv', ['name','type','flags','address','offset','size'], image.sections)
    write_tsv(out / 'symbols.tsv', ['name','address','size','type','binding','section'], image.symbols)
    write_tsv(out / 'functions.tsv', ['name','address','size','binding','section'], image.functions)
    write_tsv(out / 'native_functions.tsv', ['name','address','size'],
              [f for f in image.functions if f['name'].startswith('native_')])
    (out / 'symbols.json').write_text(json.dumps(image.symbols, indent=2) + '\n')
    (out / 'symbols.sym').write_text('\n'.join(f"{s['address']:08X} {s['name']}" for s in image.symbols
                                              if s['address'] and s['section'] < len(image.sections)) + '\n')
    calls, indirect = [], []
    for f in image.functions:
        for pc, word in instructions(image, f):
            if word >> 26 in (2, 3):
                text, target, _ = decode(word, pc)
                calls.append(dict(caller=f['name'], caller_address=f['address'], pc=pc,
                                  kind='call' if word >> 26 == 3 else 'jump',
                                  target=target, callee=image.label(target)))
            elif word >> 26 == 0 and word & 63 == 9:
                indirect.append(dict(caller=f['name'], pc=pc, register=REG[word >> 21 & 31]))
    write_tsv(out / 'direct_edges.tsv', ['caller','caller_address','pc','kind','target','callee'], calls)
    write_tsv(out / 'indirect_calls.tsv', ['caller','pc','register'], indirect)
    slots = []
    for sym in image.symbols:
        if 'vtable' not in sym['name'].lower() or sym['type'] != 1 or not sym['size']:
            continue
        for off in range(0, sym['size'] - 3, 4):
            value = struct.unpack('<I', image.at(sym['address'] + off, 4))[0]
            slots.append(dict(table=sym['name'], offset=hex(off), address=hex(sym['address'] + off),
                              target=hex(value), symbol=image.label(value) if value else 'NULL'))
    write_tsv(out / 'vtable_slots.tsv', ['table','offset','address','target','symbol'], slots)
    imports = []
    stubs = next((s for s in image.sections if s['name'] == '.lib.stub'), None)
    if stubs:
        pos, end = stubs['address'], stubs['address'] + stubs['size']
        while pos < end:
            name, version, flags, words, variables, count, nids, entries = struct.unpack('<IHHBBHII', image.at(pos, 20))
            if words < 5 or pos + words * 4 > end:
                raise ValueError('invalid PSP import descriptor')
            sec = image.section_at(name)
            if sec is None:
                raise ValueError('invalid PSP import library name')
            library = cstring(image.at(name, sec['address'] + sec['size'] - name), 0)
            for idx in range(count):
                nid = struct.unpack('<I', image.at(nids + idx * 4, 4))[0]
                addr = entries + idx * 8
                imports.append(dict(library=library, nid=f'0x{nid:08x}', address=f'0x{addr:08x}', symbol=image.label(addr)))
            pos += words * 4
    write_tsv(out / 'imports.tsv', ['library','nid','address','symbol'], imports)
    strings = []
    for sec in image.sections:
        if not sec['flags'] & 2 or sec['type'] == 8 or sec['flags'] & 4:
            continue
        blob = image.data[sec['offset']:sec['offset'] + sec['size']]
        for m in re.finditer(rb'[\x20-\x7e]{5,}', blob):
            strings.append(dict(address=sec['address'] + m.start(), offset=sec['offset'] + m.start(),
                                pbp_offset=image.base + sec['offset'] + m.start(), value=m.group().decode()))
    write_tsv(out / 'strings.tsv', ['address','offset','pbp_offset','value'], strings)
    pat = re.compile(r'^(main|getDefaultPath|resolvePath|readFileText|writeFileText|fileExists|psp|imaAdpcm|mixAudio|loadFileRaw)|[Ff]rame|TrackPosition|SoundLength')
    focused = [f for f in image.functions if f['size'] and pat.search(f['name'])]
    with (out / 'focused.asm').open('w') as fp:
        fp.write('# Partial MIPS decoder. Branch delay slots apply; .word means unsupported.\n')
        fp.write('# Address hints are local LUI/GP heuristics, not proven cross-references.\n')
        for f in focused:
            fp.write(disassemble(image, f))
    summary = dict(input=str(image.path.resolve()), sha256=hashlib.sha256(image.original).hexdigest(),
                   elf_sha256=hashlib.sha256(image.data).hexdigest(), pbp_sections=image.pbp,
                   sfo=image.metadata, entry=image.entry, elf_flags=hex(image.flags),
                   symbols=len(image.symbols), functions=len(image.functions),
                   native_functions=sum(f['name'].startswith('native_') for f in image.functions),
                   direct_edges=len(calls), indirect_calls=len(indirect),
                   imports=len(imports), native_code_bytes=sum(f['size'] for f in image.functions if f['name'].startswith('native_')),
                   debug_sections=[s['name'] for s in image.sections if s['name'].startswith('.debug')],
                   limits=['Static analysis only; no emulator or hardware execution.',
                           'Symbols do not recover original C source; DWARF may only describe SDK libraries.',
                           'Direct edges exclude dynamic vtable targets; jump edges may be intra-function.',
                           'Partial decoder leaves unsupported Allegrex/VFPU instructions as raw .word.'])
    (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('input', type=Path)
    ap.add_argument('--out', type=Path, default=Path(__file__).parent / 'local')
    ap.add_argument('--function', help='disassemble exact symbol name (all matching local duplicates)')
    args = ap.parse_args()
    try:
        image = Image(args.input)
        if args.function:
            funcs = [f for f in image.functions if f['name'] == args.function]
            if not funcs:
                ap.error('function not found: ' + args.function)
            for f in funcs:
                print(disassemble(image, f))
        else:
            inspect(image, args.out)
    except (ValueError, struct.error, IndexError, OSError) as e:
        ap.exit(1, f'error: {e}\n')


if __name__ == '__main__':
    main()
