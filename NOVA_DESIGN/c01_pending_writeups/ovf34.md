### 8.89 Integer overflow checked by default, `wrapping_*` as the opt-out (Phase 3 item 3.4, 2026-12-21)

**Found by** roadmap Phase 3 item 3.4 and the probe row `2^62 * 2` (NOVA_VS_LANGUAGES_STUDY: "wraps
to INT64_MIN"). A typed int `+`, `-`, `*`, unary `-` or `**` that left the i64 range wrapped
silently: `add(9223372036854775807, 1)` printed `-9223372036854775808`, `3 ** 40` printed
`-6289078614652622815`. `nova_rt_checked_*` existed but only as explicit builtins.

**Cause.** The emitter lowered a typed raw-int `add`/`sub`/`mul`/`neg` (`ire_emit_inst`, `tn == ""`)
to a bare LLVM `add`/`sub`/`mul` and `**` of two ints to `nova_rt_int_pow`, which wraps by design.

**Fix.**
- *Which ops are checked.* Only the program's own operators: binary `+ - *`, unary `-`, `**`, and
  the compound forms `+= -= *= **=`. The lowering (`ir_emit_checked`, `ir_ovf_loc`) records the
  operator's "file:line" (the operator's own line, taken before its operands are lowered) in the
  builder's `ir_ovf_locs` and puts its position + 1 in the IrInst `num`, which no pass reads for
  these ops. `num` 0 means unchecked: the compiler's own arithmetic (range-loop counters, counts,
  `x..=n` limits), `wrapping_*`, and everything under `NOVA_FAIL_OPEN=1` at compile time.
- *The check is one branch.* `ire_emit_int_arith` emits `call @nova.ovf.<op>(a, b, where, opc)`, a
  module-local `alwaysinline` helper (`ire_emit_ovf_defs`, emitted once when used) around
  `llvm.s<op>.with.overflow.i64`: extract value and flag, `br` on the flag to a block that calls the
  `cold` runtime `nova_rt_int_overflow(where, a, b, op)`. `where` is the constant address of the
  location literal's slot (`ptrtoint (ptr @.strp.N to i64)`), so the hot path holds no load; the
  runtime reads the slot only when reporting. x86 code is `add; jo` (seen: `inc; jo` in `deep`).
- *`**`.* `ir_infer_one` sends a checked int `**` to `nova_rt_int_pow_ck(base, exp, where)`
  (exponentiation by squaring with every multiply checked; a square is taken only while exponent
  bits remain, so `2 ** 62` does not trip on an unused square). `int_pow(a, b)` stays the wrapping
  power.
- *Message.* `nova: panic: file.nova:24: integer overflow: 9223372036854775807 + 1`, `... -(-9223372036854775808)`,
  `... 3 ** 40`, through `nova_panic` (contained in a spawned process: `exit_reason` names it).
- *Opt-out.* New builtins `wrapping_add/sub/mul(a, b)` and `wrapping_neg(a)` (registered int,int ->
  int). The call lowers to the same IR op with `num` 0, so a typed int is one plain LLVM op and a
  uniform one takes the runtime path `+` takes; `nova_rt_wrapping_*` (uint64 arithmetic, no UB) back
  them when used as a value or by name. `<<` is not checked: it is a bit operation (as in Rust,
  Swift, Go, Java), defined since CORE_GAP to give 0 past 63, and every hash builds masks with it.
- *`NOVA_FAIL_OPEN=1`.* At compile time no check is emitted (zero cost, the old wrapping code). At
  run time `nova_rt_int_overflow` warns on stderr and the helper returns the wrapped value, the same
  contract as `nova_rt_match_fail` (§8.86).
- *Constant folding.* The three folders compute in the compiler's own ints, which are now checked:
  `ir_const_fold` and `_fold_module_scalar` fold `+ - * neg` only when `_i64_op_fits` says the result
  fits (bounds compared, never computed past), otherwise the op is left to the backend, where a
  checked one stops at run time naming its line (`const OVER = MAX + 1` stops at its line; it used
  to fold to MIN). The const engine (`ce_eval_expr`, `abs`) fails closed with "integer overflow:
  ..." for the same cases (its values are uniform, so it had been folding the wrapped value).
  Found by the sweep: `_fold_module_scalar` stopped the compiler itself on `let NEG_MIN = -MIN`.
- *Range analysis (decision).* No NOVA-level range pass: LLVM's correlated value propagation and
  instcombine treat `with.overflow` as first class and turn it into a plain `add nsw` when operand
  ranges prove it safe, and fold it for constants. Checked on `while i < n: i = i + 1` /
  `while i < len(xs)` / `a * 3 + 7`: at -O2 and -O3 no `jo` or overflow call is left in those loops;
  at -O1 the `len` loop keeps one. Compiler-generated range-loop counters are unchecked by
  construction (they are `num` 0), which is safe for `i < limit <= INT64_MAX`.
- *Sized ints (decision).* `i8..u64` keep their explicit width wrap (LOCK-4 inc3b): their arithmetic
  is defined modulo the width and crypto ports rely on it. Only the default `int` is checked.
- *Programs that relied on wrapping* now say so. The compiler: `type_name_hash` (DJB2, now `<<` and
  `_i64_wrap_add`, same values; the bootstrap compiler has no `wrapping_*`), hex and binary literal
  parsing (`<<`/`|`, so a 64-bit literal like `0xcbf29ce484222325` still parses). std (both copies)
  and forge: FNV-64, xxHash32/64, hash_combine/mix64, classic hashes, CRC-64, SipHash/murmur3_128/
  jsf64/sfc64/lehmer shift masks, splitmix64, xoshiro128/256, wyrand, PCG32, LCGs (sample, dice,
  shuffle, token, gen, tempname, blockpad, procutil, lockfile, filewatch, minhash), BLAKE2b and
  Argon2id adds and `J1*J1`, secure tokens, reservoir, the sketch hashes (count-min, counting and
  scalable bloom, cuckoo, HyperLogLog, distinct count, simhash, quotient filter, top-k), Shamir
  secret share, merkle/commitment, Avro/CBOR/msgpack uint64 reads (`<<`/`|`), skiplist/skipmap/treap
  priorities; forge SHA-512 (all adds), murmur, minhash, count-min, cuckoo, fasthash-style FNV-32,
  webhook validator hash, `_shr64` masks, prism image noise. Every `(1 << (64 - n)) - 1` and
  `(1 << (63 - n)) - 1` mask (n = 1 makes `1 << 63` = INT64_MIN, and `- 1` overflows) became
  `wrapping_sub(1 << ..., 1)`. Most edits were mechanical: an expression `(a * K + b) & MASK` with a
  63/64/32-bit or `mask` mask became `wrapping_add(wrapping_mul(a, K), b) & MASK` (same bits). Tests:
  `_kat_protobuf_audit` and `_kat_avro_audit` build their "would wrap" vector with `wrapping_add`;
  `wasm_stackguard_test`'s `deep` uses `wrapping_add` (see below); `module_neg_const_golden`
  negates MIN with `wrapping_neg`; tags off, `value_model_ptr_golden`'s int64_max row and
  `c01_num_types_golden`'s `math_pow_int(3, 40) == 3 ** 40` expected a typed int to wrap (now
  `wrapping_add`/`wrapping_sub` and the wrapped literal).

**Evidence.** `c01_ovf34_golden.nova` (23 checks: edges that fit at both ends, `3 ** 39` exact,
wrapping_* at the edges, DJB2 and FNV-1a through wrapping ops, a 64-bit hex literal, a counted loop,
and six rows that spawn a process which overflows `+ - * -x ** +=` and check the exit reason names
`c01_ovf34_golden.nova:` and the operands, and one for a local `const` that overflows):
attempted=23 expected=23, 23 PASS with tags on and off, at -O0 and -O2, and with NOVA_NO_FULLRC=1
in both modes. The old build (rc_e102 + rt74, with `wrapping_*` stubbed as plain ops so it
compiles) fails the 7 stop rows: each overflow wraps and the process ends `normal`. Whole POSIX suite (tags on, normal memory) with the overflow check and
before the library edits: 3528 PASS, 48 FAIL, 47 of them overflow stops (the census above) plus
`wasm_stackguard_test`; after the edits all 47 pass (run individually, tags on). Narrow sweep
(`--grep '[a-z0-9_)] \*\* |0x[0-9A-Fa-f]{14,}|[0-9]{18,}'`, 261 programs, attempted == expected):
tags on SAMEOUT 205, FIXED 45, SKIP 6, BOTHWRONG 5 (`_f31_scalar_det` timing; `_kat_yaml_parse_audit`,
`forge_csrf_test`, both pass tags off; the two goldens fixed above), no BROKEN; gate off
OFF-SAMEOUT 217, OFF-CHANGED 39 + EXIT 5. Every OFF-CHANGED/EXIT program was rerun tags off with
the new build in both memory modes: all pass except `c01_typed_index_golden` (1 FAIL tags off,
the same with a build of the starting source, not this change); the differences come from the base
build (rc_e102, older than the starting source, and it cannot compile the `wrapping_*` library
code) and the two goldens fixed above. Fixpoint: `RECONVERGED on acf3f90017355439`. Whole POSIX suite on the final commit with the final compiler:
tags on `3576 PASS, 0 FAIL (of 3576)`, tags off `3576 PASS, 0 FAIL (of 3576)`. check_ir_attrs 0 problems (both modes), check_wasm_symbols PASS
(1474 declarations), check_builtin_kinds PASS.

**Effect on speed, memory and safety.** Nine benchmarks (`nova_vs_languages_bench`, clang -O2,
checked vs `NOVA_FAIL_OPEN=1` build of the same compiler, same output except `generic`, whose last
digits vary from run to run in both builds): instruction counts (callgrind) floatsum2 1.000x,
structs 1.000x; wall time floatsum (untyped) 12.5 s vs 12.3 s, strcat 963 vs 990 ms, chan and
spawn within run-to-run noise on a loaded 4-core host; instruction counts dict 1.000x, strcat
1.000x. **fib(35) costs 1.23x instructions** (wall
41 vs 24 ms best of 5): `fib(n-1) + fib(n-2)` is the whole function, and a checked add is not
associative to LLVM, so it no longer turns the second recursive call into an accumulator loop
(tail-recursion elimination with an accumulator). The same lost transform made
`wasm_stackguard_test`'s `deep(n-1) + 1` truly recursive (100000 frames past the 1 MiB task stack),
so that test uses `wrapping_add`, the form whose loop transform it was testing. This is over the
roadmap's 3% line for recursion-bound integer code and goes to the owner (ROADMAP open decision 4:
"the overflow model if checks cost over 3%"). Options: accept (Rust debug and Swift pay the same);
check only at the end of an add chain; or `@wrapping` per function. Memory: one 2-instruction
alwaysinline helper per op per module, one string per distinct operator line. Safety: no wrong
number from a typed int overflow; the runtime functions use `__builtin_*_overflow` (portable
fallback for others) and uint64 arithmetic, no signed overflow in C.

**Feeds and limits later phases.**
- An overflowing result that is never used is removed by `ir_die` before the check (the ops stay
  "pure"), so `let _ = a * b` does not stop. Marking them side-effecting would block other passes.
- Uniform (`any`) ints keep their semantics (tagged ints overflow into a box at 2^62; beyond i64
  `nova_rt_add` still wraps); sized widths wrap at their width; `<<` and `int_pow` wrap.
- At -O1 CVP removed fewer checks (the `i + 1` under `i < len(xs)` kept its `jo`); -O2 removed it.
- Other repo programs that silently wrap without a test that runs them are not found by the suite;
  the KATs found 47. `bench/programs` were not re-run separately (their checks are small sums).
