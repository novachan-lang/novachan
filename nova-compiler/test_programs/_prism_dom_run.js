// Headless verifier for PRISM's DOM backend.
//
// Implements just enough of the DOM for prism_dom_host's six ops, records what the wasm module
// builds, and serialises the result to HTML so it can be compared against an expected shape (and,
// later, against prism_render_html's output for the SAME tree -- if those two ever disagree, a
// server-rendered page and a client-rendered one disagree, which is a hydration bug).
//
// No browser and no jsdom: the six ops are small enough to model exactly, and a fake DOM makes
// this runnable as an ordinary CI gate.
//
// Like _wasm_exec_run.js and prism_dom_host.js, this REFUSES to fabricate imports -- an
// unimplemented function must fail loudly, never silently return 0.
const fs = require("fs");

class FakeNode {
  constructor(type, name) { this.nodeType = type; this.name = name; this.children = []; this.attrs = {}; this.text = ""; this.listeners = []; }
  appendChild(c) {
    // A DocumentFragment MOVES its children and itself disappears -- this is the behaviour
    // prism_dom_emit's `each` depends on for "no wrapper element".
    if (c.nodeType === 11) { for (const k of c.children) this.children.push(k); c.children = []; }
    else this.children.push(c);
    return c;
  }
  setAttribute(k, v) { this.attrs[k] = v; }
  replaceChildren(c) { this.children = []; this.appendChild(c); }
  addEventListener(e, fn) { this.listeners.push(e); }
}

function serialize(n) {
  if (n.nodeType === 3) return n.text;
  const a = Object.keys(n.attrs).map((k) => ` ${k}="${n.attrs[k]}"`).join("");
  const kids = n.children.map(serialize).join("");
  const ev = n.listeners.length ? ` [on:${n.listeners.join(",")}]` : "";
  return `<${n.name}${a}${ev}>${kids}</${n.name}>`;
}

const root = new FakeNode(1, "div");
root.attrs.id = "app";
global.document = {
  createElement: (t) => new FakeNode(1, t),
  createTextNode: (t) => { const n = new FakeNode(3, "#text"); n.text = t; return n; },
  createDocumentFragment: () => new FakeNode(11, "#fragment"),
  getElementById: (id) => (id === "app" ? root : null),
};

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

const env = {
  prism_dom_create(t) { const tag = readCStr(t); if (tag === "#fragment") return keep(document.createDocumentFragment()); if (!/^[a-zA-Z][a-zA-Z0-9-]*$/.test(tag)) return 0n; return keep(document.createElement(tag)); },
  prism_dom_text(t) { return keep(document.createTextNode(readCStr(t))); },
  prism_dom_attr(h, k, v) { const n = get(h); if (!n || n.nodeType !== 1) return 0n; n.setAttribute(readCStr(k), readCStr(v)); return 1n; },
  prism_dom_append(p, c) { const a = get(p), b = get(c); if (!a || !b) return 0n; a.appendChild(b); return 1n; },
  prism_dom_replace_children(i, c) { const r = document.getElementById(readCStr(i)), b = get(c); if (!r || !b) return 0n; r.replaceChildren(b); return 1n; },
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
