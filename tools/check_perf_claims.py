#!/usr/bin/env python3
"""check_perf_claims.py: every performance or safety-comparison claim in the docs cites CI.

Roadmap item 7.5 (Phase 7, "honest numbers"). Gate: this script finds no performance claim in the
docs without a CI source. Exit 0 when every claim is cited, 1 (listing file:line) otherwise.

    python3 tools/check_perf_claims.py            # check the whole scope
    python3 tools/check_perf_claims.py FILE...    # check only these files (same rules)
    python3 tools/check_perf_claims.py --list     # print the files in scope and how each is treated

Scope (paths from the repo root)
--------------------------------
README.md, NOVA_COMMANDS.md, docs/ (all .md and .html), site/*.html,
nova-compiler/README*, nova-compiler/docs/ (all .md and .html), std/README*, forge/README*,
prism/README*, and NOVA_DESIGN/*.md (top level only; research/ and the benchmark folders are
working material, not docs). CLAUDE.md is not in scope: it is the agents' instruction file, not a
user-facing doc, and its "Fast ... 50-100x faster than Python" is the owner's stated requirement
(a target), left as the owner wrote it.

NOVA_DESIGN holds the current plan and state next to many older design notes and study reports:

  * A dated report, one whose file name carries its date (YYYY_MM_DD or YYYY-MM-DD, for example
    NOVA_VS_LANGUAGES_STUDY_2026_12_12.md), is exempt. It is a record of what was measured or
    believed on that date, and its name is its source; rewriting it would falsify history.
  * A file whose first 10 lines carry the header `<!-- perf-claims: historical -->` is an older
    design note or plan that the roadmap has replaced. Its general claims are exempt, but the three
    claims roadmap 7.5 names are still checked there, so they cannot survive anywhere: "0.98x C"
    (any factor 0.98x), "50-100x" / "50 to 100x", "safer than Rust", "Rust-level safety", and
    "same safety" in a paragraph that, or whose previous paragraph, mentions Rust (checked on the
    joined paragraph, so a phrase broken over two lines is found).
  * Every other NOVA_DESIGN file (ROADMAP.md, EXECUTION_STATE.md, the index, the as-built
    architecture, ...) presents current status and is checked in full.

What counts as a claim
----------------------
A claim is a statement that compares speed, memory or safety against another language or
runtime, or that gives a speed-up / slow-down factor. Matched per line after HTML tags are removed,
case-insensitively except the language names, which must be capitalised ("match c" in NOVA code
or "go to" is not a language). One finding is reported per line. LANG is one of C, C++, Rust, Go, Python, CPython, PyPy, Java, JavaScript,
JS, Node, Zig, Swift, Erlang, Elixir, Haskell, Julia, Mojo, clang, gcc, cuBLAS, NumPy.

  1. a factor next to a language:      "0.98x C", "1.04× C", "~8x C gap", "within 2x of Go",
                                        "1.2x of Rust", "1x C speed"
  2. a factor with a direction:        "50x faster", "150x slower", "2.21× faster",
                                        "38x quicker" (a bare "2x" or "4x4" is not a claim)
  3. a percentage with a direction:    "21% slower", "4% faster", "within 5% of C"
  4. a comparative against a language: "faster than C", "slower than Go", "safer than Rust",
                                        "leaner than Java"
  5. an equality with a language:      "as fast as C", "as safe as Rust", "matches C", "beats Go",
                                        "outperforms Rust", "on par with C", "close to C" (goal forms
                                        "beat C", "beating C" are not matched: a plan's
                                        heading "Beat Go on spawn" states a goal)
  6. a comparison frame:              "| NOVA vs. C |", "Python 3 vs. C", "overhead vs C -O2",
                                        only in a table line or next to a speed word
                                        (performance, speed, benchmark, faster, slower,
                                        overhead, throughput, latency); a table header like
                                        this makes the whole table a claim
  7. language-level speed or safety:   "C-level", "C speed", "near-C", "C-parity",
                                        "Rust-level safety", "same safety as Rust"

Plain descriptions are not claims: "compiles through LLVM", "native code", "vs C comparison"
(a script name), "2x (1 byte becomes 2 chars)", a version or a size.

What counts as a CI source
--------------------------
The claim's paragraph (for Markdown: the run of non-blank lines around it, so a table or a list
is one paragraph; for HTML: the same line, because each element of these pages sits on one line)
must reference a GitHub Actions run (HTML is read as its visible text plus the content, title, alt
and aria-label attributes, so a <meta name="description"> is checked too):

  * a URL containing `actions/runs/<id>` (or `actions/runs/<id>/job/<id>`), or
  * the words `CI run <id>` / `run <id>` with the run's numeric id (8 digits or more), as in
    "CI run 49476000924".

A dated report (see above) is its own source. Nothing else is: a local measurement, a commit hash
or "measured" without a run id does not count.

Targets are not claims
----------------------
A goal is allowed when the line says it is one, with any of these explicit markers on the same
line:

  * `<!-- perf-target -->` (Markdown/HTML; invisible when rendered) or `perf-target` in a comment,
  * the words `target:`, `targets:`, `goal:` or `gate:` (any case; `**Gate:**` counts),
  * `<!-- perf-quote -->`, for a line that quotes a claim in order to discuss or reject it (for
    example roadmap item 7.5 itself, which names the claims to remove).

Python 3 standard library only.
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HISTORICAL_HEADER = "<!-- perf-claims: historical -->"
DATED_NAME = re.compile(r"\d{4}[-_]\d{2}[-_]\d{2}")

LANG = (r"(?-i:C\+\+|C#|C|Rust|Go|Golang|Python|CPython|PyPy|Java|JavaScript|JS|Node(?:\.js)?|Zig|"
        r"Swift|Erlang|Elixir|Haskell|Julia|Mojo|clang|gcc|cuBLAS|NumPy)")
# A language name must stand alone: "C" not followed by a letter, "+" or "#" unless it is C++/C#.
L = r"(?<![\w.+#-])" + LANG + r"(?![\w+#])"
NUM = r"~?\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?"
X = r"\s?(?:x|×)"
DIRECTION = r"(?:faster|slower|quicker|leaner|smaller|bigger|larger|less memory|more memory)"

CLAIM_PATTERNS = [
    ("factor vs language", re.compile(
        NUM + X + r"\s*(?:of\s+|vs\.?\s+|versus\s+|the\s+speed\s+of\s+)?" + L, re.I)),
    ("factor with direction", re.compile(r"(?<![\w.])" + NUM + X + r"\s+" + DIRECTION, re.I)),
    ("percentage with direction", re.compile(
        r"(?<![\w.])" + NUM + r"\s?%\s+(?:faster|slower|quicker|of\s+" + L + r")", re.I)),
    ("comparative vs language", re.compile(
        r"\b(?:faster|slower|quicker|safer|leaner|lighter)\s+than\s+" + L, re.I)),
    ("equality with language", re.compile(
        r"\b(?:as\s+(?:fast|safe|quick|lean)\s+as|beats|outperforms|"
        r"on\s+par\s+with|close\s+to)\s+" + L + r"(?!['’]s)", re.I)),
    # "matches C" only about speed: "matches C", "matches C/Rust benchmarks", "matching C loop
    # performance"; not "matches Python/Rust/Go on byte equality" or "matching Rust's naming".
    ("equality with language", re.compile(
        r"\bmatch(?:es|ing)\s+" + L + r"(?:\s*/\s*" + L + r")*(?!['’]s)"
        r"(?=\s*(?:loop\s+)?(?:speed|performance|perf|benchmarks?|throughput|$|[.,;|]))", re.I)),
    # A table or sentence framed as a comparison: "| NOVA vs. C |", "Python 3 vs. C",
    # "Max overhead vs C -O2", "NOVA's speed relative to Go".
    ("comparison against language", re.compile(
        r"\b(?:NOVA|Forge|Prism)\b[^|\n]{0,20}?\s(?:vs\.?|versus|compared\s+(?:to|with)|"
        r"relative\s+to)\s+" + L + r"|\b(?:overhead|slowdown|speedup)\s+(?:vs\.?|versus|over|"
        r"relative\s+to)\s+" + L + r"|" + L + r"(?:\s+\d+)?\s+(?:vs\.?|versus)\s+" + L, re.I)),
    ("language-level speed or safety", re.compile(
        r"(?<![\w.+#-])(?:C|Rust)[- ](?:level|speed|parity)\b|\bnear[- ]C\b|"
        r"\bsame\s+(?:memory\s+)?safety(?:\s+guarantees?)?\s+(?:as|of)\s+" + L + r"|\bspeed\s+of\s+C\b(?![\w+#])", re.I)),
]

# The three claims roadmap 7.5 names; checked even in historical files.
NAMED = re.compile(
    r"0[.,]98\s?(?:x|×)|\bsafer\s+than\s+Rust\b|"
    r"\bRust[- ]level\s+safety\b|\b50\s*(?:x|×)?\s*(?:-|–|to)\s*100\s?(?:x|×)",
    re.I)

# "same safety" counts as the named claim when its paragraph talks about Rust (a heading such as
# "Can we beat Rust?" followed by "Different model, same safety" is the claim the roadmap names).
SAME_SAFETY = re.compile(r"\bsame\s+(?:memory\s+)?safety\b", re.I)
RUST = re.compile(r"(?<![\w])Rust\b")

SOURCE = re.compile(r"actions/runs/\d{8,}|\b(?:CI\s+)?run\s+#?\d{8,}\b", re.I)
OPT_OUT = re.compile(r"perf-target|perf-quote|\b(?:targets?|goals?|gates?)\s*\*{0,2}\s*:", re.I)
TAG = re.compile(r"<[^>]*>")
ENTITY = re.compile(r"&(?:nbsp|times|ndash|mdash|amp|lt|gt|#\d+);")
ENTITIES = {"&nbsp;": " ", "&times;": "×", "&ndash;": "–", "&mdash;": "—", "&amp;": "&",
            "&lt;": "<", "&gt;": ">"}


def scope_files():
    """Yield repo-relative paths in scope, sorted."""
    out = []

    def add(rel):
        if os.path.isfile(os.path.join(ROOT, rel)):
            out.append(rel)

    for name in ("README.md", "NOVA_COMMANDS.md"):
        add(name)
    for top in ("docs", os.path.join("nova-compiler", "docs")):
        base = os.path.join(ROOT, top)
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                if f.endswith((".md", ".html")):
                    out.append(os.path.relpath(os.path.join(dirpath, f), ROOT))
    for top in ("site",):
        base = os.path.join(ROOT, top)
        if os.path.isdir(base):
            for f in os.listdir(base):
                if f.endswith(".html"):
                    add(os.path.join(top, f))
    for top in ("nova-compiler", "std", "forge", "prism"):
        base = os.path.join(ROOT, top)
        if os.path.isdir(base):
            for f in os.listdir(base):
                if f.upper().startswith("README"):
                    add(os.path.join(top, f))
    base = os.path.join(ROOT, "NOVA_DESIGN")
    if os.path.isdir(base):
        for f in os.listdir(base):
            if f.endswith(".md"):
                add(os.path.join("NOVA_DESIGN", f))
    return sorted(set(p.replace(os.sep, "/") for p in out))


def classify(rel, lines):
    """'dated', 'historical' or 'full'."""
    if rel.startswith("NOVA_DESIGN/"):
        if DATED_NAME.search(os.path.basename(rel)):
            return "dated"
        if any(HISTORICAL_HEADER in ln for ln in lines[:10]):
            return "historical"
    return "full"


ATTR = re.compile(r"""\b(?:content|title|alt|aria-label)\s*=\s*("[^"]*"|'[^']*')""", re.I)


def plain(line):
    # Visible text plus the attributes people read (meta descriptions, titles, alt text).
    attrs = " ".join(m.group(1)[1:-1] for m in ATTR.finditer(line))
    text = TAG.sub(" ", line) + (" " + attrs if attrs else "")
    return ENTITY.sub(lambda m: ENTITIES.get(m.group(0), " "), text)


def paragraphs(lines, html):
    """Map each line index to (start, end) of its paragraph (end exclusive)."""
    span = [None] * len(lines)
    if html:
        for i in range(len(lines)):
            span[i] = (i, i + 1)
        return span
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            span[i] = (i, i + 1)
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].strip():
            j += 1
        for k in range(i, j):
            span[k] = (i, j)
        i = j
    return span


# Pattern 6 counts only in a table header or row, or next to a word about speed, so a script's
# description ("NOVA vs C comparison") or a feature comparison ("NOVA vs Python iterators") is not
# a claim.
FRAME_CONTEXT = re.compile(r"^\s*\||<t[hd][ >]|\b(?:performance|speed|benchmarks?|faster|slower|"
                           r"overhead|throughput|latency)\b", re.I)


def find_claim(text, mode, raw=""):
    m = NAMED.search(text)
    if m:
        return ("roadmap 7.5 named claim", m.group(0))
    if mode == "historical":
        return None
    for label, pat in CLAIM_PATTERNS:
        m = pat.search(text)
        if m and (label != "comparison against language" or FRAME_CONTEXT.search(raw or text)):
            return (label, m.group(0))
    return None


def check_file(rel):
    path = os.path.join(ROOT, rel)
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    mode = classify(rel, lines)
    if mode == "dated":
        return mode, []
    html = rel.endswith(".html")
    span = paragraphs(lines, html)
    problems = []
    for i, raw in enumerate(lines):
        if OPT_OUT.search(raw):
            continue
        a, b = span[i]
        hit = find_claim(plain(raw), mode, raw)
        if not hit:
            continue
        if any(SOURCE.search(lines[k]) for k in range(a, b)):
            continue
        problems.append((i + 1, hit[0], hit[1].strip(), raw.strip()))
    seen = set(p[0] for p in problems)
    problems.extend(p for p in same_safety_claims(lines, span) if p[0] not in seen)
    problems.sort()
    return mode, problems


def same_safety_claims(lines, span):
    """'same safety' in a paragraph that, or whose previous paragraph, names Rust.

    Checked on the paragraph's joined text, so "the same\nsafety guarantee" is found, and with the
    previous paragraph, so "Can we beat Rust? ..." followed by "Verdict: same safety" is found.
    """
    out = []
    starts = sorted(set(a for a, b in span if b - a >= 1 and lines[a].strip()))
    prev_text = ""
    for a in starts:
        b = span[a][1]
        text = plain(" ".join(lines[a:b]))
        flat = re.sub(r"\s+", " ", text)
        m = SAME_SAFETY.search(flat)
        if m and (RUST.search(flat) or RUST.search(prev_text)):
            # report the line holding the start of the match
            pos, acc, k = m.start(), 0, a
            for k in range(a, b):
                acc += len(re.sub(r"\s+", " ", plain(lines[k]))) + 1
                if acc > pos:
                    break
            cited = any(SOURCE.search(lines[j]) for j in range(a, b))
            if not cited and not OPT_OUT.search(lines[k]):
                out.append((k + 1, "roadmap 7.5 named claim", m.group(0), lines[k].strip()))
        prev_text = flat
    return out


def main(argv):
    listing = "--list" in argv
    files = [a.replace(os.sep, "/") for a in argv if not a.startswith("--")]
    if not files:
        files = scope_files()
    total = 0
    for rel in files:
        mode, problems = check_file(rel)
        if listing:
            print("%-10s %s" % (mode, rel))
        for line_no, label, match, text in problems:
            total += 1
            if len(text) > 160:
                text = text[:157] + "..."
            print("%s:%d: %s %r: %s" % (rel, line_no, label, match, text))
    if total:
        print("\n%d performance claim(s) without a CI source (roadmap 7.5). Cite the CI run "
              "(\"CI run <id>\" or an actions/runs/<id> link) in the same paragraph, reword, or mark "
              "a goal with <!-- perf-target -->. Rules: tools/check_perf_claims.py docstring."
              % total)
        return 1
    print("check_perf_claims: %d files, no uncited performance claim" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
