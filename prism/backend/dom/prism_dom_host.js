// prism_dom_host -- the thin host shim for PRISM's DOM backend.
//
// This is THE ONLY JAVASCRIPT IN THE PROJECT (prism/backend/dom/README.md), so it is deliberately
// small enough to audit in one sitting. It implements exactly six operations. All UI logic --
// which element a primitive maps to, which attributes it carries, how children nest -- lives in
// prism_dom_emit.nova. Nothing here decides anything about the interface; it only executes.
//
// ── ⛔ THIS HOST REFUSES TO FABRICATE IMPORTS ─────────────────────────────────────────────────
// The earlier browser runtime wrapped its import table in
//     new Proxy(dom, { get: (t,k) => k in t ? t[k] : (() => 0n) })
// so ANY function the wasm module imported but the host did not model silently became "return 0".
// That is the single most expensive failure mode on this project: a missing nova_rt_* becomes an
// `--allow-undefined` import, the stub answers 0, and the program computes a WRONG ANSWER with no
// link error, no trap and no failing test. It cost real debugging time when `i % 2` evaluated to 0
// on wasm and Collatz silently halved its step count.
// So: this host declares its surface, checks the module's imports against it BEFORE instantiating,
// and throws a named error listing anything unexpected. A missing runtime function fails loudly at
// startup instead of corrupting output at runtime.
//
// ── MARSHALLING (the sound subset) ────────────────────────────────────────────────────────────
// Strings cross IN as pointers into wasm linear memory: a NOVA fat string handle IS a
// NUL-terminated char* to its own bytes, so no copy or wrapper is involved. DOM nodes cross OUT as
// opaque integer handles into the table below (0 = null). No heterogeneous value ever crosses.

const OPS = [
  "prism_dom_create",
  "prism_dom_text",
  "prism_dom_attr",
  "prism_dom_append",
  "prism_dom_replace_children",
  "prism_dom_on",
];

export async function mountPrism(wasmUrl, { onError } = {}) {
  const nodes = [null];          // handle = index into this table; 0 is null and never allocated
  let inst = null;
  let memU8 = null;

  const refresh = () => {        // wasm memory can grow; a cached view would silently go stale
    const buf = inst.exports.memory.buffer;
    if (!memU8 || memU8.buffer !== buf) memU8 = new Uint8Array(buf);
    return memU8;
  };

  function readCStr(ptr) {
    const m = refresh();
    const off = Number(BigInt(ptr) & 0xFFFFFFFFn);
    if (off === 0) return "";
    let end = off;
    while (end < m.length && m[end] !== 0) end++;
    return new TextDecoder("utf-8").decode(m.subarray(off, end));
  }

  const keep = (node) => { nodes.push(node); return BigInt(nodes.length - 1); };
  const get = (h) => { const i = Number(h); return i > 0 && i < nodes.length ? nodes[i] : null; };

  const env = {
    // "#fragment" is a sentinel, not a tag: prism_dom_emit's `each` needs N siblings with NO
    // wrapper element. A real DocumentFragment is the only thing that delivers that -- appending
    // it moves the children in and the fragment itself vanishes.
    prism_dom_create(tagPtr) {
      const tag = readCStr(tagPtr);
      if (tag === "#fragment") return keep(document.createDocumentFragment());
      if (!/^[a-zA-Z][a-zA-Z0-9-]*$/.test(tag)) return 0n;   // never hand an arbitrary string to createElement
      return keep(document.createElement(tag));
    },
    // createTextNode cannot produce an element regardless of its input, which is why the NOVA side
    // does no escaping: the injection class is structurally absent rather than defended against.
    prism_dom_text(txtPtr) { return keep(document.createTextNode(readCStr(txtPtr))); },
    prism_dom_attr(h, kPtr, vPtr) {
      const n = get(h);
      if (!n || n.nodeType !== 1) return 0n;                  // only elements carry attributes
      n.setAttribute(readCStr(kPtr), readCStr(vPtr));
      return 1n;
    },
    prism_dom_append(ph, ch) {
      const p = get(ph), c = get(ch);
      if (!p || !c) return 0n;
      p.appendChild(c);
      return 1n;
    },
    prism_dom_replace_children(idPtr, ch) {
      const root = document.getElementById(readCStr(idPtr));
      const c = get(ch);
      if (!root || !c) return 0n;
      root.replaceChildren(c);
      return 1n;
    },
    // An event handler is named by its wasm EXPORT NAME, so no function pointer crosses the
    // boundary. The export is resolved at DISPATCH time, not now: the module is still being
    // instantiated when emit runs, and a handler may be exported by a later build.
    prism_dom_on(h, evtPtr, namePtr) {
      const n = get(h);
      if (!n) return 0n;
      const evt = readCStr(evtPtr), name = readCStr(namePtr);
      n.addEventListener(evt, () => {
        const fn = inst.exports[name];
        if (typeof fn !== "function") {
          const e = new Error(`prism_dom_host: '${name}' is not an exported wasm function -- ` +
            `the handler named by this node was not exported at link time (add --export=${name})`);
          if (onError) onError(e); else throw e;
          return;
        }
        fn();
      });
      return 1n;
    },
  };

  const bytes = await (await fetch(wasmUrl)).arrayBuffer();
  const mod = await WebAssembly.compile(bytes);

  // Refuse to fabricate: every import must be one we actually implement.
  const unknown = WebAssembly.Module.imports(mod).filter((i) => !(i.name in env));
  if (unknown.length) {
    throw new Error(
      "prism_dom_host: the wasm module imports functions this host does not implement: " +
      unknown.map((i) => `${i.module}.${i.name}`).join(", ") +
      ". Refusing to stub them -- a stubbed import returns 0 and silently corrupts results. " +
      "If these are nova_rt_* functions, the module was linked WITHOUT the NOVA runtime " +
      "(link nova-compiler/compiler/nova_runtime_wasm.c, not a bare module)."
    );
  }

  const instance = await WebAssembly.instantiate(mod, { env });
  inst = instance;
  refresh();
  instance.exports.nova_user_main();
  return instance;
}
