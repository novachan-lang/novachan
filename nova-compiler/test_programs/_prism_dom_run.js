// Headless verifier for PRISM's DOM backend.
//
// Implements just enough of the DOM for prism_dom_host's fourteen ops, records what the wasm module
// builds, and serialises the result so it can be compared against an expected shape -- and against
// prism_render_html's output for the SAME tree, which is the hydration-consistency check (if those
// two disagree, a server-rendered page and a client-rendered one disagree).
//
// No browser and no jsdom: fourteen ops are small enough to model exactly, and a fake DOM makes
// this runnable as an ordinary CI gate.
//
// Like _wasm_exec_run.js and prism_dom_host.js, this REFUSES to fabricate imports -- an
// unimplemented function must fail loudly, never silently return 0.
//
// Usage: node _prism_dom_run.js <module.wasm> [exportToCallAfterMain ...]
//   Extra arguments name wasm exports to invoke after nova_user_main, which is how an event
//   round-trip is verified headlessly: mount, then fire the handler, then re-serialise.
const fs = require("fs");

function detach(c) {
  const p = c.parentNode;
  if (p) { const i = p.children.indexOf(c); if (i >= 0) p.children.splice(i, 1); c.parentNode = null; }
}
class FakeNode {
  constructor(type, name) {
    this.nodeType = type; this.name = name;
    this.children = []; this.attrs = {}; this.text = "";
    this.listeners = {}; this.parentNode = null;
  }
  appendChild(c) {
    // A DocumentFragment MOVES its children and itself disappears -- the behaviour
    // prism_dom_emit's `each` depends on for "no wrapper element".
    if (c.nodeType === 11) {
      for (const k of c.children) { k.parentNode = this; this.children.push(k); }
      c.children = [];
    } else { detach(c); c.parentNode = this; this.children.push(c); }
    return c;
  }
  insertBefore(c, before) {
    // Like the real DOM: a node already in the tree is MOVED (detached first), and inserting a
    // node before itself is a no-op. The keyed reconciler (prism_dom_patch, MD.10) relies on both.
    if (c === before) return c;
    if (c.nodeType !== 11) detach(c);
    if (before === null) return this.appendChild(c);
    const i = this.children.indexOf(before);
    if (i < 0) return this.appendChild(c);
    if (c.nodeType === 11) {
      const kids = c.children.slice(); c.children = [];
      for (const k of kids) k.parentNode = this;
      this.children.splice(i, 0, ...kids);
    } else { c.parentNode = this; this.children.splice(i, 0, c); }
    return c;
  }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; } return c; }
  replaceChild(nw, old) {
    const i = this.children.indexOf(old);
    if (i < 0) return old;
    if (nw.nodeType === 11) {
      const kids = nw.children.slice(); nw.children = [];
      for (const k of kids) k.parentNode = this;
      this.children.splice(i, 1, ...kids);
    } else { nw.parentNode = this; this.children.splice(i, 1, nw); }
    old.parentNode = null;
    return old;
  }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  replaceChildren(c) { for (const k of this.children) k.parentNode = null; this.children = []; this.appendChild(c); }
  addEventListener(e, fn) { (this.listeners[e] ||= []).push(fn); }
  focus() { doc.activeElement = this; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = v; }
}

function serialize(n) {
  if (n.nodeType === 3) return n.text;
  const a = Object.keys(n.attrs).sort().map((k) => ` ${k}="${n.attrs[k]}"`).join("");
  const kids = n.children.map(serialize).join("");
  const evs = Object.keys(n.listeners);
  const ev = evs.length ? ` [on:${evs.sort().join(",")}]` : "";
  return `<${n.name}${a}${ev}>${kids}</${n.name}>`;
}

const root = new FakeNode(1, "div");
root.attrs.id = "app";
const body = new FakeNode(1, "body");
body.appendChild(root);
const doc = {
  activeElement: null,
  body,
  createElement: (t) => new FakeNode(1, t),
  createTextNode: (t) => { const n = new FakeNode(3, "#text"); n.text = t; return n; },
  createDocumentFragment: () => new FakeNode(11, "#fragment"),
  getElementById: (id) => (id === "app" ? root : null),
};
global.document = doc;

const nodes = [null];
let inst = null, memU8 = null;
const refresh = () => { const b = inst.exports.memory.buffer; if (!memU8 || memU8.buffer !== b) memU8 = new Uint8Array(b); return memU8; };
function readCStr(ptr) {
  const m = refresh(); const off = Number(BigInt(ptr) & 0xFFFFFFFFn);
  if (off === 0) return ""; let e = off; while (e < m.length && m[e] !== 0) e++;
  return Buffer.from(m.subarray(off, e)).toString("utf8");
}
const keep = (n) => { nodes.push(n); return BigInt(nodes.length - 1); };
const get = (h) => { const i = Number(h); return i > 0 && i < nodes.length ? nodes[i] : null; };
const el = (h) => { const n = get(h); return n && n.nodeType === 1 ? n : null; };

const env = {
  prism_dom_create(t) { const tag = readCStr(t); if (tag === "#fragment") return keep(doc.createDocumentFragment()); if (!/^[a-zA-Z][a-zA-Z0-9-]*$/.test(tag)) return 0n; return keep(doc.createElement(tag)); },
  prism_dom_text(t) { return keep(doc.createTextNode(readCStr(t))); },
  prism_dom_set_text(h, t) { const n = get(h); if (!n || n.nodeType !== 3) return 0n; n.textContent = readCStr(t); return 1n; },
  prism_dom_attr(h, k, v) { const n = el(h); if (!n) return 0n; n.setAttribute(readCStr(k), readCStr(v)); return 1n; },
  prism_dom_set_own_text(h, t) { const n = el(h); if (!n || n.children.some((c) => c.nodeType !== 3)) return 0n; const s = readCStr(t); if (n.children.length === 1) n.children[0].text = s; else { for (const c of n.children) c.parentNode = null; n.children = []; if (s !== "") { const tn = new FakeNode(3, "#text"); tn.text = s; tn.parentNode = n; n.children.push(tn); } } return 1n; },
  prism_dom_remove_attr(h, k) { const n = el(h); if (!n) return 0n; n.removeAttribute(readCStr(k)); return 1n; },
  prism_dom_append(p, c) { const a = get(p), b = get(c); if (!a || !b) return 0n; a.appendChild(b); return 1n; },
  prism_dom_insert_before(p, c, bf) { const a = get(p), b = get(c); if (!a || !b) return 0n; a.insertBefore(b, Number(bf) === 0 ? null : get(bf)); return 1n; },
  prism_dom_remove(p, c) { const a = get(p), b = get(c); if (!a || !b || b.parentNode !== a) return 0n; a.removeChild(b); return 1n; },
  prism_dom_replace(p, o, nw) { const a = get(p), b = get(o), c = get(nw); if (!a || !b || !c || b.parentNode !== a) return 0n; a.replaceChild(c, b); return 1n; },
  prism_dom_replace_children(i, c) { const r = doc.getElementById(readCStr(i)), b = get(c); if (!r || !b) return 0n; r.replaceChildren(b); return 1n; },
  prism_dom_focus(h) { const n = el(h); if (!n) return 0n; n.focus(); return doc.activeElement === n ? 1n : 0n; },
  prism_dom_active_element() { const a = doc.activeElement; if (!a || a === doc.body) return 0n; return keep(a); },
  prism_dom_body() { return keep(doc.body); },
  prism_dom_on(h, e, n2) { const n = get(h); if (!n) return 0n; n.addEventListener(readCStr(e), readCStr(n2)); return 1n; },
};

const mod = new WebAssembly.Module(fs.readFileSync(process.argv[2]));
const unknown = WebAssembly.Module.imports(mod).filter((i) => !(i.name in env));
if (unknown.length) { console.log("UNRESOLVED " + unknown.map((i) => i.module + "." + i.name).join(",")); process.exit(1); }
inst = new WebAssembly.Instance(mod, { env });
refresh();
let rc;
try { rc = inst.exports.nova_user_main(); }
catch (e) { console.log("TRAP " + e.message); process.exit(1); }
console.log("RC " + rc);
console.log("DOM " + root.children.map(serialize).join(""));

// Extra args name exports to invoke after the first render -- the headless event round-trip.
for (const name of process.argv.slice(3)) {
  const fn = inst.exports[name];
  if (typeof fn !== "function") { console.log("NOEXPORT " + name); process.exit(1); }
  let r2;
  try { r2 = fn(); }
  catch (e) { console.log("TRAP-" + name + " " + e.message); process.exit(1); }
  console.log("AFTER " + name + " rc=" + r2);
  console.log("DOM " + root.children.map(serialize).join(""));
}
