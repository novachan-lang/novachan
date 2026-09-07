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
| `prism_dom_emit.nova` | ✅ **all 22 primitives** | Vocabulary → real DOM elements (never a `div role="button"` shim — a real `<button>`) |
| `prism_dom_host.js` | ✅ | Thin host shim — the ONLY JS in the whole project. Six ops. |
| `prism_dom_patch.nova` | ⬜ | The incremental update path (consumes M3.4's read-sets) |
| `prism_dom_a11y.nova` | ⬜ | Derived semantics — role/label/state from the widget type, not developer annotation |
| `prism_dom_csp.nova` | ⬜ | CSP / security headers, no inline script (feature #113) |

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

`nova-compiler/test_programs/_prism_dom_run.js` implements just enough of the DOM for the six ops,
records what the module builds, and serialises the result — so the backend is testable as an ordinary
CI gate with no browser and no jsdom.

## ⛔ Known blocker (workaround in place)

Under wasm, a struct that has passed through a `Result` comes back with its type-hash slot lost:
`type_name()` degrades to the generic `"struct"` while the object itself is intact (fields read
perfectly). Every PRISM constructor returns `Result<PrismNode>`, so `prism_node_new`'s child
validation rejected every child and no node with children could be built in a browser.
`prism_node.nova` currently accepts `"struct"` alongside `"PrismNode"` as a deliberate, documented
trade — **revert that once the runtime bug is fixed.** Native is unaffected, and the emitted IR is
identical between targets apart from stack-guard calls, so only execution reveals it.
