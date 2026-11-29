"""V0677 77-RT step A (session-lead's answers, work room seq 1881): what a registry the MCP tester can reach IS, from what it publishes.

A target is SANDBOX only when its network licence (its card's federation.licence) verifies to a genesis this console names as a TEST genesis
(MCP_TESTER_TEST_GENESIS); the test genesis itself by its own self-signed certificate. Anything else is not proven and is offered nothing.
A REGULATOR frame: its licence carries the regulator role and its public config says it holds the role. Real Ed25519 certificates, minted now.
RED before: services/mcp_tester_targets.py did not exist (the tester refused a target by a substring of its host name).
"""
from __future__ import annotations

import copy

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import mcp_tester_targets as mt

TEST_G, PROD_G, ALPHA, REG = "sandbox-a.example.org", "eu.example.org", "sandbox-b.example.org", "sandbox-r.example.org"


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(td):
    priv, jwk, kid = _key()
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": td}, iss={"trust_domain": td, "name": td, "kid": kid, "licence": None},
                         plan="genesis", network=td, key=jwk)
    return priv, kid, fl.sign_jws(p, priv, kid=kid)


def _frame(g, gtd, td, roles=None):
    gpriv, gkid, root = g
    _, fjwk, _ = _key()
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": td}, iss={"trust_domain": gtd, "name": gtd, "kid": gkid,
                         "licence": fl.licence_hash(root)}, plan="research", network=gtd, key=fjwk)
    if roles:
        p["roles"] = roles
    return fl.sign_jws(p, gpriv, kid=gkid)


def _card(td, cert, chain=None):
    return {"identity": {"trust_domain": td}, "federation": {"licence": {"certificate": cert, "chain": chain or []}}}


TEST = _genesis(TEST_G)
PROD = _genesis(PROD_G)
ROOTS = {TEST_G: TEST[2]}
ROLE = {"regulator": {"kind": "public_authority", "jurisdictions": ["DE"], "domains": ["financial"]}}


def test_no_test_genesis_named_proves_nothing(monkeypatch):
    monkeypatch.delenv(mt.TEST_GENESIS_ENV, raising=False)
    assert mt.test_genesis_domains() == []
    ok, why = mt.sandbox_proof(_card(ALPHA, _frame(TEST, TEST_G, ALPHA)), {})
    assert not ok and mt.TEST_GENESIS_ENV in why


def test_the_setting_names_trust_domains(monkeypatch):
    monkeypatch.setenv(mt.TEST_GENESIS_ENV, " Sandbox-A.example.org , ")
    assert mt.test_genesis_domains() == [TEST_G]


def test_the_test_genesis_itself_is_proven_by_its_own_certificate():
    ok, why = mt.sandbox_proof(_card(TEST_G, TEST[2]), ROOTS)
    assert ok and "test genesis" in why


def test_a_frame_licensed_by_the_test_genesis_is_proven():
    ok, why = mt.sandbox_proof(_card(ALPHA, _frame(TEST, TEST_G, ALPHA)), ROOTS)
    assert ok and TEST_G in why


def test_a_frame_licensed_by_another_genesis_is_not():
    ok, why = mt.sandbox_proof(_card("asia.example.org", _frame(PROD, PROD_G, "asia.example.org")), ROOTS)
    assert not ok and why.endswith(f"its licence was issued by {PROD_G}, not by the test genesis {TEST_G}"), why


def test_the_production_genesis_is_not_a_test_genesis():
    ok, why = mt.sandbox_proof(_card(PROD_G, PROD[2]), ROOTS)
    assert not ok and why.endswith(f"it is the genesis of its own network ({PROD_G}), not of the test network {TEST_G}"), why


def test_no_licence_or_a_tampered_or_copied_one_proves_nothing():
    assert not mt.sandbox_proof({"identity": {"trust_domain": ALPHA}}, ROOTS)[0]
    cert = _frame(TEST, TEST_G, ALPHA)
    head, body, sig = cert.split(".")
    tampered = ".".join([head, body, ("A" if sig[0] != "A" else "B") + sig[1:]])
    assert not mt.sandbox_proof(_card(ALPHA, tampered), ROOTS)[0]
    assert not mt.sandbox_proof(_card("another.example.org", cert), ROOTS)[0], "a certificate copied onto another trust domain"


def test_a_regulator_frame_carries_the_role_and_holds_it():
    card = _card(REG, _frame(TEST, TEST_G, REG, roles=ROLE))
    assert mt.regulator_proof(card, {"regulator_role_enabled": True})[0]
    ok, why = mt.regulator_proof(card, {"regulator_role_enabled": False})
    assert not ok and "does not hold" in why
    ok, why = mt.regulator_proof(_card(ALPHA, _frame(TEST, TEST_G, ALPHA)), {"regulator_role_enabled": True})
    assert not ok and "no regulator role" in why


def test_classify_names_an_unreachable_registry_and_offers_it_nothing():
    t = mt.classify({"key": "r", "name": "R", "public_url": "https://r", "trust_domain": REG, "role": "frame"}, None, None, ROOTS,
                    "the card did not answer (ConnectError)")
    assert not t.reachable and not t.sandbox and not t.regulator and "ConnectError" in t.sandbox_why


def test_classify_and_operators():
    frame = mt.classify({"key": "sbx-alpha", "role": "frame"}, _card(TEST_G, TEST[2]), {}, ROOTS)
    op = mt.classify({"key": "sbxalphaop", "role": "operator"}, _card(TEST_G, TEST[2]), {}, ROOTS)
    ts = mt.with_operators([frame, op])
    assert ts[0].operators == ["sbxalphaop"] and ts[1].kind == "operator" and ts[1].parent == "sbx-alpha" and ts[0].sandbox, \
        "an operator no list named a parent for rides the frame of its trust domain"


def _tier(card, tier):
    card["identity"]["tier"] = tier
    return card


def _everyone():
    alpha = mt.classify({"url": "http://a"}, _tier(_card(TEST_G, TEST[2]) | {"identity": {"trust_domain": TEST_G, "registry_name": "Sandbox Alpha"}},
                                                 "sovereign-mainframe"), {}, ROOTS)
    reg = mt.classify({"url": "http://r"}, _tier({"identity": {"trust_domain": REG, "registry_name": "Sandbox Regulator"},
                                                  "federation": {"licence": {"certificate": _frame(TEST, TEST_G, REG, roles=ROLE)}}},
                                                 "sovereign-mainframe"), {"regulator_role_enabled": True}, ROOTS)
    op = mt.classify({"url": "http://o"}, _tier({"identity": {"trust_domain": TEST_G, "registry_name": "sbxalphaop"},
                                                 "federation": {"licence": {"certificate": TEST[2]}}}, "cloud-operator"), {}, ROOTS)
    eu = mt.classify({"url": "http://eu"}, _tier({"identity": {"trust_domain": PROD_G, "registry_name": "EU"},
                                                  "federation": {"licence": {"certificate": PROD[2]}}}, "sovereign-mainframe"), {}, ROOTS)
    return mt.with_operators([alpha, reg, op, eu])


def test_the_needs_meet_what_each_target_is():
    alpha, reg, op, eu = ts = _everyone()
    assert (alpha.key, reg.key, op.key, op.kind, op.parent) == ("sandbox-alpha", "sandbox-regulator", "sbxalphaop", "operator", "sandbox-alpha")
    assert mt.fits("regulator", reg, ts) == (True, "")
    ok, why = mt.fits("regulator", alpha, ts)
    assert not ok and why == "Sandbox Alpha is not a regulator frame: its licence carries no regulator role"
    ok, why = mt.fits("regulator", op, ts)
    assert not ok and why == "sbxalphaop is a cloud operator; this suite runs on a frame"
    assert mt.fits("sandbox", op, ts)[0] and mt.fits("sandbox-frame", alpha, ts)[0] and not mt.fits("sandbox-frame", op, ts)[0]
    assert mt.fits("sandbox-pair", alpha, ts)[0], "the regulator frame is a second sandbox frame beside Alpha"
    assert not mt.fits("sandbox-pair", alpha, [alpha, op, eu])[0]
    for need in mt.NEEDS_SENTENCE:
        ok, why = mt.fits(need, eu, ts)
        assert not ok and why.startswith("EU is not proven sandbox"), (need, why)
    assert not mt.fits("something-new", alpha, ts)[0]


def test_the_candidates_and_their_order(monkeypatch):
    monkeypatch.setenv(mt.EXTRA_TARGETS_ENV, "http://sandbox-r-registry:8000/, ")
    me = {"key": "eu", "role": "frame", "public_url": "https://eu.example.org"}
    peers = [{"key": "asia", "role": "frame", "public_url": "https://asia.example.org/"},
             {"key": "amsterdam", "role": "operator", "parent": "eu", "public_url": "https://amsterdam.example.org"}]
    got = mt.candidate_entries("http://sbx-alpha-registry:8000", me, peers, targets_itself=False)
    assert [(e["source"], e["url"]) for e in got] == [("configured", "http://sbx-alpha-registry:8000"), ("self", "https://eu.example.org"),
                                                    ("extra", "http://sandbox-r-registry:8000"), ("peer", "https://asia.example.org"),
                                                    ("peer", "https://amsterdam.example.org")]
    assert got[-1]["parent"] == "eu"
    itself = mt.candidate_entries("http://registry-test:8000", me, [], targets_itself=True)
    assert [e["source"] for e in itself] == ["configured", "extra"] and itself[0]["role"] == "frame", "a console that targets itself lists itself once"


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


class _Client:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    async def get(self, url):
        self.asked.append(url)
        if url not in self.pages:
            raise ConnectionError("no route")
        return _Resp(200, self.pages[url])


def test_discover_reads_each_candidate_at_its_own_address(monkeypatch):
    import asyncio
    monkeypatch.setenv(mt.TEST_GENESIS_ENV, TEST_G)
    a_card = {"identity": {"trust_domain": TEST_G, "registry_name": "Sandbox Alpha", "tier": "sovereign-mainframe"},
              "federation": {"licence": {"certificate": TEST[2]}}}
    r_card = {"identity": {"trust_domain": REG, "registry_name": "Sandbox Regulator", "tier": "sovereign-mainframe"},
              "federation": {"licence": {"certificate": _frame(TEST, TEST_G, REG, roles=ROLE)}}}
    pages = {"http://sbx-alpha:8000/.well-known/registry-card.json": a_card, "http://sbx-alpha:8000/api/v1/public/registry-config": {},
             "https://a.example/.well-known/registry-card.json": a_card, "https://a.example/api/v1/public/registry-config": {},
             "https://r.example/.well-known/registry-card.json": r_card,
             "https://r.example/api/v1/public/registry-config": {"regulator_role_enabled": True}}
    entries = [{"url": "http://sbx-alpha:8000", "source": "configured"}, {"url": "https://a.example", "source": "peer"},
               {"url": "https://r.example", "source": "peer"}, {"url": "https://gone.example", "source": "peer", "key": "gone"}]
    ts = asyncio.run(mt.discover(entries, _Client(pages)))
    assert [(t.key, t.source, t.url) for t in ts] == [("sandbox-alpha", "configured", "http://sbx-alpha:8000"),
                                                     ("sandbox-regulator", "peer", "https://r.example"), ("gone", "peer", "https://gone.example")], \
        "one registry read at two addresses is kept once, at the first (the configured one)"
    alpha, reg, gone = ts
    assert alpha.sandbox and reg.sandbox and reg.regulator and not alpha.regulator
    assert not gone.reachable and "did not answer (ConnectionError)" in gone.sandbox_why
    monkeypatch.setenv(mt.TEST_GENESIS_ENV, "another.example.org")
    ts = asyncio.run(mt.discover(entries, _Client(pages)))
    assert not any(t.sandbox for t in ts), "a test genesis no candidate publishes proves nothing"


def test_a_test_genesis_root_that_does_not_verify_proves_nothing():
    head, body, sig = TEST[2].split(".")
    bad_root = ".".join([head, body, ("A" if sig[0] != "A" else "B") + sig[1:]])
    ok, why = mt.sandbox_proof(_card(ALPHA, _frame(TEST, TEST_G, ALPHA)), {TEST_G: bad_root})
    assert not ok and "does not verify" in why, why


def test_an_expired_licence_proves_nothing():
    import datetime as dt
    gpriv, gkid, root = TEST
    _, fjwk, _ = _key()
    p = fl.build_payload(type_="frame", sub={"trust_domain": ALPHA, "name": ALPHA}, iss={"trust_domain": TEST_G, "name": TEST_G, "kid": gkid,
                         "licence": fl.licence_hash(root)}, plan="enterprise", network=TEST_G, key=fjwk, days=1,
                         now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3))
    ok, why = mt.sandbox_proof(_card(ALPHA, fl.sign_jws(p, gpriv, kid=gkid)), ROOTS)
    assert not ok and "expired" in why, why


def test_a_test_genesis_not_among_the_candidates_is_read_at_its_own_address(monkeypatch):
    import asyncio
    monkeypatch.setenv(mt.TEST_GENESIS_ENV, TEST_G)
    a_card = {"identity": {"trust_domain": TEST_G, "registry_name": "Sandbox Alpha"}, "federation": {"licence": {"certificate": TEST[2]}}}
    r_card = {"identity": {"trust_domain": REG, "registry_name": "Sandbox Regulator", "tier": "sovereign-mainframe"},
              "federation": {"licence": {"certificate": _frame(TEST, TEST_G, REG, roles=ROLE)}}}
    pages = {"http://registry-test:8000/.well-known/registry-card.json": r_card, "http://registry-test:8000/api/v1/public/registry-config": {},
             f"https://{TEST_G}/.well-known/registry-card.json": a_card}
    client = _Client(pages)
    (reg,) = asyncio.run(mt.discover([{"url": "http://registry-test:8000", "source": "configured"}], client))
    assert reg.sandbox and f"https://{TEST_G}/.well-known/registry-card.json" in client.asked
    forged = _genesis(TEST_G)                                                    # a genesis of the same name, another key
    r2 = {**r_card, "federation": {"licence": {"certificate": _frame(forged, TEST_G, REG), "chain": [forged[2]]}}}
    pages["http://registry-test:8000/.well-known/registry-card.json"] = r2
    (reg2,) = asyncio.run(mt.discover([{"url": "http://registry-test:8000", "source": "configured"}], _Client(pages)))
    assert not reg2.sandbox and "does not verify" in reg2.sandbox_why, "a chain that carries its own genesis proves nothing"
