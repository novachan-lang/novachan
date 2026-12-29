"""lldb pretty-printer for NOVA values (workstream D.3).

    (lldb) command script import tools/debug/nova_lldb.py

Locals typed `nova_value` (a NOVA program built at -O0, or with NOVA_DWARF_VARS=1) show as
[1, 2], {"a": 1}, "text", true, null and floats. `novap <expr>` renders any expression.
The VS Code extension loads this file into lldb-dap for its Run and Debug panel.
"""
import os
import sys

import lldb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nova_values  # noqa: E402


class _Mem:
    def __init__(self, process):
        self.p = process
        self.tags = False
        try:
            target = process.GetTarget()
            syms = target.FindSymbols("nova_debug_tags_active")
            if syms.GetSize() > 0:
                addr = syms.GetContextAtIndex(0).GetSymbol().GetStartAddress().GetLoadAddress(target)
                self.tags = self.u32(addr) != 0
        except Exception:
            pass   # a runtime from before the marker: ints are raw

    def u32(self, addr):
        err = lldb.SBError()
        v = self.p.ReadUnsignedFromMemory(addr, 4, err)
        if not err.Success():
            raise ValueError("read")
        return v

    def u64(self, addr):
        err = lldb.SBError()
        v = self.p.ReadUnsignedFromMemory(addr, 8, err)
        if not err.Success():
            raise ValueError("read")
        return v

    def cstr(self, addr, limit):
        err = lldb.SBError()
        s = self.p.ReadCStringFromMemory(addr, limit, err)
        if not err.Success() or s is None:
            raise ValueError("read")
        return s


def nova_summary(valobj, internal_dict):
    return nova_values.safe_render(valobj.GetValueAsUnsigned(), _Mem(valobj.GetProcess()))


def novap_command(debugger, command, result, internal_dict):
    process = debugger.GetSelectedTarget().GetProcess()
    frame = process.GetSelectedThread().GetSelectedFrame()
    val = frame.EvaluateExpression(command)
    if val is None or not val.IsValid() or val.GetError().Fail():
        result.AppendMessage("novap: could not evaluate '%s'" % command)
        return
    result.AppendMessage(nova_values.safe_render(val.GetValueAsUnsigned(), _Mem(process)))


def __lldb_init_module(debugger, internal_dict):
    debugger.HandleCommand("type summary add -F %s.nova_summary nova_value" % __name__)
    debugger.HandleCommand("command script add -f %s.novap_command novap" % __name__)
