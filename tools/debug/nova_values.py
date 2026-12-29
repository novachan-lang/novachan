"""Decode NOVA runtime values from a stopped process's memory (workstream D.3).

Shared by nova_gdb.py and nova_lldb.py. Pure memory reads, no calls into the program, so it is
safe at any stop. NOVA's uniform value model (nova_runtime.c):
  * a small or negative integer is itself;
  * a heap value points at its payload, with an 8-byte header [rc:i32 | tag:i32] just before it,
    tag's high half 0x4E56 and low half the kind: 0 raw string, 1 list, 2 dict, 4 fat string,
    5 struct, 6 iterator, 7 box, 8 bytes;
  * list   {int64 *data; int64 size; int64 cap; int64 elem_kind}  (elem_kind 1 raw ints, 2 raw doubles)
  * dict   {int64 *keys; int64 *vals; uint64 *hashes; int64 size; ...}  (insertion order)
  * box    {int64 kind; int64 payload}  (0 bool, 1 float bits, 2 null, 3 int)
  * a string literal compiled into the program has no header: shown when it reads as text.
`mem` is an object with u32(addr), u64(addr) and cstr(addr, limit) that raise on a bad read, and
`tags`: true when the program stores ints tagged (C-01: value << 1 | 1, the runtime's
nova_debug_tags_active). A word inside a list or dict that is odd is then a tagged int; a local
(depth 0) is never decoded this way, as a typed int local holds the raw number.
"""
import struct

NOVA_MAGIC = 0x4E560000
MAX_ITEMS = 20
MAX_DEPTH = 3


def _s64(v):
    v &= 0xFFFFFFFFFFFFFFFF
    return v - (1 << 64) if v >= (1 << 63) else v


def _f64(bits):
    return struct.unpack("<d", struct.pack("<Q", bits & 0xFFFFFFFFFFFFFFFF))[0]


def _fmt_float(x):
    r = repr(x)
    return r if ("." in r or "e" in r or "n" in r) else r + ".0"


def _quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def render(v, mem, depth=0):
    v &= 0xFFFFFFFFFFFFFFFF
    sv = _s64(v)
    if depth > 0 and (v & 1) and getattr(mem, "tags", False):
        return str(sv >> 1)
    if v < 0x10000 or sv < 0:
        return str(sv)
    try:
        magic = mem.u32(v - 4)
    except Exception:
        return str(sv)
    if (magic & 0xFFFF0000) != NOVA_MAGIC:
        try:
            s = mem.cstr(v, 256)
            if s and len(s) < 200 and all(32 <= ord(c) < 127 for c in s):
                return _quote(s)
        except Exception:
            pass
        return str(sv)
    tag = magic & 0xFFFF
    if tag == 8:
        return "bytes(len=%d)" % _s64(mem.u64(v + 8))
    kind = tag & 7
    if kind in (0, 4):
        return _quote(mem.cstr(v, 8192))
    if depth >= MAX_DEPTH:
        return {1: "[...]", 2: "{...}"}.get(kind, "...")
    if kind == 1:
        data, size = mem.u64(v), _s64(mem.u64(v + 8))
        ek = _s64(mem.u64(v + 24))
        items = []
        for i in range(min(max(size, 0), MAX_ITEMS)):
            e = mem.u64(data + 8 * i)
            if ek == 1:
                items.append(str(_s64(e)))
            elif ek == 2:
                items.append(_fmt_float(_f64(e)))
            else:
                items.append(render(e, mem, depth + 1))
        if size > MAX_ITEMS:
            items.append("... %d more" % (size - MAX_ITEMS))
        return "[" + ", ".join(items) + "]"
    if kind == 2:
        keys, vals, size = mem.u64(v), mem.u64(v + 8), _s64(mem.u64(v + 24))
        items = []
        for i in range(min(max(size, 0), MAX_ITEMS)):
            items.append(render(mem.u64(keys + 8 * i), mem, depth + 1) + ": " +
                         render(mem.u64(vals + 8 * i), mem, depth + 1))
        if size > MAX_ITEMS:
            items.append("... %d more" % (size - MAX_ITEMS))
        return "{" + ", ".join(items) + "}"
    if kind == 7:
        bk, payload = _s64(mem.u64(v)), mem.u64(v + 8)
        if bk == 0:
            return "true" if payload else "false"
        if bk == 1:
            return _fmt_float(_f64(payload))
        if bk == 2:
            return "null"
        if bk == 3:
            return str(_s64(payload))
        return "<box %d>" % bk
    return {5: "<struct>", 6: "<iterator>"}.get(kind, "<nova heap kind %d>" % kind)


def safe_render(v, mem):
    try:
        return render(v, mem)
    except Exception:
        return str(_s64(v))
