# C-01 — The FFI / raw-address NO-TAG list (2026-09-18)

**Deliverable for prerequisite P3** of `C01_COMPILER_PRODUCER_AUDIT.md`'s "TWO PREREQUISITES
DISCOVERED DURING WIRING". The compiler agent implements the exclusion; this document derives it.

**Scope.** Producer row 1 ("a statically-`int` argument to an `any`/`val`/unresolved parameter is
tagged") is correct for *values*. It is catastrophic for *addresses*. This document names every
parameter position where tagging must be suppressed, and — more importantly — states the RULE,
because the dangerous set is **not closed**: every user `extern fn` declaration creates new
`any` parameter positions that no in-tree list can enumerate.

⚠ Runtime-side status: `nova_runtime.c` now exports `nova_rt_tag_int` (P1) and the `_itag`
container variants (P2), both marked `C-01-P1` / `C-01-P2`. `NOVA_TAGS_ACTIVE` is still `0`.

---

## 1. The rule (apply this; the tables are its worked-out consequences)

> **Never tag a value whose static NOVA type is `int` but whose runtime meaning is a machine
> address, a raw byte payload destined for foreign memory, or a foreign handle.**

Tagging is only ever correct for a value that is *arithmetically an integer*. The exposure is
therefore the set of places where NOVA's type system says `int` and the machine says "pointer".
Three mechanisms create that set, and all three are load-bearing:

| # | Mechanism | Where | Why it is an `int` |
|---|---|---|---|
| M1 | `@opaque` extern-fn **return** | `nova_compiler.nova:20812-20813` — `if contains(st.ti_opaque_types, erv): ext_ret_t = nt_int()` | Deliberate: an opaque FFI handle has no NOVA type, so it is given the neutral one. The source's own comment already calls it "a RAW POINTER wearing a plain `int` type". |
| M2 | Built-ins that **return `nt_int()` but produce `(int64_t)(uintptr_t)malloc(...)`** | the TLS family — see §3 | Not deliberate. A first-party built-in with the same defect as M1, reachable with **no user FFI at all**. |
| M3 | An ordinary `int` value used as a **raw byte payload** | `ptr_write`'s second parameter is `nt_any()` | The value really is an integer — but it is written into memory a foreign library reads, so it must arrive untagged. |

M3 is the one that makes this urgent rather than theoretical. `ptr_write(p, 42)` is ordinary,
`unsafe`-gated but entirely legal NOVA; `42` is statically `int`; the parameter is `nt_any()`.
A naive row-1 implementation tags it and writes **85** where the program asked for 42. No
`@opaque` type, no exotic pattern, no container involved — just the documented rule applied
correctly to an argument that is not a value.

---

## 2. Tier A — the DEFINITIVE must-never-tag parameter list

Every row verified by reading the implementation in `nova_runtime.c` (line numbers are
post-P1/P2), not by name. The registrations are at `nova_compiler.nova:17807-17845`.

### A.1 — the unsafe-memory family (24 built-ins)

| Built-in | Runtime symbol | `any` params to EXCLUDE | Evidence in the runtime |
|---|---|---|---|
| `ptr_read` | `nova_rt_ptr_read` | **0** | `return *(int64_t*)(uintptr_t)ptr_val;` — unguarded deref |
| `ptr_write` | `nova_rt_ptr_write` | **0 AND 1** | `*(int64_t*)(uintptr_t)ptr_val = value;` — 0 is the address, **1 is the raw payload** (see M3) |
| `ptr_read_u8`, `ptr_read_i8`, `ptr_read_u16`, `ptr_read_i16`, `ptr_read_u32`, `ptr_read_i32`, `ptr_read_u64`, `ptr_read_f32`, `ptr_read_f64` (9) | `nova_rt_ptr_read_*` | **0** | `memcpy(&v, (void*)(uintptr_t)p, N)` |
| `ptr_write_u8`, `ptr_write_u16`, `ptr_write_u32`, `ptr_write_u64`, `ptr_write_f32`, `ptr_write_f64` (6) | `nova_rt_ptr_write_*` | **0** (param 1 is `nt_int()`/`nt_float()` — already concrete, never a widen point) | `memcpy((void*)(uintptr_t)p, &x, N)` |
| `ptr_add` | `nova_rt_ptr_add` | **0** | `return ptr_val + offset;` — tagging gives `2p+1+off`, and the result is fed straight back to a `ptr_*` |
| `ptr_diff` | `nova_rt_ptr_diff` | **0 AND 1** | `return a - b;` — both operands are addresses |
| `memcpy_unsafe` | `nova_rt_memcpy_unsafe` | **0 AND 1** | `memcpy((void*)(uintptr_t)dst, (const void*)(uintptr_t)src, n)` |
| `memset_unsafe` | `nova_rt_memset_unsafe` | **0** | `memset((void*)(uintptr_t)dst, (int)val, n)` |
| `free_raw` | `nova_rt_free_raw` | **0** | `free((void*)(uintptr_t)ptr_val);` — ⛔ **tagging here is a WILD FREE**, the single worst outcome on this page |
| `str_from_cstr` | `nova_rt_str_from_cstr` | **0** | `strlen((const char*)(uintptr_t)cstr_handle)` — wild read. ⚠ **Not in `_is_unsafe_builtin`** (`nova_compiler.nova:18421`) despite being exactly as unsafe as the rest; a pre-existing gap, noted not fixed |
| `is_null` | `nova_rt_is_null` | **0** | `if (ptr == 0) return 1;` — `tag(0) == 1`, so a tagged null reports **not null**. Silently inverts every null check |

**24 built-ins; 30 distinct parameter positions** (six of them take two).

The task brief named six (`ptr_write`, `ptr_read`, `ptr_add`, `ptr_diff`, `memcpy_unsafe`,
`free_raw`). The additions this derivation found are: the **15 typed-width variants**,
`memset_unsafe`, `str_from_cstr`, `is_null`, and — the one most likely to be missed —
**`ptr_write`'s second parameter**, which is a *value*, not an address, and so does not look
like it belongs on an address exclusion list at all.

### A.2 — beyond the unsafe family: raw-pointer handles typed `int` (M2)

This is the extension the brief asked for, and it is not a hypothetical.

| Built-in | `any` params to EXCLUDE | Evidence |
|---|---|---|
| `tls_send_bytes` (`nt_fn([nt_any(), nt_any()], nt_int())`, `:17029`) | **0 AND 1** | `NovaTlsConn* c = (NovaTlsConn*)(uintptr_t)handle;` + `NovaBytes* b = (NovaBytes*)(uintptr_t)bytes_handle;` — **only `!c`/`!b` null checks, no `nova_mem_find_tag`** |
| `tls_recv_bytes` (`nt_fn([nt_any()], nt_any())`, `:17030`) | **0** | same unguarded cast |
| `tls_upgrade` (`nt_fn([nt_any(), nt_string(), nt_int()], nt_any())`, `:17031`) | **0** | param 0 is a socket **fd** (its own comment: "wrap an ALREADY-CONNECTED socket fd"); `tag(fd)` is a different, live fd |

**Why these are reachable with no user FFI and no container.** The rest of the TLS family is
uniformly `nt_int()`-typed, and its constructors return a raw heap pointer:

- `nova_rt_tls_connect` — Schannel path ends `NovaTlsConn* c = calloc(...); ... return (int64_t)(uintptr_t)c;`
- `nova_rt_tls_connect` — OpenSSL path ends `NovaTls* C = calloc(...); ... return (int64_t)(uintptr_t)C;`
- `nova_rt_tls_accept` — same shape on both backends

and all of them are registered **`-> nt_int()`** (`nova_compiler.nova:17893-17899`). So:

```nova
let conn = tls_connect(host, 443)   // conn : int   <-- a calloc'd pointer, statically `int`
tls_send_bytes(conn, payload)       // param 0 is nt_any()  -> ROW 1 TAGS IT -> wild deref
```

That is producer row 1 doing exactly what the audit specifies, on first-party built-ins, with no
`@opaque` declaration anywhere. **This is the M1 hazard the migration plan located in user FFI,
already present inside the runtime's own API surface.**

---

## 3. Tier B — the producers that MAKE the exclusion necessary

An exclusion list is a downstream patch. These are the upstream sources of "an address wearing
an `int`". Recorded so Stage 3 (the real `ptr` type) knows its actual scope:

| Producer | Typed | Actually returns | Guard today |
|---|---|---|---|
| `extern fn ... -> <@opaque type>` | `nt_int()` (`:20812`) | foreign handle | lint **W1004**, warning-only, direct-assignment case only |
| `tls_connect`, `tls_connect_insecure`, `tls_connect_alpn`, `tls_accept`, `tls_listen`, `tls_listen_alpn` | `nt_int()` (`:17893-17899`) | `(int64_t)(uintptr_t)calloc(...)` | **none** |
| an integer literal or computed offset used as an address | `nt_int()` | whatever the programmer meant | `unsafe` block only |

| `node_connect`, `node_listen`, `node_accept`, `remote_spawn` (added 2026-12-12, gap 2 M2 §8.8; missed by the first pass) | `nt_int()` | a raw OS socket | **Tier A.3**: `nova_rt_remote_accept/send/recv/close/spawn` param 0 on `ir_tag_addr_param_unsafe` |

Since gap 2 M2 §8.8 (`ir_seed_builtin_int_returns`), every builtin registered `nt_int()` produces a
**statically int** value with the gate on, so this table is no longer hypothetical: any of them that
returns a handle, and reaches an `any` parameter the runtime reads raw, needs a row here. Found by
`distributed_channel_test` (the server printed `server received: 0`); the other int-typed socket
producers (`tcp_*`, `udp_bind`, `http_listen`, `file_open`, `proc_open`, `io_poll_create`) feed only
`nt_int()` parameters, checked by registration.

**Verified NOT to be producers** (checked, so the next pass does not re-derive them): every other
handle family returns `nt_any()`, so its handles are never statically `int` and row 1 cannot reach
them — `mmap_open`, `offheap_create`, `atomic_new`, `arena_create`/`arena_alloc`, `bytes_create`,
`tarray_new`, `fiber_create`, `weak_create`, `remote_connect`/`remote_listen`, `alloc_raw`,
`ptr_add`, `cstr_of`, `null_ptr` (`nova_compiler.nova:16610-17808`). `ptr_diff` returns
`nt_int()` but that is a genuine byte *count*, and every consumer of it takes `nt_int()`.

⚠ These families are nonetheless **unguarded on the consumer side** — `nova_rt_mmap_len/byte/close`,
`nova_rt_offheap_*`, `nova_rt_atomic_get/set/add/cas`, `nova_rt_arena_alloc/reset/free/used`, and
`nova_rt_bytes_len` all cast their `any` handle straight to a struct pointer behind nothing but a
null check (`nova_rt_arena_free` then calls `free(a)`). They are safe from C-01 **only** because no
statically-`int` value can currently reach them. That is a property of today's type registrations,
not a defence. If any of those constructors is ever retyped to `nt_int()`, it joins Tier A.2 the
same day. (`nova_rt_bytes_get`/`bytes_set` *do* validate via `nova_mem_find_tag`; `nova_rt_bytes_len`
does not — the bytes family is internally inconsistent, independent of C-01.)

---

## 4. ⛔ The unbounded case: `extern fn` parameters

`nova_compiler.nova:20796-20807`:

```
if ptype != "" and ptype != "any"
    ... push(ext_param_types, ti_ann_to_type_g(st, pt_eff, {}))
else
    push(ext_param_types, nt_any())        // <-- unannotated extern param => any
```

**Every unannotated parameter of every user `extern fn` is an `any` widen point.** A NOVA `int`
passed to a C function through such a parameter would be tagged and the C side would receive
`2n+1`. No list in this repository can enumerate those — they are declared in user code.

Therefore the exclusion must be implemented as **two things, not one**:

1. a name/position table for Tier A (§2), mirroring the shape of the existing
   `ir_builtin_raw_float_safe`; and
2. **a blanket rule: never tag an argument to a call whose callee is in `st.ti_extern_fns`**
   (`nova_compiler.nova:20823` populates it). An `@opaque`-annotated extern param is already
   `nt_int()` and safe, but the unannotated ones are not, and only the blanket rule covers them.

Note the pleasing symmetry with the existing float precedent: the float-boxing pass needed the
exclusion `not starts_with(value, "nova_rt_")` and shipped a real corruption when it was missing
(documented inline at `nova_compiler.nova:~23517-23529`). This is the same kind of condition, for
the same kind of reason.

---

## 5. ⛔ Corollary found while proving P2 — container EGRESS is still open

Not an exclusion, but it lands on the same code and must be settled before the gate flips.

The container store paths are tag-safe (proven at `nova_rt_list_append_itag` in the runtime). The
**read** path is not consistent with them:

`nova_rt_list_get` and `nova_dict_get_or` return their element through `nova_rt_unbox_elem`, which
Stage-1/S2-RT made **decode** a tagged value (`if (NOVA_TAGS_ACTIVE && (handle & 1)) return
nova_tag_decode(handle);` — runtime audit findings #8/#9). So a tagged int stored in a container
comes back out **raw** into an `any`-typed register:

```nova
let xs: list<any> = []
xs.push(5)            // stores tag(5) = 11
let y = xs[0]         // unbox_elem decodes -> y holds RAW 5, but y is typed `any`
print(y + 1)          // nova_rt_add(5, tag(1)): sees (5 & 1) == 1, decodes 5 -> 2. WRONG.
```

This is the "half-tagged world" the migration plan's own correction block warns about, reproduced
*inside* a single fully-correct producer implementation. Two candidate resolutions:

- **(i) `nova_rt_unbox_elem` should not decode.** This is consistent with that function's own
  documented rationale, which already keeps a FLOAT **boxed** on egress "so the element preserves
  its float type through the `any` value slot" while unboxing a bool to raw 0/1. By that logic a
  tagged int should stay tagged. Note `nova_rt_unbox` (the *numeric* consumer entry point — `to_f64`,
  `to_f32`, `format_one`'s `x`/`o`/`b` specs, `list_get_f`) is a different function and its decode
  is correct; only `_elem` sits on the container-egress boundary.
- **(ii) the compiler re-tags after every container read** — more emission sites, more to miss.

(i) is one line, but it reverses a landed, audited decision and its ~16 call sites must be
re-derived before it is taken. **Deliberately not changed by this pass** — flagged, with the repro.

---

## 6. How this list was derived (method, and what it does not cover)

1. Extracted **every** builtin registration with `nt_any()` in a *parameter* position from
   `nova_compiler.nova` mechanically — **277** of them — rather than starting from the six names
   in the brief.
2. For each candidate family, read the **implementation** in `nova_runtime.c` and applied one
   test: *does it cast the parameter to a pointer and use it without `nova_mem_find_tag` (or an
   equivalent validating accessor)?* That is the decisive property; the name is not.
3. Separately enumerated every builtin matching `*_connect|open|create|new|accept|listen|alloc|init`
   that returns **`nt_int()`**, to find the M2 producers — this is what surfaced the TLS family,
   which no prior document names.
4. Read the `@opaque` extern typing path (`:20790-20823`) end-to-end for both the return and the
   parameter direction; the parameter direction is what surfaced §4.
5. Cross-checked against the existing `_is_unsafe_builtin` list (`:18421`, 24 names) — which turns
   out to *exclude* `str_from_cstr` and `is_null`, both of which belong on this page.

**Known limits, stated plainly:**

- The extraction regex in step 1 is single-line and stops at the first `]`, so a registration whose
  parameter list nests brackets *before* its `nt_any()` (e.g. `nt_fn([nt_list(nt_int()), nt_any()])`)
  could have been missed. The `ptr_*`/unsafe family and the TLS family were additionally read
  directly, so Tier A is not resting on the regex; a missed row would be in the tail, not the core.
- §4 identifies extern-call arguments as a widen point from the **type registration**. The compiler
  agent must confirm that extern calls actually route through row 1's call-arg path before relying
  on the blanket rule to be sufficient — if they take a different path, that path needs its own
  exclusion and this document has not audited it.
- This list covers **parameters**. Tagging a *return value* is a separate question, and Tier B is
  where it bites: an `@opaque` or `tls_connect` result flowing into an `any` slot is tagged by
  rows 6 (`slot_store`) and 11-15 (containers), not by row 1. **Those rows need the same exclusion,
  keyed on the value's producer rather than on the callee** — which is strictly harder, and is the
  strongest argument yet that Stage 3 (a real `ptr` type) must land before Stage 2's container
  sub-stage, exactly as the migration plan already orders it.
