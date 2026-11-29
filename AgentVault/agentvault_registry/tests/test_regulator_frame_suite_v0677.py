"""V0677 77-RT: the regulator frame suite (api_tests/regulator_frame.py, flow_regulator_frame_complete): the regulator gate's checks a
regulator frame can make with its own identity and public documents, against a synthetic public chain built the way the gate's own
tests build it (scripts/regulator/tests/test_verify_offline.py: a genesis, a regulator's licence with its claim, the binding, a certificate,
a withdrawal list), each link broken in turn. RED before: the suite did not exist (the module and the flow are new)."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.api_tests import regulator_frame as RF
from agentvault_registry.api_tests.categories.flow_regulator_frame import test_flow_regulator_frame as flow_mod

REG, SUBJ, GEN, BASE = "reg.example.org", "subject.example.org", "gen.example.org", "http://registry-test:8000"
ADMIN = {"Authorization": "Bearer r-admin"}


def b64u(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def keypair():
    k = Ed25519PrivateKey.generate()
    return k, {"kty": "OKP", "crv": "Ed25519", "x": b64u(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))}


def jws(k, jwk, payload, typ="JWT"):
    h = b64u(json.dumps({"alg": "EdDSA", "typ": typ, "kid": RF.thumb(jwk)}).encode()); p = b64u(json.dumps(payload).encode())
    return f"{h}.{p}.{b64u(k.sign((h + '.' + p).encode()))}"


def chain(**o):
    now = dt.datetime.now(dt.timezone.utc); fut = (now + dt.timedelta(days=30)).isoformat(); past = (now - dt.timedelta(days=1)).isoformat()
    gk, gj = keypair(); lk, lj = keypair(); bk, bj = keypair()
    gen_doc = {"certificate": jws(gk, gj, {"type": "genesis"}), "key": gj}
    bpay = {"trust_domain": REG, "licence_key": RF.thumb(lj), "valid_until": fut}
    if o.get("binding_other_key"):
        bj = keypair()[1]
    bdoc = {"payload": bpay, "key": bj, "signature": {"value": b64u(bk.sign(RF.canon_bind(bpay)))}}
    claim = {"kind": "public_authority", "authority": "A", "jurisdictions": ["DE"], "domains": ["financial"],
             "binding": {"sha256": hashlib.sha256(RF.canon(bdoc)).hexdigest()}}
    signer, signer_j = (keypair() if o.get("licence_signed_by_stranger") else (gk, gj))
    lic_jws = jws(signer, signer_j, {"type": "frame", "sub": {"trust_domain": REG}, "network": GEN, "iss": {"trust_domain": GEN},
                                     "exp": int((now + dt.timedelta(days=90)).timestamp()), "key": lj, "roles": {"regulator": claim}})
    lic_hash = hashlib.sha256(lic_jws.encode()).hexdigest()
    cert = jws(lk, lj, {"subject": {"trust_domain": SUBJ}, "regulator": {"licence_hash": lic_hash, "binding_sha256": claim["binding"]["sha256"]},
                        "jurisdiction": "DE", "domain": "financial", "permitted_actions": ["fiat.lane"],
                        "expires_at": past if o.get("expired") else fut}, typ=RF.CERT_TYP)
    other = jws(lk, lj, {"subject": {"trust_domain": SUBJ}, "regulator": {"licence_hash": "another-regulators-licence"}}, typ=RF.CERT_TYP)
    wl = jws(lk, lj, {"issuer": REG, "withdrawn": [{"hash": hashlib.sha256(cert.encode()).hexdigest()}] if o.get("withdrawn") else []})
    card = {"identity": {"trust_domain": REG}, "federation": {"licence": {"certificate": lic_jws}}}
    docs = {f"{BASE}/.well-known/registry-card.json": card,
            f"{BASE}/api/v1/public/registry-config": {"regulator_role_enabled": not o.get("role_off")},
            f"{BASE}/api/v1/agents/locations/trusted-registries": {"registries": [{"trust_domain": SUBJ}, {"trust_domain": REG}]},
            f"{BASE}/api/v1/admin/federation/licence/status": {"self": {"verdict": "licensed"}},
            f"{BASE}/.well-known/federation-licence.json": {"certificate": lic_jws},
            f"{BASE}/.well-known/theprotocol-regulator.json": bdoc,
            f"{BASE}/.well-known/regulatory-certificates.json": {"list": wl},
            f"https://{GEN}/.well-known/federation-licence.json": gen_doc,
            f"https://{SUBJ}/.well-known/registry-card.json": {"compliance": {"regulatory_certificates": [] if o.get("none_held") else [other, cert]}}}
    return docs


def run(docs, admin=ADMIN):
    async def fetch(url, headers=None):
        if url.endswith("/licence/status") and (headers or {}).get("Authorization") != ADMIN["Authorization"]:
            return 401, "{}"
        if url not in docs:
            raise httpx.ConnectError("no route")
        return 200, json.dumps(docs[url])
    return asyncio.run(RF.run_checks(fetch, BASE, admin))


def red(rows): return [f"{r['group']} {r['name']}" for r in rows if r["ok"] is False]
def nm(rows): return [f"{r['group']} {r['name']}" for r in rows if r["ok"] is None]


def test_a_sound_regulator_frame_passes_every_check_and_measures_the_held_certificate():
    rows = run(chain())
    assert red(rows) == [] and nm(rows) == [], (red(rows), nm(rows))
    g5 = [r["name"] for r in rows if r["group"] == "G5"]
    assert len(g5) == 7 and all("certificate 1 of 1" in n for n in g5), "only the certificate under THIS licence is verified, once"
    assert g5[-1].endswith("a changed byte fails")
    assert {r["group"] for r in rows} == {"G1", "G3", "G5", "G6"}


def test_a_withdrawn_certificate_fails_on_the_withdrawal_list_and_nothing_else():
    assert red(run(chain(withdrawn=True))) == ["G5 subject.example.org certificate 1 of 1: the certificate is not on the withdrawal list"]


def test_an_expired_certificate_fails():
    assert red(run(chain(expired=True))) == ["G5 subject.example.org certificate 1 of 1: the certificate has not expired"]


def test_a_licence_the_genesis_did_not_sign_fails():
    r = red(run(chain(licence_signed_by_stranger=True)))
    assert "G3 the regulator's frame licence is signed by the genesis" in r


def test_a_binding_not_signed_with_the_key_it_carries_fails():
    assert "G3 the authority's binding is signed with the key it carries" in red(run(chain(binding_other_key=True)))


def test_a_frame_that_does_not_hold_the_role_fails_g1():
    assert red(run(chain(role_off=True))) == ["G1 it holds the role (regulator_role_enabled)"]


def test_nothing_held_is_not_measured_never_passed():
    rows = run(chain(none_held=True))
    assert red(rows) == [] and nm(rows) == ["G5 offline verification of the certificates the subjects hold"]
    assert "the gate script runs this suite while one is held" in rows[-1]["said"]


def test_without_its_admin_token_the_licence_read_is_not_measured():
    rows = run(chain(), admin=None)
    assert nm(rows) == ["G3 its licence reads licensed (its own admin read)"] and red(rows) == []


def test_an_unreadable_genesis_document_fails_and_stops():
    docs = chain(); del docs[f"https://{GEN}/.well-known/federation-licence.json"]
    rows = run(docs)
    assert red(rows)[-1] == "G3 the genesis' public licence document is readable" and "ConnectError" in rows[-1]["said"]


def test_the_flow_shape_skips_what_it_did_not_measure_and_fails_what_failed():
    s = flow_mod.summarize(run(chain(none_held=True)))
    assert s["flow_name"] == "flow_regulator_frame_complete" and s["success"] is True
    skipped = [r for r in s["results"] if r["skipped"]]
    assert len(skipped) == 1 and skipped[0]["skip_reason"].startswith("NOT MEASURED: ") and s["flow_values"]["not_measured"]
    f = flow_mod.summarize(run(chain(withdrawn=True)))
    assert f["success"] is False and f["successful_steps"] == f["total_steps"] - 1


def test_the_flow_runs_on_its_own_base_with_its_admin_token(monkeypatch):
    docs, seen = chain(), []

    def handler(request):
        url = str(request.url)
        seen.append((url, request.headers.get("authorization")))
        if url not in docs:
            return httpx.Response(404, json={})
        return httpx.Response(200, json=docs[url])
    real = httpx.AsyncClient
    monkeypatch.setattr(flow_mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler)))
    tester = flow_mod.TestFlowRegulatorFrame(base_url=BASE)
    asyncio.run(tester.setup())
    s = asyncio.run(tester.test_regulator_frame_flow("r-admin"))
    assert s["success"] is True, [r for r in s["results"] if not r["healthy"]]
    assert (f"{BASE}/api/v1/admin/federation/licence/status", "Bearer r-admin") in seen
    assert all(a is None for u, a in seen if not u.endswith("/licence/status")), "the admin token goes only to its own admin read"
