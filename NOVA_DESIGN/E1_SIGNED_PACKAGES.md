# E.1 — Signed packages (Sigstore keyless), lockfile hashes checked on install and build

Roadmap item E.1. Account C, branch `claude/c-e1-signing`, 2027-01-01/02.

## Problem

`nova install` downloads third-party NOVA source and the next `nova build` compiles it into the
user's program. Before this item, what protected that step:

- nova.lock recorded a SHA-256 of each package (C-19) and `nova build`/`nova run` refused a package
  on disk that no longer matched it (7.4).
- Nothing said who published the bytes. The first install trusted whatever the registry (or a
  machine in the middle, or a compromised registry account) served, and pinned it.
- A fresh download was never compared with nova.lock: a registry that changed a pinned package's
  bytes was caught only at the next build, after the new bytes were already on disk.

## Threats and what answers each

| Threat | Answer |
|---|---|
| Registry serves tampered bytes on first install | Sigstore bundle: the bytes must be signed by a certificate from Sigstore's CA, logged publicly in Rekor |
| Someone else signs a look-alike (anyone can get a Fulcio certificate) | Signer pinned: nova.toml `[signers]`, else trust on first use in nova.lock; a different signer is refused |
| Registry drops the signature to downgrade | A package pinned as signed must stay signed; `[trust] require_signatures = true` refuses unsigned packages outright |
| Registry changes bytes of a pinned version | nova.lock hash checked on install (new) and on every build (7.4) |
| Local edit or swap of the installed copy or its bundle | Build checks the package hash and the bundle hash against nova.lock |
| Signing key stolen | No long-lived key exists: keyless signing uses a 10-minute certificate bound to an OIDC identity (e.g. a GitHub Actions workflow), and every signature is in a public log |

## Usage

Before (unchanged for unsigned packages, which still install, with a warning):

```
$ nova install
Installing 1 package(s)...
  Downloaded greet
Installed 1/1 packages
```

After, for a signed package:

```
$ nova install
Installing 1 package(s)...
  Verified greet: signed by https://github.com/acme/greet/.github/workflows/release.yml@refs/tags/v1.0.0 (https://token.actions.githubusercontent.com), Rekor log entry 4242
  Downloaded greet
Installed 1/1 packages
Wrote nova.lock (1 packages pinned)
```

nova.lock then holds, per signed package:

```
[greet]
version = "1.0.0"
hash = "sha256:caa616..."
signer = "https://github.com/acme/greet/.github/workflows/release.yml"
signer_issuer = "https://token.actions.githubusercontent.com"
bundle = "sha256:039874..."
```

Optional, in nova.toml (the developer writes nothing for the common case):

```
[signers]
greet = "https://github.com/acme/greet/.github/workflows/release.yml"

[trust]
require_signatures = true
```

A refused install names the reason and the fix, and installs nothing for that package:

```
  error: greet is signed by https://github.com/evil/greet/.github/workflows/release.yml@refs/tags/v1.1.0, but nova.lock says its signer is https://github.com/acme/greet/.github/workflows/release.yml
  Fix: if the package really moved to this signer, update nova.lock; nothing was installed.
```

Publishing: a registry serves `<pkg>.nova.sigstore.json` beside `<pkg>.nova` (same path plus
`.sigstore.json`). Today it is made with a standard Sigstore client in the package's release
workflow, writing a standard bundle (media type `application/vnd.dev.sigstore.bundle...`) logged
in Rekor v1, for example cosign's `sign-blob` with its new bundle format. Clients that log to
Rekor v2 produce bundles NOVA refuses until item 1 below; check the client's log option. (Not
tested here: no client was run in this session, only bundles such clients made.) A native
`nova sign` is the next slice.

## Design

**Verification is NOVA code, not C and not OpenSSL.** The released compiler is built without
OpenSSL (`bootstrap.sh`, `release.yml`), so a C/OpenSSL verifier would be missing exactly where it
matters. Three std modules, all KAT-gated:

- `std/crypto/ecdsa` — ECDSA P-256 and P-384 verification (FIPS 186-5), generic over the curve,
  30-bit limbs in typed `list<int>`, Montgomery multiplication, Shamir's trick, no inversion for
  the final check. Variable time on purpose: verification handles only public data. 70 ms (P-256)
  and 180 ms (P-384) per verification today; forge_p256 took 1.1 s and has no P-384.
- `std/crypto/sha512` — SHA-384/512 (Fulcio signs certificates with ecdsa-with-SHA384). std
  cannot import forge_crypto's copy (std is the lower layer).
- `std/crypto/sigstore` — the bundle check (list in its header): certificate chain to a Fulcio CA
  of the trusted root, key usage, code-signing EKU, no unknown critical extension, the artifact
  signature, the hashedrekord body against the bundle, the Rekor SET, the Merkle inclusion proof
  and its signed checkpoint, the log time inside every validity window, the signer identity and
  OIDC issuer. About 0.4 s per bundle. Bundle versions 0.1, 0.2, 0.3.
- `std/crypto/sigstore_root` — the public-good trusted root, generated by
  `tools/gen_sigstore_root.py` from the copy sigstore-python ships from Sigstore's TUF repository.

**The package manager runs the verifier as a program.** The compiler is one self-hosted file with
no imports; importing std into it would change the bootstrap for every account. Instead
`nova install` builds a 20-line driver (`nova_sig_driver`) against std once per project and
compiler (`nova_packages/.nova-verify/`, keyed by the compiler and the std sources), and runs it
per bundle. Project-local, not `/tmp`, so no other user can plant the checker. It fails closed:
a checker that cannot be built, crashes or prints anything but `OK` refuses the package.

**Identity pinning.** A GitHub Actions identity ends in `@<git ref>`, which changes every release,
so the part before `@` (repository and workflow file) is pinned and compared
(`nova_sig_stable_id`); an email identity is compared whole. nova.toml `[signers]` overrides the
lock; with neither, the first install pins (trust on first use, like SSH `known_hosts`; npm's and
PyPI's provenance checks have no pin at all).

**Offline and reproducible.** Nothing in verification touches the network: the bundle carries the
certificate, SET and inclusion proof, and the trusted root ships with NOVA
(`NOVA_SIGSTORE_TRUSTED_ROOT` points at another, e.g. a private Sigstore or the tests' PKI).
`nova build` never re-runs the crypto: it compares the package and bundle hashes with nova.lock,
which was written only after the bundle verified.

## Alternatives rejected

- **OpenSSL in the runtime.** Fast, but absent from the shipped compiler; a verifier that silently
  is not there is worse than none.
- **Long-lived signing keys (minisign, GPG).** Key distribution and revocation is the problem
  Sigstore removes; a stolen key signs silently, a keyless signature is always logged.
- **Verify on every build.** 0.4 s per package per build for no gain: the lock hash written after
  verification already binds the bytes.
- **Global verifier cache in `/tmp`.** Another local user could replace the binary.

## Not done (tracked in ROADMAP E.1)

1. **Rekor v2 / RFC 3161 timestamps.** The public-good trusted root already lists a Rekor v2 log
   (`log2025-1`, Ed25519). Its entries carry no SET; their time comes from a timestamp authority
   (CMS SignedData). These bundles are refused with a clear message today. Newer clients may sign
   to Rekor v2 by default, so this is the first follow-up.
2. **`nova sign`** — native keyless signing (OIDC token from GitHub Actions, Fulcio, Rekor). Needs
   HTTPS, which the shipped compiler lacks without OpenSSL, so it ties into the TLS story.
3. **CT SCTs** in the Fulcio certificate are not verified (Rekor inclusion is).
4. **TUF refresh** of the trusted root; today it is pinned and updated by regenerating the module.
   Could not compare the pinned copy with the live TUF repository from this session (the host is
   not reachable here); it is the copy sigstore-python ships at commit 1f2754f2 (2026-12-31).
5. **Leaks.** Each verification leaves blocks behind (the Phase 4 emission leaks: a pushed list
   leaks one block, a comprehension three). The modules use push loops to cut this 3x; the KATs are
   listed in `tools/leak_expected.txt`. The `nova install` checker is a short-lived process.

## Tests

| What | Where | Result |
|---|---|---|
| ECDSA against Wycheproof | `std_ecdsa_kat` (430 vectors; `tools/gen_ecdsa_kat.py --all` runs 1,460) | 1,460/1,460 |
| SHA-384/512, FIPS 180-4 + padding boundaries | `std_sha512_kat` | 40/40 |
| Sigstore bundles: real production and staging bundles (sigstore-python assets), the bundles sigstore-python rejects, one synthetic bundle per check | `std_sigstore_kat` (`tools/gen_sigstore_kat.py`) | 35/35; disabling each of the 17 checks alone fails a case |
| `nova install`/`build` end to end: verify, pin, refuse other signer, dropped signature, wrong bundle, unpinned content, changed bundle; `[signers]`; `require_signatures`; public-good root refuses test signatures | `tools/platform_smoke.sh` (fixtures `tools/gen_pkgsig_fixtures.py`) | 15/15; all 15 fail on the previous compiler |

## Competitive position

From the projects' public documentation as of mid-2026, not re-checked in this session.


| | Signature format | Who may sign | Offline | Pinning |
|---|---|---|---|---|
| npm | Sigstore provenance | not enforced | yes | none |
| PyPI | Sigstore attestations (PEP 740) | publisher identity in the attestation | yes | none in pip |
| Cargo | none (index checksums) | — | — | checksums |
| Go | checksum database (sum.golang.org) | — | cached | go.sum hashes |
| NOVA | Sigstore bundle | nova.toml or first install, refused on change | yes | hash + signer + bundle |

Where NOVA loses today: Rekor v2 bundles (item 1) and no native signer (item 2).
