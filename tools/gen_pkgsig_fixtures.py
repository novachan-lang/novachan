#!/usr/bin/env python3
"""Writes nova-compiler/test_programs/pkgsig/: a file registry whose packages are signed by a
throwaway Sigstore test PKI (the one tools/gen_sigstore_kat.py builds), for the `nova install`
signature checks in tools/platform_smoke.sh (roadmap E.1). Committed, so the smoke test needs
no Python crypto library and no network.

  trusted_root.json              the test PKI (point NOVA_SIGSTORE_TRUSTED_ROOT at it)
  reg1/greet/greet.nova[.sigstore.json]   greet 1.0, signed by the real workflow identity
  reg2/greet/...                 greet 1.1, signed by the same workflow at another tag (must pass)
  reg3/greet/...                 greet 1.1, signed by another repository (must be refused)
  reg4/greet/greet.nova          greet 1.1, no signature (refused once a signer is pinned)
  reg5/greet/...                 greet 1.1 with greet 1.0's bundle (must be refused)

usage: gen_pkgsig_fixtures.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_sigstore_kat as k

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nova-compiler", "test_programs", "pkgsig")
V1 = b'fn greet(name: string) -> string\n    "hello, " + name\n'
V2 = b'fn greet(name: string) -> string\n    "hello again, " + name\n'
ID = "https://github.com/nova-test/greet/.github/workflows/release.yml@refs/tags/v%s"
EVIL = "https://github.com/nova-evil/greet/.github/workflows/release.yml@refs/tags/v1.1.0"


def signed(pki, art, ident):
    key = k.ec.generate_private_key(k.ec.SECP256R1())
    cert = k.leaf_cert(key, pki.int_name, pki.int_key, k.T - 60, k.T + 540, ident=ident)
    return json.dumps(pki.bundle(leaf_key=key, cert=cert, artifact=art), indent=1)


def put(reg, src, bundle):
    d = os.path.join(out, reg, "greet")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "index.toml"), "w").write('[package]\nname = "greet"\n')
    open(os.path.join(d, "greet.nova"), "wb").write(src)
    if bundle is not None:
        open(os.path.join(d, "greet.nova.sigstore.json"), "w").write(bundle)


pki = k.PKI()
os.makedirs(out, exist_ok=True)
open(os.path.join(out, "trusted_root.json"), "w").write(json.dumps(pki.trusted_root(), indent=1))
b1 = signed(pki, V1, ID % "1.0.0")
put("reg1", V1, b1)
put("reg2", V2, signed(pki, V2, ID % "1.1.0"))
put("reg3", V2, signed(pki, V2, EVIL))
put("reg4", V2, None)
put("reg5", V2, b1)
print("wrote", out)
