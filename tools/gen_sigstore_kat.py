#!/usr/bin/env python3
"""Writes nova-compiler/test_programs/correctness/std_sigstore_kat.nova: known answers for
std/crypto/sigstore.

Two kinds of case:
  * REAL bundles from the public Sigstore instances, copied from sigstore-python's test assets
    (Apache-2.0; https://github.com/sigstore/sigstore-python, test/assets and sigstore/_store):
    a production GitHub Actions signature (P-256 leaf) and staging signatures (P-384 leaf,
    bundle versions 0.1 and 0.3), each checked against the trusted root of its instance, plus
    the bundles sigstore-python itself must reject (CVE-2022-36056, no checkpoint, Rekor v2).
  * SYNTHETIC bundles from a throwaway test PKI made here (a P-384 root and intermediate, a
    P-256 Rekor key): one valid bundle, then one bundle per check, each consistent in every other
    respect, so the check is the only thing that can reject it (a forged issuer name, a missing
    code-signing usage, a SET signed by another key, ...). These prove each check bites, which
    the real bundles alone cannot: a tampered real bundle is caught by the first consistency
    check long before the signature checks run.
Every fixture is embedded base64-encoded (the suite runs a program in a scratch directory).

usage: gen_sigstore_kat.py SIGSTORE_PYTHON_CHECKOUT [-o OUT]
needs: python3 with `cryptography`
"""
import base64, datetime, hashlib, json, os, sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier

B64 = lambda b: base64.b64encode(b).decode()
T = 1767225600  # 2026-01-01T00:00:00Z, the synthetic signing time
IDENT = "https://github.com/nova-test/greet/.github/workflows/release.yml@refs/tags/v1.0.0"
ISSUER = "https://token.actions.githubusercontent.com"
ARTIFACT = b'// greet 1.0.0\nfn greet(name: string) -> string\n    "hello, " + name\n'
OID_ISS_V1 = ObjectIdentifier("1.3.6.1.4.1.57264.1.1")
OID_ISS_V2 = ObjectIdentifier("1.3.6.1.4.1.57264.1.8")


def ts(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc)


def rfc3339(t):
    return ts(t).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def der_tlv(tag, body):
    assert len(body) < 65536
    if len(body) < 128:
        return bytes([tag, len(body)]) + body
    if len(body) < 256:
        return bytes([tag, 0x81, len(body)]) + body
    return bytes([tag, 0x82, len(body) >> 8, len(body) & 255]) + body


def der_utf8(s):
    b = s.encode()
    assert len(b) < 128
    return bytes([12, len(b)]) + b


def spki(key):
    return key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)


def ca_cert(name, key, issuer_name, issuer_key, start, end):
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer_name)
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(ts(start)).not_valid_after(ts(end))
         .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
         .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True))
    return b.sign(issuer_key, hashes.SHA384())


def leaf_cert(key, issuer_name, issuer_key, start, end, code_signing=True, is_ca=False,
              extra_critical=False, ident=IDENT, sign_usage=True, san_der=None, src=None, issuer=ISSUER):
    b = (x509.CertificateBuilder().subject_name(x509.Name([])).issuer_name(issuer_name)
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(ts(start)).not_valid_after(ts(end))
         .add_extension(x509.KeyUsage(sign_usage, False, not sign_usage, False, False, False, False, False, False), critical=True)
         .add_extension(x509.UnrecognizedExtension(x509.oid.ExtensionOID.SUBJECT_ALTERNATIVE_NAME, san_der)
                        if san_der else x509.SubjectAlternativeName([x509.UniformResourceIdentifier(ident)]), critical=True)
         .add_extension(x509.UnrecognizedExtension(OID_ISS_V1, issuer.encode()), critical=False)
         .add_extension(x509.UnrecognizedExtension(OID_ISS_V2, der_utf8(issuer)), critical=False))
    if src:
        for arc, val in zip((12, 15, 14), src):
            b = b.add_extension(x509.UnrecognizedExtension(ObjectIdentifier("1.3.6.1.4.1.57264.1.%d" % arc), der_utf8(val)), critical=False)
    if code_signing:
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING]), critical=False)
    else:
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    if is_ca:
        b = b.add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    if extra_critical:
        b = b.add_extension(x509.UnrecognizedExtension(ObjectIdentifier("1.2.3.4.5"), b"\x05\x00"), critical=True)
    return b.sign(issuer_key, hashes.SHA384())


def mth(leaves):
    if len(leaves) == 1:
        return hashlib.sha256(b"\x00" + leaves[0]).digest()
    k = 1
    while k * 2 < len(leaves):
        k *= 2
    return hashlib.sha256(b"\x01" + mth(leaves[:k]) + mth(leaves[k:])).digest()


def path(m, leaves):
    if len(leaves) == 1:
        return []
    k = 1
    while k * 2 < len(leaves):
        k *= 2
    if m < k:
        return path(m, leaves[:k]) + [mth(leaves[k:])]
    return path(m - k, leaves[k:]) + [mth(leaves[:k])]


def chunks(text):
    """Source lines that build `text` in a list p, 1,000 characters per line: compiling one
    n-character string literal costs O(n^2) memory today (a 40 KB literal takes 2.3 GB)."""
    out = ["        let p: list<string> = []"]
    for i in range(0, len(text), 1000):
        out.append('        push(p, "%s")' % text[i:i + 1000])
    return out


def canon(o):
    return json.dumps(o, separators=(",", ":"), sort_keys=True).encode()


class PKI:
    def __init__(self):
        self.root_key = ec.generate_private_key(ec.SECP384R1())
        self.int_key = ec.generate_private_key(ec.SECP384R1())
        self.root_name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "nova.test"),
                                    x509.NameAttribute(NameOID.COMMON_NAME, "test-root")])
        self.int_name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "nova.test"),
                                   x509.NameAttribute(NameOID.COMMON_NAME, "test-intermediate")])
        self.root = ca_cert(self.root_name, self.root_key, self.root_name, self.root_key, T - 86400 * 365, T + 86400 * 3650)
        self.inter = ca_cert(self.int_name, self.int_key, self.root_name, self.root_key, T - 86400 * 365, T + 86400 * 3650)
        self.rekor_key = ec.generate_private_key(ec.SECP256R1())
        self.log_id = hashlib.sha256(spki(self.rekor_key)).digest()

    def trusted_root(self, ca_start=None, log_end=None, inter=None):
        log_vf = {"start": rfc3339(T - 86400 * 30)}
        if log_end:
            log_vf["end"] = rfc3339(log_end)
        return {
            "mediaType": "application/vnd.dev.sigstore.trustedroot+json;version=0.1",
            "tlogs": [{"baseUrl": "https://rekor.nova.test", "hashAlgorithm": "SHA2_256",
                       "publicKey": {"rawBytes": B64(spki(self.rekor_key)), "keyDetails": "PKIX_ECDSA_P256_SHA_256",
                                     "validFor": log_vf},
                       "logId": {"keyId": B64(self.log_id)}}],
            "certificateAuthorities": [{"subject": {"organization": "nova.test", "commonName": "test-root"},
                                        "uri": "https://fulcio.nova.test",
                                        "certChain": {"certificates": [
                                            {"rawBytes": B64((inter or self.inter).public_bytes(serialization.Encoding.DER))},
                                            {"rawBytes": B64(self.root.public_bytes(serialization.Encoding.DER))}]},
                                        "validFor": {"start": rfc3339(ca_start if ca_start else T - 86400 * 30)}}],
            "ctlogs": [], "timestampAuthorities": []}

    def bundle(self, leaf_key=None, cert=None, t=T, artifact=ARTIFACT, sign_key=None, set_key=None,
               cp_key=None, version="0.3", proof=True, curve=ec.SECP256R1(), body_digest=None,
               wrong_path=False, body_cert=None):
        leaf_key = leaf_key or ec.generate_private_key(curve)
        cert = cert or leaf_cert(leaf_key, self.int_name, self.int_key, T - 60, T + 540)
        der = cert.public_bytes(serialization.Encoding.DER)
        pem = (body_cert or cert).public_bytes(serialization.Encoding.PEM)
        digest = hashlib.sha256(artifact).digest()
        sig = (sign_key or leaf_key).sign(digest, ec.ECDSA(Prehashed(hashes.SHA256())))
        body = canon({"apiVersion": "0.0.1", "kind": "hashedrekord",
                      "spec": {"data": {"hash": {"algorithm": "sha256", "value": (body_digest or digest).hex()}},
                               "signature": {"content": B64(sig), "publicKey": {"content": B64(pem)}}}})
        body_b64 = B64(body)
        log_index = 4242
        setp = canon({"body": body_b64, "integratedTime": t, "logID": self.log_id.hex(), "logIndex": log_index})
        set_sig = (set_key or self.rekor_key).sign(setp, ec.ECDSA(hashes.SHA256()))
        entry = {"logIndex": str(log_index), "logId": {"keyId": B64(self.log_id)},
                 "kindVersion": {"kind": "hashedrekord", "version": "0.0.1"},
                 "integratedTime": str(t), "inclusionPromise": {"signedEntryTimestamp": B64(set_sig)},
                 "canonicalizedBody": body_b64}
        if proof:
            leaves = [b"leaf-0", b"leaf-1", body, b"leaf-3", b"leaf-4"]
            root = mth(leaves)
            note = "rekor.nova.test - 1\n%d\n%s\n\n" % (len(leaves), B64(root))
            nsig = (cp_key or self.rekor_key).sign(note[:-1].encode(), ec.ECDSA(hashes.SHA256()))
            env = note + "\u2014 rekor.nova.test " + B64(self.log_id[:4] + nsig) + "\n"
            entry["inclusionProof"] = {"logIndex": "2", "rootHash": B64(root), "treeSize": str(len(leaves)),
                                       "hashes": [B64(h) for h in path(3 if wrong_path else 2, leaves)],
                                       "checkpoint": {"envelope": env}}
        msig = {"messageDigest": {"algorithm": "SHA2_256", "digest": B64(digest)}, "signature": B64(sig)}
        if version == "0.3":
            vm = {"certificate": {"rawBytes": B64(der)}, "tlogEntries": [entry]}
            mt = "application/vnd.dev.sigstore.bundle.v0.3+json"
        else:
            vm = {"x509CertificateChain": {"certificates": [{"rawBytes": B64(der)}]}, "tlogEntries": [entry]}
            mt = "application/vnd.dev.sigstore.bundle+json;version=" + version
        return {"mediaType": mt, "verificationMaterial": vm, "messageSignature": msig}


def main():
    sp = sys.argv[1]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nova-compiler", "test_programs",
                       "correctness", "std_sigstore_kat.nova")
    if "-o" in sys.argv:
        out = sys.argv[sys.argv.index("-o") + 1]
    assets = os.path.join(sp, "test", "assets")
    prod_root = open(os.path.join(sp, "sigstore", "_store", "https%3A%2F%2Ftuf-repo-cdn.sigstore.dev", "trusted_root.json"), "rb").read()
    stage_root = open(os.path.join(sp, "sigstore", "_store", "https%3A%2F%2Ftuf-repo-cdn.sigstage.dev", "trusted_root.json"), "rb").read()
    rd = lambda n: open(os.path.join(assets, n), "rb").read()
    pki = PKI()
    troot = json.dumps(pki.trusted_root()).encode()
    fx = {"prod_root": prod_root, "stage_root": stage_root, "test_root": troot,
          "test_root_late_ca": json.dumps(pki.trusted_root(ca_start=T + 3600)).encode(),
          "artifact": ARTIFACT,
          "test_root_log_key_ended": json.dumps(pki.trusted_root(log_end=T - 3600)).encode()}
    # an intermediate with the usual name and key whose own validity ended before T
    old_inter = ca_cert(pki.int_name, pki.int_key, pki.root_name, pki.root_key, T - 86400 * 400, T - 86400)
    fx["test_root_expired_intermediate"] = json.dumps(pki.trusted_root(inter=old_inter)).encode()
    # (name, artifact key, bundle bytes, root key, identity, issuer, expected "OK" or error prefix)
    cases = []

    def key(n):
        return "".join(c if c.isalnum() else "_" for c in n)

    def real(name, art, bun, root, ident, iss, want):
        # each file is embedded once, however many cases use it; a case rejected before the
        # content is read gets a tiny stand-in artifact instead of a large real one
        ak = "art_" + key(art) if art else "artifact"
        if art:
            fx[ak] = rd(art)
        fx["bun_" + key(bun)] = rd(bun)
        cases.append((name, ak, "bun_" + key(bun), root, ident, iss, want))

    real("prod_github_whl", "bundle_v3_github.whl", "bundle_v3_github.whl.sigstore", "prod_root",
         "https://github.com/trailofbits/rfc8785.py/.github/workflows/release.yml@refs/tags/v0.1.2",
         "https://token.actions.githubusercontent.com", "OK:https://github.com/trailofbits/rfc8785.py 768213997 refs/tags/v0.1.2")
    real("prod_github_whl_other_repo", "bundle_v3_github.whl", "bundle_v3_github.whl.sigstore", "prod_root",
         "https://github.com/evil/rfc8785.py/.github/workflows/release.yml@refs/tags/v0.1.2", "", "signed by")
    real("prod_github_whl_other_issuer", "bundle_v3_github.whl", "bundle_v3_github.whl.sigstore", "prod_root",
         "", "https://accounts.google.com", "identity vouched for by")
    real("prod_whl_on_staging_root", "bundle_v3_github.whl", "bundle_v3_github.whl.sigstore", "stage_root",
         "", "", "the log entry comes from a log that is not in the trusted root")
    real("stage_v01_p384", "bundle.txt", "bundle.txt.sigstore", "stage_root", "a@tny.town",
         "https://github.com/login/oauth", "OK")
    real("stage_v03", "bundle_v3.txt", "bundle_v3.txt.sigstore", "stage_root", "william@yossarian.net",
         "https://github.com/login/oauth", "OK")
    real("stage_v03_wrong_content", "a.txt", "bundle_v3.txt.sigstore", "stage_root", "", "",
         "the bundle was made for different content")
    real("stage_cve_2022_36056", "bundle_cve_2022_36056.txt", "bundle_cve_2022_36056.txt.sigstore", "stage_root",
         "", "", "the log entry records a different signature")
    real("stage_no_checkpoint", "bundle_no_checkpoint.txt", "bundle_no_checkpoint.txt.sigstore", "stage_root",
         "", "", "the inclusion proof's checkpoint")
    real("stage_rekor_v2", "staging-rekor-v2.txt", "staging-rekor-v2.txt.sigstore.json", "stage_root",
         "", "", "the log entry is from Rekor v2")
    real("prod_no_signed_time", "bundle_v3_no_signed_time.txt", "bundle_v3_no_signed_time.txt.sigstore.json",
         "prod_root", "", "", "the log entry has no signed entry timestamp")
    real("dsse_attestation", "",
         "pypi_attestations-0.0.32-py3-none-any.whl.sigstore.json", "prod_root", "", "", "the bundle signs a DSSE envelope")

    def syn(name, bundle, want, root="test_root", ident=IDENT, iss=ISSUER, art="artifact"):
        fx["bun_" + name] = json.dumps(bundle).encode()
        cases.append((name, art, "bun_" + name, root, ident, iss, want))

    syn("syn_valid", pki.bundle(), "OK")
    syn("syn_valid_any_identity", pki.bundle(), "OK", ident="", iss="")
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_source_repository", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540,
        src=("https://github.com/nova-test/greet", "4242", "refs/tags/v1.0.0"))),
        "OK:https://github.com/nova-test/greet 4242 refs/tags/v1.0.0")
    # an identity with a NUL: as a NOVA string it would read as the bytes before the NUL
    k = ec.generate_private_key(ec.SECP256R1())
    nul = der_tlv(0x30, der_tlv(0x86, IDENT.encode() + b"\x00junk"))
    syn("syn_identity_with_nul", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, san_der=nul)),
        "signing certificate: certificate identity holds a control character")
    k = ec.generate_private_key(ec.SECP256R1())
    two = der_tlv(0x30, der_tlv(0x86, IDENT.encode()) + der_tlv(0x81, b"someone@example.com"))
    syn("syn_two_identities", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, san_der=two)),
        "signing certificate: certificate names more than one identity")
    syn("syn_valid_p384_leaf", pki.bundle(curve=ec.SECP384R1()), "OK")
    syn("syn_valid_v01_set_only", pki.bundle(version="0.1", proof=False), "OK")
    syn("syn_v02_without_proof", pki.bundle(version="0.2", proof=False), "the bundle has no inclusion proof")
    # a certificate from a CA outside the trusted root that copies the intermediate's name
    rogue = ec.generate_private_key(ec.SECP384R1())
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_forged_issuer", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, rogue, T - 60, T + 540)),
        "the signing certificate was not issued by a Fulcio CA")
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_no_code_signing", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, code_signing=False)),
        "the signing certificate is not for code signing")
    k = ec.generate_private_key(ec.SECP256R1())
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_no_digital_signature", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, sign_usage=False)),
        "the signing certificate does not allow digital signatures")
    syn("syn_intermediate_expired", pki.bundle(), "the signing certificate was not issued by a Fulcio CA",
        root="test_root_expired_intermediate")
    syn("syn_log_key_ended", pki.bundle(), "the log entry's time is outside its log key's validity",
        root="test_root_log_key_ended")
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_leaf_is_ca", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, is_ca=True)),
        "the signing certificate is a CA certificate")
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_unknown_critical", pki.bundle(leaf_key=k, cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540, extra_critical=True)),
        "the signing certificate has an unknown critical extension")
    syn("syn_logged_after_expiry", pki.bundle(t=T + 600), "the signing certificate was not valid at the log time")
    syn("syn_logged_before_issue", pki.bundle(t=T - 120), "the signing certificate was not valid at the log time")
    syn("syn_signed_by_other_key", pki.bundle(sign_key=ec.generate_private_key(ec.SECP256R1())),
        "the signature does not match the content")
    syn("syn_body_other_digest", pki.bundle(body_digest=hashlib.sha256(b"other content").digest()),
        "the log entry records a different digest")
    k = ec.generate_private_key(ec.SECP256R1())
    syn("syn_body_other_cert", pki.bundle(body_cert=leaf_cert(k, pki.int_name, pki.int_key, T - 60, T + 540)),
        "the log entry records a different certificate")
    syn("syn_proof_wrong_path", pki.bundle(wrong_path=True), "the inclusion proof does not lead to its root hash")
    syn("syn_set_other_key", pki.bundle(set_key=ec.generate_private_key(ec.SECP256R1())),
        "the log's signed entry timestamp does not verify")
    syn("syn_checkpoint_other_key", pki.bundle(cp_key=ec.generate_private_key(ec.SECP256R1())),
        "the inclusion proof's checkpoint")
    syn("syn_ca_not_yet_trusted", pki.bundle(), "the signing certificate was not issued by a Fulcio CA",
        root="test_root_late_ca")
    syn("syn_wrong_identity", pki.bundle(), "signed by", ident=IDENT.replace("nova-test", "nova-evil"))
    syn("syn_on_real_root", pki.bundle(), "the log entry comes from a log that is not in the trusted root",
        root="prod_root")

    L = ["// GENERATED by tools/gen_sigstore_kat.py. Do not edit; rerun the script. Known answers for",
         "// std/crypto/sigstore: real public-good and staging bundles (from sigstore-python's test assets,",
         "// Apache-2.0) and one synthetic bundle per check from a throwaway test PKI. Each case names the",
         "// expected result: OK, or the start of the expected error. A wrong answer prints a FAIL line.",
         "import std/crypto/sigstore", "",
         "fn fx(name: string) -> string"]
    first = True
    for name in sorted(fx):
        if name.startswith("art") or name == "artifact":
            continue
        L.append("    %s name == \"%s\"" % ("if" if first else "else if", name))
        L += chunks(B64(fx[name]))
        L.append("        return base64_decode(join(p, \"\"))")
        first = False
    L += ["    \"\"", "",
          "fn b64v(o: int) -> int", "    if o >= 65 and o <= 90", "        return o - 65", "    if o >= 97 and o <= 122",
          "        return o - 71", "    if o >= 48 and o <= 57", "        return o + 4", "    if o == 43", "        return 62",
          "    if o == 47", "        return 63", "    -1", "",
          "// binary-safe: artifacts may hold any byte, so they are decoded here, not through a string",
          "fn fxb(name: string) -> list<int>", "    let s = fx_b64(name)", "    let out: list<int> = []", "    let i = 0",
          "    while i + 3 < len(s)", "        let acc = 0", "        let pad = 0", "        for k in 0..4",
          "            let o = ord(char_at(s, i + k))", "            if o == 61", "                pad = pad + 1",
          "                acc = acc << 6", "            else", "                acc = (acc << 6) | b64v(o)",
          "        push(out, (acc >> 16) & 255)", "        if pad < 2", "            push(out, (acc >> 8) & 255)",
          "        if pad < 1", "            push(out, acc & 255)", "        i = i + 4", "    out", ""]
    # binary-safe artifact access: keep the base64 and decode to bytes
    L += ["fn fx_b64(name: string) -> string"]
    first = True
    for name in sorted(fx):
        if name.startswith("art") or name == "artifact":
            L.append("    %s name == \"%s\"" % ("if" if first else "else if", name))
            L += chunks(B64(fx[name]))
            L.append("        return join(p, \"\")")
            first = False
    L += ["    \"\"", "",
          "fn check(name: string, art: string, bun: string, root: string, ident: string, iss: string, want: string) -> int",
          "    let r = sigstore_verify(fxb(art), fx(bun), fx(root), ident, iss)",
          "    if starts_with(want, \"OK\")",
          "        if not r.ok",
          "            print(\"FAIL \" + name + \": expected OK, got: \" + r.error)",
          "            return 1",
          "        if starts_with(want, \"OK:\") and r.source_repo + \" \" + r.source_repo_id + \" \" + r.source_ref != slice(want, 3, len(want))",
          "            print(\"FAIL \" + name + \": source repository \" + r.source_repo + \" \" + r.source_repo_id + \" \" + r.source_ref + \", expected \" + slice(want, 3, len(want)))",
          "            return 1",
          "        return 0",
          "    if r.ok",
          "        print(\"FAIL \" + name + \": expected an error starting '\" + want + \"', got OK\")",
          "        return 1",
          "    if not starts_with(r.error, want)",
          "        print(\"FAIL \" + name + \": expected an error starting '\" + want + \"', got: \" + r.error)",
          "        return 1",
          "    0", "",
          "fn main()", "    let wrong = 0", "    let tried = 0", "    let accepted = 0"]
    for (name, art, bun, root, ident, iss, want) in cases:
        L.append("    wrong = wrong + check(\"%s\", \"%s\", \"%s\", \"%s\", \"%s\", \"%s\", \"%s\")" %
                 (name, art, bun, root, ident, iss, want.replace('"', '\\"')))
        L.append("    tried = tried + 1")
        if want.startswith("OK"):
            L.append("    accepted = accepted + 1")
    L.append("    print(\"sigstore: \" + str(tried) + \" bundles (\" + str(accepted) + \" should verify), \" + str(wrong) + \" wrong\")")
    open(out, "w").write("\n".join(L) + "\n")
    print("%s: %d cases, %d fixtures" % (out, len(cases), len(fx)))


if __name__ == "__main__":
    main()
