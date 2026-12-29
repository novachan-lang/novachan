"""gdb pretty-printer for NOVA values (workstream D.3).

    (gdb) source tools/debug/nova_gdb.py

A NOVA program built at -O0 (`nova build -O0`, `nova run`, or NOVA_DWARF_VARS=1) types each local
`nova_value`; `info locals`, `print x` and the frame view then show [1, 2], {"a": 1}, "text",
true, null and floats instead of raw 64-bit numbers. `novap <expr>` renders any expression.
"""
import os
import sys

import gdb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nova_values  # noqa: E402


class _Mem:
    def __init__(self):
        self.inf = gdb.selected_inferior()
        self.tags = False
        try:
            self.tags = int(gdb.parse_and_eval("*(int*)&nova_debug_tags_active")) != 0
        except Exception:
            pass   # a runtime from before the marker: ints are raw

    def _read(self, addr, n):
        return bytes(self.inf.read_memory(addr, n))

    def u32(self, addr):
        return int.from_bytes(self._read(addr, 4), "little")

    def u64(self, addr):
        return int.from_bytes(self._read(addr, 8), "little")

    def cstr(self, addr, limit):
        out = bytearray()
        while len(out) < limit:
            chunk = self._read(addr + len(out), 64)
            z = chunk.find(b"\0")
            if z >= 0:
                out += chunk[:z]
                break
            out += chunk
        return out.decode("utf-8", "replace")


class NovaValuePrinter:
    def __init__(self, val):
        self.val = val

    def to_string(self):
        return nova_values.safe_render(int(self.val.cast(gdb.lookup_type("long"))), _Mem())


def _lookup(val):
    t = val.type.strip_typedefs() if val.type.code == gdb.TYPE_CODE_TYPEDEF else val.type
    name = str(val.type)
    if name == "nova_value" or str(t) == "nova_value":
        return NovaValuePrinter(val)
    return None


class NovaPrint(gdb.Command):
    """novap EXPR: render EXPR as a NOVA value."""

    def __init__(self):
        super().__init__("novap", gdb.COMMAND_DATA)

    def invoke(self, arg, from_tty):
        v = gdb.parse_and_eval(arg)
        print(nova_values.safe_render(int(v.cast(gdb.lookup_type("long"))), _Mem()))


gdb.pretty_printers.append(_lookup)
NovaPrint()
