// prism_dom_host -- the thin host shim for PRISM's DOM backend.
//
// This is THE ONLY JAVASCRIPT IN THE PROJECT (prism/backend/dom/README.md), so it stays small
// enough to audit in one sitting. It implements fifteen operations and decides NOTHING: which
// element a primitive maps to, which attributes it carries, how children nest, what a sandbox
// permits -- all of that lives in NOVA (prism_dom_emit, prism_dom_patch, prism_dom_a11y,
// prism_embed). This file only executes.
//
// ── ⛔ THIS HOST REFUSES TO FABRICATE IMPORTS ─────────────────────────────────────────────────
// The earlier browser runtime wrapped its import table in
//     new Proxy(dom, { get: (t,k) => k in t ? t[k] : (() => 0n) })
// so ANY function the wasm module imported but the host did not model silently became "return 0".
// That is the most expensive failure mode on this project: a missing nova_rt_* becomes an
// `--allow-undefined` import, the stub answers 0, and the program computes a WRONG ANSWER with no
// link error, no trap and no failing test. It once made `i % 2` evaluate to 0 and halved a Collatz
// step count. So this host declares its surface, checks the module's imports against it BEFORE
// instantiating, and throws a named error listing anything unexpected.
//
// ── MARSHALLING (the sound subset) ────────────────────────────────────────────────────────────
// Strings cross IN as pointers into wasm linear memory: a NOVA fat string handle IS a
// NUL-terminated char* to its own bytes (nova_runtime.c's nova_rt_cstr_of is the identity function
// and says so), so no copy or wrapper is involved. DOM nodes cross OUT as opaque integer handles
// into the table below; 0 is null and is never allocated. No heterogeneous value ever crosses.

export async function mountPrism(wasmUrl, { onError } = {}) {
  const nodes = [null];          // handle = index into this table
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
  const el = (h) => { const n = get(h); return n && n.nodeType === 1 ? n : null; };

  const env = {
    // ── create / content ──────────────────────────────────────────────────────────────────────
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
    // Update an existing TEXT node in place -- the minimal edit for a label whose text changed.
    // Guarded to nodeType 3 on purpose: setting textContent on an ELEMENT would delete its
    // children, so a stray call must be a no-op rather than a silent subtree wipe.
    prism_dom_set_text(h, txtPtr) {
      const n = get(h);
      if (!n || n.nodeType !== 3) return 0n;
      n.textContent = readCStr(txtPtr);
      return 1n;
    },

    // Replace the text of an element whose content is ONLY text (a label, a text-only button) --
    // the in-place caption update prism_dom_patch uses so a focused button keeps focus. Refuses an
    // element with element children: textContent would delete them.
    prism_dom_set_own_text(h, txtPtr) {
      const n = el(h);
      if (!n) return 0n;
      for (const c of n.childNodes) if (c.nodeType !== 3) return 0n;
      const t = readCStr(txtPtr);
      if (n.textContent !== t) n.textContent = t;
      return 1n;
    },

    // ── attributes ────────────────────────────────────────────────────────────────────────────
    prism_dom_attr(h, kPtr, vPtr) {
      const n = el(h);
      if (!n) return 0n;
      const k = readCStr(kPtr), v = readCStr(vPtr);
      n.setAttribute(k, v);
      // Once a user has typed or clicked, an <input>'s `value`/`checked` ATTRIBUTE no longer drives
      // what it shows -- the property does. Mirror it, and only when it differs, so echoing the
      // value the user just typed does not move their caret (prism_dom_patch MD.11).
      if (k === "value" && "value" in n && n.value !== v) n.value = v;
      if (k === "checked" && "checked" in n) n.checked = true;
      if (k === "selected" && "selected" in n) n.selected = true;   // an <option>
      return 1n;
    },
    prism_dom_remove_attr(h, kPtr) {
      const n = el(h);
      if (!n) return 0n;
      const k = readCStr(kPtr);
      n.removeAttribute(k);
      if (k === "checked" && "checked" in n) n.checked = false;
      if (k === "selected" && "selected" in n) n.selected = false;
      return 1n;
    },

    // ── structure ─────────────────────────────────────────────────────────────────────────────
    prism_dom_append(ph, ch) {
      const p = get(ph), c = get(ch);
      if (!p || !c) return 0n;
      p.appendChild(c);
      return 1n;
    },
    // before === 0 means "append" -- the standard insertBefore(node, null) behaviour, kept
    // explicit so a caller need not special-case the end of a list.
    prism_dom_insert_before(ph, ch, bh) {
      const p = get(ph), c = get(ch);
      if (!p || !c) return 0n;
      const b = Number(bh) === 0 ? null : get(bh);
      p.insertBefore(c, b);
      return 1n;
    },
    prism_dom_remove(ph, ch) {
      const p = get(ph), c = get(ch);
      if (!p || !c || c.parentNode !== p) return 0n;
      p.removeChild(c);
      return 1n;
    },
    prism_dom_replace(ph, oldh, newh) {
      const p = get(ph), o = get(oldh), n = get(newh);
      if (!p || !o || !n || o.parentNode !== p) return 0n;
      p.replaceChild(n, o);
      return 1n;
    },
    prism_dom_replace_children(idPtr, ch) {
      const root = document.getElementById(readCStr(idPtr));
      const c = get(ch);
      if (!root || !c) return 0n;
      root.replaceChildren(c);
      return 1n;
    },

    // ── focus (prism_dom_a11y) ────────────────────────────────────────────────────────────────
    prism_dom_focus(h) {
      const n = el(h);
      if (!n || typeof n.focus !== "function") return 0n;
      n.focus();
      // Report whether focus actually LANDED. focus() on a non-focusable element is a silent
      // no-op, which is exactly the modal-not-focusable failure prism_dom_a11y guards against --
      // so the honest answer is what the DOM says afterwards, not that the call was made.
      return document.activeElement === n ? 1n : 0n;
    },
    prism_dom_active_element() {
      const a = document.activeElement;
      // body is the resting place for "nothing focused"; report it as 0 so a11y's exit_modal
      // treats it as "nothing to restore" rather than forcing focus onto the body.
      if (!a || a === document.body) return 0n;
      return keep(a);
    },
    prism_dom_body() { return document.body ? keep(document.body) : 0n; },

    // ── events ────────────────────────────────────────────────────────────────────────────────
    // A handler is named by its wasm EXPORT NAME, so no function pointer crosses the boundary.
    // The export is resolved at DISPATCH time, not now: `inst` is still being assigned while the
    // module instantiates and emit runs, and the closure below only reads it when the event
    // actually fires.
    prism_dom_on(h, evtPtr, namePtr) {
      const n = get(h);
      if (!n) return 0n;
      const evt = readCStr(evtPtr), name = readCStr(namePtr);
      n.addEventListener(evt, () => {
        const fn = inst && inst.exports[name];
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
