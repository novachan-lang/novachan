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
signer_repo = "https://github.com/acme/greet"
signer_repo_id = "768213997"
signer_ref_kind = "tags"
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

**Identity pinning.** What is pinned, per signed package (`SigPin` in the compiler):

- `signer`: the certificate identity. A GitHub Actions identity ends in `@<git ref>`, which
  changes every release, so the part before `@` is pinned (`nova_sig_stable_id`); owner and
  repository names cannot contain `@`, so no one else can get the same prefix. An email identity
  is compared whole.
- `signer_issuer`: the OIDC provider. A `[signers]` rule without an issuer takes the lock's, or
  GitHub Actions' own for a `https://github.com/` identity, so leaving it out never turns the
  issuer check off (cosign requires identity and issuer together for the same reason).
- `signer_repo`, `signer_repo_id`: Fulcio's Source Repository URI and immutable numeric id. For a
  shared (reusable) workflow, the identity is the called workflow, which every repository that
  calls it shares; the repository that ran it is what tells them apart. The numeric id also
  survives a rename and cannot be taken over by re-creating a deleted repository's name.
- `signer_ref_kind`: `tags`, `heads` or `other`, from the Source Repository Ref. A package first
  signed from a tag must stay tag-signed, so a push to any branch that runs the release workflow
  cannot sign a release.

nova.toml `[signers]` names the identity up front and must agree with a pin already in the lock
(a disagreement is an error with the fix, at install and at build); with neither, the first
install pins and says so (trust on first use, like SSH `known_hosts`; npm's and PyPI's
provenance checks have no pin at all). Certificate strings with a control character, quote or
backslash are refused: a NUL would cut the string short when it becomes a NOVA string, and a
quote would break the lockfile line.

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

## Independent review (2027-01-02)

An adversarial reviewer (a separate agent, verdict REJECT by default) found no way to make a
forged bundle pass: it re-ran all 1,460 Wycheproof vectors, checked the Merkle proof code against
an RFC 9162 reference for every index of trees of 1 to 33 leaves, and threw hostile JSON at the
parser (200k-deep nesting, integers past 2^64, wrong types): all clean refusals. It rejected the
first version on the signer policy, with 8 findings, all fixed in the version described above:
the shared-workflow identity (now the repository is pinned), any branch able to sign (now the ref
kind), `[signers]` ignored for a package already installed and an issuer-less rule dropping the
issuer pin (both fixed, with smoke checks), a re-signed bundle refused at build (the lock now takes
it), a silent first pin (now printed), NUL and quote characters in identities (refused, KAT
cases), and package names used before the name check (now checked first).

## Tests

| What | Where | Result |
|---|---|---|
| ECDSA against Wycheproof | `std_ecdsa_kat` (430 vectors; `tools/gen_ecdsa_kat.py --all` runs 1,460) | 1,460/1,460 |
| SHA-384/512, FIPS 180-4 + padding boundaries | `std_sha512_kat` | 40/40 |
| Sigstore bundles: real production and staging bundles (sigstore-python assets), the bundles sigstore-python rejects, one synthetic bundle per check | `std_sigstore_kat` (`tools/gen_sigstore_kat.py`) | 38/38; disabling each of the 20 checks alone fails a case |
| `nova install`/`build` end to end: verify, pin, refuse another signer, another repository running the same workflow, a branch-signed release, another OIDC issuer, a dropped signature, a bundle for other content, unpinned content, a changed bundle; accept a re-signed bundle; `[signers]` before and after install; `require_signatures`; bad package names; public-good root refuses test signatures | `tools/platform_smoke.sh` (fixtures `tools/gen_pkgsig_fixtures.py`) | 22/22 (the first 15 also on CI: Linux x86_64 and arm64, macOS); the first 15 all fail on the previous compiler |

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
