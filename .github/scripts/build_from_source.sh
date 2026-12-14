#!/usr/bin/env bash
# Rebuild ./nova (in nova-compiler/compiler) from the CURRENT nova_compiler.nova, starting from the
# seed-built ./nova. Usage: build_from_source.sh "<link flags>".
#
# Why: the full suites used to run every test with the compiler built straight from the checked-in
# seed, so they tested the seed's behaviour, not the branch's. A language change (C01 §8.58: a bool
# prints `true`) then failed on CI only after the seeds were regenerated, and a change that broke a
# test passed CI until then. Two passes (seed -> gen1 -> gen2) so the binary that runs the tests is
# the one the current source builds of itself, as shipped. The fixpoint itself is proved by the
# reconverge job; this step only builds. The compiler is built in the default memory mode whatever
# the job's NOVA_NO_FULLRC says (that setting is for the programs under test).
set -euo pipefail
LINK="$1"
cd nova-compiler/compiler
export NOVA_NO_CACHE=1
for gen in 1 2; do
  env -u NOVA_NO_FULLRC ./nova nova_compiler.nova "gen$gen.ll" > "gen$gen.log" 2>&1 \
    || { tail -40 "gen$gen.log"; echo "::error title=source build::gen$gen failed"; exit 1; }
  clang -O2 -o nova "gen$gen.ll" nova_runtime.c $LINK -Wno-everything
done
rm -f gen1.ll gen2.ll gen1.ll.key gen2.ll.key gen1.log gen2.log
./nova --version || true
