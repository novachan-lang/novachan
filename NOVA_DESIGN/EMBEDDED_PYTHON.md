# Embedded CPython and zero-copy arrays (roadmap B.3, B.4)

Status 2026-12-29: the runtime half is in `nova_runtime.c` (section "Embedded CPython", beside the
OpenCL loader). The compiler half (`import py "mod"` syntax) is not started; its lowering target is
fixed below. Tests: correctness rows `py_missing`, `py_embed`, `py_zero_copy`, `py_view_guard`,
`py_gil_carriers`.

## Loading

- libpython is opened at the first `nova_rt_py_*` call with `dlopen(RTLD_NOW | RTLD_GLOBAL)`
  (Windows: `LoadLibrary`), exactly as `nova_gpu_init` opens OpenCL. NOVA needs no Python headers
  and no libpython when it is built, and a program that never calls a Python builtin never touches
  Python. `RTLD_GLOBAL` is required: extension modules such as numpy's are not linked against
  libpython and find `Py*` in the global namespace.
- Search order: `$NOVA_PYTHON_LIB` (a path or a soname), then `libpython3.14.so.1.0` down to
  `libpython3.11.so.1.0`, the unversioned `.so` names, then the free-threaded `3.14t`/`3.13t`
  builds. macOS: the `.dylib` names, then the Homebrew and python.org framework paths. Windows:
  `python314.dll` ... `python311.dll`, then the `t` builds. No subprocess is started to ask a
  `python3` where its library is.
- The version comes from `Py_GetVersion()`; anything below 3.11 is refused with a message. The
  roadmap asks for 3.12+; 3.11 is accepted because its stable ABI already has everything used
  (tested here on 3.11, 3.12 and 3.13).
- Missing or unusable library: every builtin returns `Err("nova: Python not found: set
  NOVA_PYTHON_LIB=/path/to/libpython3.X.so (CPython 3.11 or newer)")` (or the precise reason),
  and `nova_rt_py_available()` is 0. On wasm the shim's `dlopen` returns NULL, so the same Err
  comes back; nothing traps.

## ABI

Every function used is in the stable ABI (abi3) of 3.11, resolved by name; the data symbols
(`_Py_NoneStruct`, `_Py_TrueStruct`, `PyLong_Type`, ..., `PyExc_BufferError`, `PyExc_TypeError`)
too. Type tests use `PyObject_IsInstance` against those type objects, never `Py_TYPE` or flag
macros, so the object header layout is never read. Reference counting goes through the
`Py_IncRef`/`Py_DecRef` functions, which are correct on free-threaded builds where the macros
differ. Version-dependent pieces:

| What | 3.11 | 3.12+ |
|---|---|---|
| Extra data in `nova.Buffer` objects | `basicsize = 16 + sizeof(data)` (3.11 has no free-threaded build, so the header is 16 bytes) | negative `basicsize` and `PyObject_GetTypeData` (PEP 697): no header size assumed (the free-threaded header is 32 bytes) |
| `sys._is_gil_enabled` | absent: reported as GIL on | 3.13+: read once at start |
| `PyErr_Fetch` | used | deprecated in 3.12 but still in the stable ABI; switch to `PyErr_GetRaisedException` when 3.11 is dropped |

## GIL and threads

- `Py_InitializeEx(0)` runs once (no signal handlers); carriers racing to the first call wait on
  an atomic state word. The initialising thread then gives the GIL back (`PyEval_SaveThread`).
- Each builtin takes the GIL with `PyGILState_Ensure` for exactly one call or conversion and
  releases it before returning, so no GIL is ever held across a NOVA yield or fiber switch.
- Each carrier keeps one Python thread state for its whole life (an outer `PyGILState_Ensure`
  that is never released, followed by `PyEval_SaveThread`), so later calls only take and drop the
  GIL instead of creating and destroying a thread state per call.
- A carrier blocked waiting for the GIL blocks that carrier (not the others). Long Python calls
  should run in `spawn`ed tasks; moving them to the blocking-offload pool is a follow-up.
- Free-threaded CPython (PEP 703): detected from `sys.abiflags` containing `t` and from
  `sys._is_gil_enabled()`; `nova_rt_py_info()` reports both. The Ensure/Release calls are kept:
  on such a build they attach and detach the thread state, which the C API still requires, and
  cost no global lock. NOVA adds no lock of its own around Python calls. Not tested here (no
  free-threaded build on this machine).
- Python may drop its last reference to a `nova.Buffer` on any thread holding the GIL, including
  threads NOVA did not start. The NOVA count it held is then queued and released by the next
  Python builtin on a NOVA carrier after it has released the GIL; NOVA counts are never touched
  from a foreign thread.
- `Py_Finalize` is never called.

## Values at the boundary

| NOVA | Python | back to NOVA |
|---|---|---|
| int (raw or tagged) | `int` | int; an `int` beyond 64 bits is an Err |
| float (box) | `float` | float (also any `float` subclass such as `numpy.float64`) |
| bool | `bool` | bool |
| the null box | `None` | null |
| string (UTF-8) | `str` | string |
| bytes | `bytes` | bytes (`bytearray` converts to bytes, copied) |
| list (kinds 0/1/2) | `list` | list (`tuple` converts to list) |
| dict | `dict` | dict |
| typed array | `list` of numbers (a copy; use `py_view` for sharing) | |
| `py.Object` handle | the object itself | — |
| — | anything else (`numpy.int64` converts to int through `__index__`) | a `py.Object` handle |

NOVA's `null` literal compiles to the int 0, so it reaches Python as `0`, not `None`; only the
null box (`json_decode`'s null) is `None`. A NOVA float passed to a typed-`float` extern parameter
arrives raw; every `any` path boxes it, which is what the conversions read.

**Handles.** A Python object held by NOVA is a hashed 2-slot struct `{type hash, PyObject*}` of the
runtime-registered type `py.Object` (the hash is DJB2 of a name no NOVA struct can have). Its L10
drop function does `Py_DecRef` under the GIL, so the Python object lives exactly as long as the
NOVA value. `nova_rt_py_release` gives it back early (idempotent). Deep copy (spawn arguments,
channel sends) shares the handle instead of copying the pointer, which would release it twice.

**Errors.** Python exceptions come back as `Err("TypeName: message")` of a Result, e.g.
`Err("ValueError: math domain error")`: the same path as the runtime's other recoverable foreign
failures (`parse_int_safe`, file and socket builtins). Nothing panics, except the buffer guards
below, which stop a program that would otherwise corrupt memory.

## Builtins (all take and return int64; Result unless noted)

| Builtin | Does |
|---|---|
| `nova_rt_py_available() -> int` | 1 when a CPython 3.11+ library loads and initialises |
| `nova_rt_py_init() -> Result<int>` | Ok(3XX), e.g. 313 |
| `nova_rt_py_info() -> string` | `CPython 3.13.18 lib=libpython3.13.so.1.0 free-threaded=no gil=yes`, or the load error |
| `nova_rt_py_import(name)` | Ok(py.Object module) |
| `nova_rt_py_getattr(obj, name)` | Ok(py.Object) |
| `nova_rt_py_call(fn, args: list?, kwargs: dict?)` | Ok(py.Object result), not converted, so it can be called on |
| `nova_rt_py_call_method(obj, name, args?, kwargs?)` | Ok(converted result) |
| `nova_rt_py_invoke(module, "a.b.c", args?, kwargs?)` | import, walk the dotted path, call (or read when args is null), convert |
| `nova_rt_py_from(value)` / `nova_rt_py_to(obj)` | explicit conversions |
| `nova_rt_py_str(obj) -> string` | `str(obj)` |
| `nova_rt_py_release(obj) -> int` | give the reference back now |
| `nova_rt_py_view(x)` / `nova_rt_py_view_tensor(t)` | B.4 export (below) |
| `nova_rt_py_buffer(obj)` / `nova_rt_py_from_dlpack(obj)` | B.4 import (below) |
| `nova_rt_py_is_borrowed(array) -> int`, `nova_rt_py_pins() -> int` | B.4 introspection |

## Zero-copy arrays (B.4)

**NOVA to Python.** `nova_rt_py_view(x)` returns a `nova.Buffer` (a type made at run time with
`PyType_FromSpec`) that implements `bf_getbuffer`/`bf_releasebuffer` (PEP 3118) and
`__dlpack__`/`__dlpack_device__`. So `memoryview(b)`, `numpy.asarray(b)`, `numpy.frombuffer(b)`,
`numpy.from_dlpack(b)` and `torch.from_dlpack(b)` all read and write NOVA memory in place. Shared
as they are:

| NOVA value | format / DLPack dtype |
|---|---|
| typed array `i8 u8 i16 u16 i32 u32 i64 u64 f32 f64` | `b B h H i I q Q f d` / int, uint, float of that width |
| bytes | `B` / uint8 |
| list of raw doubles (kind 2: a float list built by `push`) | `d` / float64 |
| list of raw ints (kind 1 under the tag gate; with tags off, a kind-0 list whose elements are all plain ints) | `q` / int64 |
| tensor (`nova_rt_py_view_tensor`) | `d`, N-d with the tensor's shape, C order |

A list literal of floats (`[1.0, 2.0]`) holds boxes and cannot be shared: `py_view` says so and
suggests a typed array. Each export gets its own shape/strides block, so a list that changes
length between two exports gives each view the right shape. DLPack exports the legacy
unversioned `"dltensor"` capsule, which every consumer accepts; the deleter releases the export.

**Pins.** While any view of a NOVA list, typed array or bytes is alive, the value is pinned:
- growing it (`push`, `bytes_append`, any `nova_back_grow`, `tarray_push`, `list_free_local`) or
  changing a list's representation (a deopt rewrites raw doubles as box pointers in place) stops
  the program with `nova: cannot grow this list or bytes: its memory is shared with Python ...`,
  as Python raises `BufferError` for a resize of an exported `bytearray`;
- `xs[i] = v` with a value of the list's element type is stored in place (normally an index store
  deopts a kind-2 list); any other store reaches the deopt and stops as above.
The pin set is an open-addressed hash set keyed by address; `g_npy_guard_n` counts entries, so
every hook is one relaxed load in a program that never shares memory with Python. Each
`nova.Buffer` also holds a NOVA count on the value, released when Python frees it. An arena value
cannot be exported (the arena would free it at scope exit).

**Python to NOVA.** `nova_rt_py_buffer(obj)` asks for a writable C-contiguous buffer first: the
result is a NOVA typed array whose data IS the Python memory (writes show on both sides), pinned
so it cannot grow, and its death releases the `Py_buffer` instead of freeing the memory.
Read-only or strided buffers are copied (`nova_rt_py_is_borrowed` returns 0). Formats `d f q l i
h b B H I L Q ? c`, with the native `@ = <` prefixes; anything else is an Err. N-d arrays arrive
flattened in C order. `nova_rt_py_from_dlpack(obj)` does the same through `obj.__dlpack__()` for
CPU, C-contiguous tensors (any rank, flattened), renaming the capsule `"used_dltensor"` and
calling the producer's deleter when the NOVA array dies.

## Compiler hand-off: `import py "mod"`

Syntax: `import py "numpy" as np` (alias optional; default the last dotted component). Lowering:

- `np.a.b(x, y, k=v)` (a call on a dotted path rooted at a py import) ->
  `nova_rt_py_invoke("numpy", "a.b", [x, y], {"k": v})`, typed `Result<any, string>`; `?`,
  `match` and `unwrap` work on it unchanged. No keyword arguments: pass null (`i64 0`).
- `np.a.b` read without a call -> `nova_rt_py_invoke("numpy", "a.b", null, null)`.
- A call whose result is used as an object (`np.array(xs).sum()`): the inner call lowers to
  `nova_rt_py_call(nova_rt_py_getattr(module, "array"), [xs], null)` to keep the handle, and the
  final call to `nova_rt_py_call_method(h, "sum", [], null)`. A simple rule: every link of a
  chain but the last keeps the handle (`py_getattr`/`py_call`), the last converts
  (`py_call_method`, or `py_to`).
- Declarations to emit: `declare i64 @nova_rt_py_invoke(i64, i64, i64, i64) nounwind`,
  `@nova_rt_py_call(i64, i64, i64)`, `@nova_rt_py_call_method(i64, i64, i64, i64)`,
  `@nova_rt_py_getattr(i64, i64)`, `@nova_rt_py_import(i64)`, `@nova_rt_py_to(i64)`,
  `@nova_rt_py_from(i64)`, `@nova_rt_py_view(i64)`, all `nounwind` only (they call into Python,
  allocate and may run arbitrary code: never `readonly`/`readnone`). They are absent from the
  emitter today, so `check_wasm_symbols.py` and `check_ir_attrs.py` do not see them yet; once
  declared, they link on wasm (Err "Python not found") with no new stub.
- Arguments: the list literal's elements go in uniform form (floats boxed), as for any `any`
  list. Keyword arguments as a dict literal with string keys.
- Types: results are `any` (a NOVA value or a `py.Object`). A later step can type known modules
  from stub files (`.pyi`).

## Open items

- Free-threaded CPython is implemented but untested here.
- The blocking-offload pool for long Python calls (today they block their carrier).
- Python calling NOVA (B.6) and NOVA callbacks passed to Python.
- Tensor from a Python buffer with its shape (today: a flat typed array).
- `u64` elements above 2^63 convert to negative Python ints, as NOVA reads them.
