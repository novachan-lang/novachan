### 8.87 Imported modules are checked by default; a recursive function's sentinel return is joined (Phase 2 item 2.1 for std/lib, 2026-12-21)

**Found by** the "Feeds and limits" of §8.82 and §8.85: an imported module's bodies were inferred
only with `NOVA_CHECK_IMPORTS=1`, so std/lib/forge/prism code was never type-checked and got no
checker types. Turning the check on found, in BOTH tag modes:
- a wrong-behaviour compiler bug: a module's built-in Result/Option patterns were never marked
  built-in (the checker's `pat.num = 1`, which only an inferred body gets), so codegen fell back to
  `ir_is_builtin_sum_ctor`, which consults the program-wide variant table. When ANY imported module
  declared a variant named `Err` (or Ok/Some/None), `Err(e) =>` in another module that never imported
  it compared against the user variant and the match panicked ("unmatched match: no arm matched the
  value Err(not an integer)");
- a wrong-output library bug: `std/dsp/fir` multiplied by the builtin *function* `pi` (`pi * x`), so
  `fir_lowpass_coeffs(5, 0.25)` printed `[-0.0, 1.09e-14, 1.00000000000001, ...]` instead of
  `[0, 0.1945, 0.611, 0.1945, 0]`;
- while trying to also hand the modules' checker kinds to the IR, a wrong-output checker bug that
  exists in entry files too (the whole suite found it through std/typesystem/type_hm): a recursive
  function returning a sentinel string or a list, whose recursive result is compared with the
  sentinel (`if r == "FAIL"`) before its returns are joined, was typed `-> string`; the IR then read
  the list with the string reader (`r[0]` gave `""`).

**Cause.** (1) `ti_infer_program_named` registered an imported module's exported signatures (as
declared) and never inferred its bodies; the opt-in `ti_check_imported_bodies` post-pass ran them
inside the importer's state, which its own comment called an audit tool: it re-wrote bare-name
tables codegen reads, did not see a module's top-level `let`s or private types, checked transitive
imports through a hand-written signature mirror, and disabled the parse cache. (2) `ti_ret_join_bind`
returned at once when the return variable was already bound: the comparison with `"FAIL"` had bound
it to string through the recursive call's result, so the list returns were never joined with it and
the function was not marked heterogeneous.

**Fix.**
1. *Each module is checked once, in a state of its own* (`ti_check_module`, `ti_infer_program_mod`).
   A module is inferred exactly as an entry file is: its own imports first (recursively), module
   variables and top-level code, private functions and types, its own solve and bounds check.
   `TiState.ti_mod_cache` (resolved path -> 1) is shared by every file of the compile, so a diamond
   import is checked once and an import cycle is not re-entered. Nothing a module binds can reach the
   importer's scope or its name-keyed tables. The old post-pass and its transitive mirror
   (`_ic_register_module`) are gone (-250 lines). `NOVA_CHECK_IMPORTS=0` turns the module check off.
2. *Errors* name the module's own file and line under `note: error in imported module '<alias>'
   (<path>):`; a nested module's errors pass through each importer unchanged, so every error is
   reported once. A module's warnings stay with `nova check` on the module.
3. *Parse cache shared again*: the checker's only in-place change (the built-in sum-pattern mark) is
   read by codegen the same way for modules as for the entry file, so the C-21 cache is no longer
   disabled while checking. Codegen of every module now sees the marks (the panic above is gone).
4. *A module is checked against the contract its importers see.* Importers register a module's
   functions as declared (unannotated parameters `any`, type parameters instantiated per call), so
   nothing checks what another file passes. In a module's own state an unannotated parameter is
   therefore `any`, and so is a type parameter, instead of a variable the body's own uses narrow
   (std/data/yamlemit's `_ye_flow(value)` dispatches on `type_of` and its dict branch made `value` a
   dict that its list callers contradict; prism_secret's `fn <T> sec_eq` pinned T to string).
5. *Return join when the return variable is already bound* (`ti_ret_join_bind`; the join itself
   moved into `ti_ret_join`): the binding is joined with the collected returns as one more return;
   when the join is `any` the function is heterogeneous, and the binding's class (`ti_chain_root_var`:
   the return variable and every recursive result unified with it) is rebound to `any`.
6. *Checker rules the library code reached* (each also wrong for an entry file):
   - a written `any` parameter is `nt_any()` (it was a fresh variable that the body's first use
     pinned: `fn h(x: any)` reading `char_at(x, 0)` under `type_of(x) == "string"` became
     string-only and a caller passing a list was E1001; imports' and externs' `any` were already any);
   - `unsafe nova_rt_x(...)` with no such name in scope is a dynamic runtime call (the IR emits a
     call to that symbol by name; forge's `path_within`, `os_random`, `tls_*` use it);
   - `dict_keys` / `dict_values` / `dict_items` (the IR's spellings of keys/values/items) are in the
     checker's builtin table;
   - `sort_by`'s key may be any kind (nova_rt_sort_by orders int, float and string keys; the checker
     required an int, so forge_natsort's `sort_by(xs, (s) => natkey(s))` was E1001).

**Not taken: modules' checker kinds in the IR.** Seeding them (`ir_hm_seed` for every checked
module, keyed by file) was built and measured, and is not in this commit. It cut runtime-dispatched
calls in the 30 largest importing test programs by only 0.9% (3,584 -> 3,553: module parameters are
dynamic by fix 4), and it was wrong four times before it was safe enough to doubt: yamlemit's list
read as a dict (`[null, null, null]`, _kat_bool_codecs), prism_secret's int secret compared with
strcmp (segfault, _kat_prism_secret), and _type_hm_test / _type_infer_test, which fix 5 repairs only
in part (a local compared with a literal is still narrowed by `==`, the §8.85 "0 as null" class).
The module check stays; the IR keeps typing the entry file only, as in §8.82.

**Library errors found and fixed** (census: a stub `import <m>` + `nova check` for every module of a
CI-like home, 1,807 std + 1,263 lib/forge/prism; then `nova check` of all 4,604 test programs; then
the prism KATs).
- 115 x E1000 "assigned but never read" in 66 std files, prism_inspect, prism_obs and the test
  fixture `datetime.nova`: removed the dead binding (a `let d = push(...)` keeps the call); two that
  left an empty `if` were restructured (grammar_cnf, grid_astar); five reassigned-only variables
  removed with their writes (diff_myers, lz77_lazy, regression, linkedlist, adaptive_huffman); two
  cascades (quadtree w/h, mqtt_connect proto_level).
- std/dsp/fir `pi` -> `pi()` (the wrong-output bug above); std/graph/cycledetect `slice` (the string
  builtin) -> `list_slice` on its stack; std/data/bencode `bnc_encode(v: any)`, std/encoding/plist
  `_plist_collect(objs, v: any)`, forge_graphql `_gql_apply_selections(..., value: any)` (genuinely
  dynamic, they dispatch on `type_of`; this also makes `nova check` of the module itself pass);
  prism_app_console locals `ws`/`text` renamed (a local may not shadow a function, and forge exports
  `ws` and `text`); prism_caps `prism_cap_check` returns with `return` (a tail `if/else` of `ok`/`err`
  is reported as an unused Result -- a checker false positive in entry files too, not fixed here).
  commitment, inspect, influxdb, similarity and forge were fixed by the checker rules in 6.
- Canonical `<repo>/std` and `nova-compiler/std` kept identical for every edited file.
- Not fixed, listed as dead: forge/_zorm_probe_mod.nova and _zorm_probe_main.nova (a 2026-08 probe
  pair that imports only itself; `pool: chan` vs `channel()` is E1001). No test or list names them.

**Decisions made.** (1) Importers see a module's functions as declared, and the module is checked
against that same contract (fix 4). Giving importers the module's inferred schemes instead was
built and measured: it rejected 57 suite programs, each a library function whose body narrows a
parameter its callers use dynamically (and `let app = forge.app()`, a local shadowing a function).
(2) Module warnings are not printed by importers. (3) Unused-variable errors were fixed in the
libraries, not relaxed for imported code. (4) `any` parameters are dynamic in the checker: it only
removes false errors, and the IR already treats a written `any` as polymorphic. (5) Modules' kinds
stay out of the IR (above). (6) No new error codes.

**Evidence.**
- Golden `c01_imports_golden` (15 checks; fixtures `_c01_imports_enum_mod`, `_c01_imports_parse_mod`):
  built-in Result arms in a module beside another module's `Err` variant, the owner module's own
  variant, split/index/kv/string-position code in a module, an `any` parameter called with a string
  and a list, an unannotated dynamic parameter called with a dict and a list, the recursive sentinel
  function in the entry file, fir taps. Old build (base source, tags on and off, -O0/-O2): panics
  after check 1 (and prints `[2, ""]` for the sentinel function). New build: 15/15,
  attempted=15 expected=15, tags on, tags off and NOVA_NO_FULLRC=1, clang -O0 and -O2.
- Fixpoint: `RECONVERGED on 3217f16de7eaabd2` (tags on).
- Census: every module of the home checks clean (except the dead probe pair); all 4,604 test programs
  have the base build's check outcome (4,449 pass, 154 fail in both: negative tests and pre-existing)
  except `showcase.nova`, which now compiles (dict_keys).
- POSIX full suite (tags on, normal memory mode, this compiler, fresh worktree of the commit):
  `=== POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576) ===`. (The intermediate build that seeded
  modules' kinds into the IR failed _type_hm_test and _type_infer_test there; see "Not taken".)
- c01 goldens (88, tags on / off / on + NO_FULLRC): 258 of 264 pass, attempted == expected in all;
  the others are c01_hot_call_golden (needs the suite's plugins) and c01_typed_index_golden
  ("dict index missing: got=null want=0", fails identically on the base build: §8.83's null).
- Sweeps (quick tier, attempted == expected): `--grep` for programs importing an edited module, a
  `_c01_` fixture, prism_ui_[a-c], forge_orm or std/collections/[a-b] (274): tags on SAMEOUT 227,
  SKIP 46, FIXED 1 (the golden); gate off SAME 258, FAILSAME 15, OFF-CHANGED 1 (the golden: the old
  build panics). ORM/SQLite grep with sqlite linked (188): tags on SAMEOUT 185, SKIP 2, FIXED 1;
  gate off SAME 185, FAILSAME 2, OFF-CHANGED 1 (the golden). Prism KATs (run_kat_dir.py, tags off):
  134/134 in both memory modes (the first run, with modules' kinds in the IR, found prism_secret's
  segfault and four prism modules' errors). check_builtin_kinds: PASS.
- Runtime-dispatched calls (the §8.82 census): the 30 largest importing test programs 3,584 before
  and after; the compiler's own IR 3,626 before and after (same source compiled by both builds).

**Effect on speed, memory and safety.** Library code is type-checked like user code: one panic class
and one wrong-output library bug found and fixed, and every std/lib/forge/prism module now passes the
checker. The return join removes a wrong-output class in entry files (a sentinel-or-list recursive
function). No runtime or IR change for modules. Compile time is the price of inferring every imported
module once per compile. The self-compile imports nothing: 14.8 s base, 14.6 s new (user, same
source). A program importing forge and 8 more modules (demo_frameworks_v2_test) 1.04-1.09 s ->
1.51-1.57 s user (+45%); _kat_orm_spec 1.10-1.12 -> 1.26-1.32 s (+17%); _kat_prism_ui_profile
0.18-0.22 -> 0.20-0.23 s (3 interleaved runs each, shared 4-core host).

**Feeds and limits later phases.**
- Modules' checker kinds in the IR (the 2.1 payoff for std/lib) need first: `==` with a literal not to
  narrow an unresolved operand (the "0 as null" rule §8.85 left for the owner, here with strings),
  the `any` escape to make the receiving parameter dynamic, and importers to see inferred schemes with
  the libraries' dynamic functions annotated `any` (57 suite programs to fix). Measured gain while
  module parameters are dynamic: 0.9% of dynamic dispatches.
- Checker false positive kept: a tail `if/else` whose branches are `ok(..)`/`err(..)` is reported as
  an unused Result (prism_caps worked around with `return`).
- Compile cost: a per-module check cache across compiles (keyed by the module's source hash and the
  compiler) would remove it.
