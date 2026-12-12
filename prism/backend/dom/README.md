# prism/backend/dom — the web backend

**Live.** `prism_dom_emit` renders the closed 22-primitive vocabulary into REAL DOM nodes in a
browser, verified end to end: NOVA → wasm32 → live DOM, with click events wired back into NOVA.

Proven equal to the server-side renderer. For the same `PrismNode` tree, `prism_dom_emit` and
`prism/render/prism_render_html` produce **identical** markup (byte-for-byte after normalising
attribute order). That is the hydration-consistency property: a server-rendered page and a
client-rendered one cannot disagree, because both mappings are mirrored deliberately rather than
re-derived. If you change one, change the other.

| Module | Status | Purpose |
|---|---|---|
| `prism_dom_emit.nova` | ✅ **all 22 primitives** | Vocabulary → real DOM elements (never a `div role="button"` shim — a real `<button>`), plus `prism_dom_mount_embed` for §17's escape hatch |
| `prism_dom_host.js` | ✅ | Thin host shim — the ONLY JS in the whole project. **15 ops.** |
| `prism_dom_patch.nova` | ✅ | The incremental update path — tracked tree + keyed reconciliation (keyed rows keep their element; fixed and gated 2026-12-12, see below) |
| `prism_dom_a11y.nova` | ✅ | `aria-describedby` wiring, modal focus management, live-region announcement |
| ~~`prism_dom_csp.nova`~~ | ✅ **not needed** | `forge/forge_csp.nova` already existed; the real gap was that `csp_strict()` omitted `'wasm-unsafe-eval'`, so a browser refused to instantiate the module at all. Fixed there as `csp_strict_wasm()` rather than duplicated here. |

## Two properties worth knowing

**No escaping, by construction.** `prism_render_html` must call `prism_html_escape_text` on every
piece of user text because it builds markup strings — a missed call there is an injection. This
backend never builds markup: text reaches the document only through `prism_dom_text`, which the host
implements with `document.createTextNode`, an API that cannot produce an element no matter what bytes
it receives. The injection class is *structurally absent* rather than defended against, so
forgetting to escape is not possible.

**The host refuses to fabricate imports.** An earlier browser runtime wrapped its import table in a
`Proxy` that answered any unmodelled import with `() => 0n`. That is the most expensive failure mode
on this project: a missing `nova_rt_*` becomes an `--allow-undefined` import, the stub returns 0, and
the program computes a WRONG ANSWER with no link error and no failing test (it once made `i % 2`
evaluate to 0). `prism_dom_host.js` checks the module's imports against its declared surface *before*
instantiating and throws a named error listing anything unexpected.

## Verifying it

`nova-compiler/test_programs/_prism_dom_run.js` implements just enough of the DOM for all fifteen ops,
records what the module builds, and serialises the result — so the backend is testable as an ordinary
CI gate with no browser and no jsdom.

`nova-compiler/test_programs/_prism_dom_style_gate.sh <compiler>` is the runnable gate (POSIX). It builds
one program that links `prism_dom_emit`, `prism_dom_patch` and `prism_render_html` **together**, mounts a
styled card, patches it, and requires the resulting DOM to equal `prism_render_html`'s markup for the
same final tree (attribute order normalised).

⚠️ **Correction, 2026-12-12.** The "proven equal" and ✅ claims above were made from per-module compile
checks plus first-render comparisons. Running the gate above found three things they had missed:

- `emit`, `patch` and `a11y` could not be linked into one program: each declared the same host
  `extern`s (one `nova_ffi_*` wrapper per declaration, one flat namespace → redefinition), and `emit`
  and `render_html` both defined `_wrap`. Now `prism_dom_emit` is the single owner of the shared host
  ops (`prism_dom_op_*`) and its helper is `_prism_de_wrap`.
- Under wasm32 every **boolean attr read back as true** (`flexible: false`, `checked: false`, …), so a
  fixed-size gap rendered as a flexible one and the DOM disagreed with the server render. Root cause is
  in the runtime (see PRISM_STATUS MD.4); `prism_node_attr_bool` now reads bools in a way that is
  correct on both targets.
- The presentation channel (`prism_node_style`) was not painted by either renderer. It now is, as
  `prism-<channel>-<value>` classes, and `prism_dom_patch` updates the class when only the style
  changed — style attrs are never copied onto the element as attributes.

## ✅ The blocker that made this possible

The DOM backend was initially dead in the browser: `type_name()` returned the generic `"struct"`
for anything the compiler could not fold statically, so `prism_node_new` rejected every child and
no node WITH children could be constructed. Root cause was not a value bug — dumping raw object
headers out of wasm memory showed a "broken" and a "good" struct byte-identical. **Under wasm no
program init ran at all:** the whole prologue lived in `@main`, and the wasm link (`--no-entry`,
exporting only `nova_user_main`) never calls it, so the struct-name registry was empty. Fixed in
the compiler (`ad980f52`) by factoring the prologue into `@nova_prog_init()` and having
`nova_user_main` self-initialise. `prism_node_new` is strict again on every target.

## Building a servable app

`nova-compiler/test_programs/_prism_build_web.ps1 <app.nova> [handler,names] [palette]` (Windows) or
`_prism_build_web.sh <compiler> <app.nova> [handler,names] [palette]` (Linux/macOS) emits
`web_<app>/` with the wasm, the host, an EXTERNAL `boot.js`, and an `index.html` carrying its own
strict CSP. Both also write `prism.css` (the theme for `<palette>`, light + dark, from
`style/prism_stylesheet`) and link it; `_prism_build_web_gate.sh` checks all of that for the `.sh`.
The `.ps1` stylesheet step (MD.15) was written on a host without PowerShell and has NOT been run yet. The bootstrap is external on purpose: an inline `<script>` would need
`'unsafe-inline'`, and the page enforcing its own policy means a future edit that inlines anything
breaks visibly instead of quietly weakening the CSP.

⛔ **An event handler MUST carry `@export`.** Ordinary NOVA functions are emitted `internal` so
LLVM can inline them (worth 1.69x→1.00x elsewhere), and an internal symbol cannot be exported at
all — so `prism_dom_on(h, "click", "my_handler")` finds nothing and fails silently at dispatch.
Every handler name must also be passed to the build script so wasm-ld exports it.

⛔ **Module-level state does not survive under wasm.** A module singleton is baked in `@nova_main`,
reached via `main_dispatch` from `@main`, which the wasm entry never calls. Use the host's
persistent cell (`extern fn nova_state_get() / nova_state_set(v)`). Separately, assigning to a
*scalar* module `let` silently does nothing on every target — it is an inlined constant, and the
missing compile error is the defect.

## Correction (2026-12-12): keyed reconciliation did not exist until MD.10

The table above long claimed "keyed reconciliation"; in fact children were matched by position
only, and a change to any `each` list failed. An `each` mounts as a `#fragment` whose rows dissolve
into the enclosing element, but the patcher used the (empty, detached) fragment as their parent, so
replaces and removes targeted the wrong node and new rows vanished. Nothing caught it because the
patch path had only ever been compile-checked.

Now (PRISM_STATUS MD.10) the reconciler works on each node's DOM *footprint* (its real parent and
the node after it), so fragments patch in place among their siblings; and a list whose children are
all keyed is matched BY KEY: surviving rows keep their element and are moved, gone keys are removed,
new keys are mounted, and nothing moves when the order did not change. Gate:
`nova-compiler/test_programs/_prism_dom_patch_gate.sh` (wasm mount + patch of keyed reorder/insert/
remove, text, bool attr off, entry value, kind change, unkeyed grow/shrink, gap flexible to fixed;
DOM must equal `render_html`, and the surviving keyed rows must keep their element handles).

MD.11 (same day): form leaves no longer lose focus on re-render. Leaves are still mounted opaque,
but a text `entry` whose change is confined to `value`/`prompt`, and a `flag` whose change is
confined to `state`/`label` (plus style classes), are patched on the live element. The host mirrors
`value` and `checked` into the element's properties (only when they differ, so echoing the typed
value keeps the caret). A textarea, a `kind` or `on_input` change, or any other attr still rebuilds.
The patch gate asserts both controls keep their element.

MD.12 (same day): a label's text and a text-only `press`'s caption ("Save" -> "Saving") change in
place through a 15th host op, `prism_dom_set_own_text`, which refuses an element that has element
children. A button with a visual composition (children) still rebuilds.

MD.13 (same day): a `range` slider whose bounds or value change is patched in place (min/max/step
before value, since a browser clamps value against the bounds in force).

MD.14 (same day): a `pick` dropdown whose selection moves is patched in place. `prism_dom_patch`
mounts a pick through `prism_dom_emit_pick_tracked`, the same builder `_emit_pick` uses, which also
returns one handle per `<option>`; the host mirrors `selected` into the option's property. A changed
option list still rebuilds.

MD.16 (same day): the patch module was rewritten to the NOVA coding bar (one table of what each leaf
kind may change in place, field access, `?`, comprehensions). It also fixed the ROOT: an opaque root
that changed beyond an in-place patch, or a root `each`, used to be "patched" against its own handle
as if that were its parent, so the DOM did not change. Both are now re-mounted at the mount point
(`_prism_dom_patch_gate.sh` checks the opaque-root case).

