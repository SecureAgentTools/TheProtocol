"""V0680 80-MT: the MCP tester finds its sandbox pair through the TARGET's own federation.

EU's nightly tester refused the federation suite with 409 target_does_not_fit (2026-11-30, 80-FS): the suite needs a sandbox pair, and
the candidates were the configured target, the console, MCP_TESTER_TARGETS and the CONSOLE's own federation peers. On EU those peers
are production's, so Sandbox Beta was never a candidate, though Sandbox Alpha's own federation lists it.
Now, when the console is not the target and the configured target is a proven sandbox frame, the target's own federation registries
(its public registry-config `peers`, the manifest shape the console reads for itself) are candidates too, each through the same sandbox
gate as the first. One that is not proven sandbox is never a candidate, whatever the target lists. Real Ed25519 certificates, minted now.
RED before: discover() read no target's federation (the pair test refused, a target's production peer could not be told apart).
    python3 -m pytest agentvault_registry/tests/test_mcp_tester_target_pair_80mt.py -q
"""
from __future__ import annotations

import asyncio

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.routers import mcp_tester as router
from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import mcp_tester_targets as mt

TEST_G, PROD_G, BETA, PRODF = "sandbox-a.example.org", "eu.example.org", "sandbox-b.example.org", "asia.example.org"


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(td):
    priv, jwk, kid = _key()
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": td}, iss={"trust_domain": td, "name": td, "kid": kid, "licence": None},
                         plan="genesis", network=td, key=jwk)
    return priv, kid, fl.sign_jws(p, priv, kid=kid)


def _frame(g, gtd, td):
    gpriv, gkid, root = g
    _, fjwk, _ = _key()
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": td}, iss={"trust_domain": gtd, "name": gtd, "kid": gkid,
                         "licence": fl.licence_hash(root)}, plan="research", network=gtd, key=fjwk)
    return fl.sign_jws(p, gpriv, kid=gkid)


def _card(td, name, cert, tier="sovereign-mainframe"):
    return {"identity": {"trust_domain": td, "registry_name": name, "tier": tier}, "federation": {"licence": {"certificate": cert}}}


TEST = _genesis(TEST_G)
PROD = _genesis(PROD_G)


class _Resp:
    def __init__(self, body):
        self.status_code, self._b = 200, body

    def json(self):
        return self._b


class _Client:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    async def get(self, url):
        self.asked.append(url)
        if url not in self.pages:
            raise ConnectionError("no route")
        return _Resp(self.pages[url])


ALPHA_URL, EU_URL, BETA_URL, PRODF_URL = "http://sbx-alpha:8000", "https://eu.example.org", "https://sandbox-b.example.org", "https://asia.example.org"


def _peer(key, url, role="frame"):
    return {"key": key, "name": key, "role": role, "parent": None, "public_url": url}


def _pages(alpha_peers, alpha_card=None):
    """EU's console beside Sandbox Alpha (the configured target, the test genesis itself); Beta licensed by the test genesis; ASIA by
    production's. Alpha's public registry-config lists `alpha_peers`."""
    card = alpha_card or _card(TEST_G, "Sandbox Alpha", TEST[2])
    return {f"{ALPHA_URL}/.well-known/registry-card.json": card,
            f"{ALPHA_URL}/api/v1/public/registry-config": {"self": _peer("sandbox-alpha", f"https://{TEST_G}"), "peers": alpha_peers},
            f"{EU_URL}/.well-known/registry-card.json": _card(PROD_G, "EU", PROD[2]),
            f"{EU_URL}/api/v1/public/registry-config": {"peers": []},
            f"{BETA_URL}/.well-known/registry-card.json": _card(BETA, "Sandbox Beta", _frame(TEST, TEST_G, BETA)),
            f"{BETA_URL}/api/v1/public/registry-config": {},
            f"{PRODF_URL}/.well-known/registry-card.json": _card(PRODF, "ASIA", _frame(PROD, PROD_G, PRODF)),
            f"{PRODF_URL}/api/v1/public/registry-config": {}}


# EU's console: the configured target (Alpha), the console itself, no further address, the console's own peers (production's)
CONSOLE_ENTRIES = [{"url": ALPHA_URL, "source": "configured"}, {"url": EU_URL, "source": "self", "role": "frame"}]


def _discover(pages, monkeypatch, entries=CONSOLE_ENTRIES, **kw):
    monkeypatch.setenv(mt.TEST_GENESIS_ENV, TEST_G)
    client = _Client(pages)
    return asyncio.run(mt.discover(list(entries), client, **kw)), client


def test_a_console_beside_the_target_finds_the_targets_peer_as_the_pair(monkeypatch):
    ts, _ = _discover(_pages([_peer("sandbox-beta", BETA_URL)]), monkeypatch, from_target=True)
    by = {t.key: t for t in ts}
    alpha, beta = by["sandbox-alpha"], by.get("sandbox-beta")
    assert beta is not None, f"Sandbox Beta, in Alpha's own federation, is not a candidate (listed: {sorted(by)})"
    assert beta.source == "target-peer" and beta.sandbox and beta.kind == "frame" and beta.url == BETA_URL
    assert mt.fits("sandbox-pair", alpha, ts) == (True, "")


def test_CONTROL_without_the_targets_federation_the_pair_is_not_found(monkeypatch):
    """The old reading (the console's own peers only) refuses exactly as EU's nightly did."""
    ts, client = _discover(_pages([_peer("sandbox-beta", BETA_URL)]), monkeypatch, from_target=False)
    alpha = next(t for t in ts if t.key == "sandbox-alpha")
    assert mt.fits("sandbox-pair", alpha, ts) == (False, "no second sandbox frame is listed beside Sandbox Alpha")
    assert f"{BETA_URL}/.well-known/registry-card.json" not in client.asked


def test_a_production_frame_in_the_targets_list_is_never_a_candidate(monkeypatch):
    ts, _ = _discover(_pages([_peer("asia", PRODF_URL)]), monkeypatch, from_target=True)
    keys = [t.key for t in ts]
    assert "asia" not in keys, f"a production frame the target lists became a candidate: {keys}"
    alpha = next(t for t in ts if t.key == "sandbox-alpha")
    assert mt.fits("sandbox-pair", alpha, ts) == (False, "no second sandbox frame is listed beside Sandbox Alpha")
    ts, _ = _discover(_pages([_peer("asia", PRODF_URL), _peer("sandbox-beta", BETA_URL)]), monkeypatch, from_target=True)
    assert [t.key for t in ts if t.source == "target-peer"] == ["sandbox-beta"], "only the sandbox one of the two is kept"


def test_a_target_not_proven_sandbox_has_its_federation_left_unread(monkeypatch):
    prod_alpha = _card(PRODF, "Sandbox Alpha", _frame(PROD, PROD_G, PRODF))           # the configured target, licensed by production
    ts, client = _discover(_pages([_peer("sandbox-beta", BETA_URL)], alpha_card=prod_alpha), monkeypatch, from_target=True)
    assert not any(t.source == "target-peer" for t in ts)
    assert f"{BETA_URL}/.well-known/registry-card.json" not in client.asked, "a production target's federation is not read for candidates"


def test_a_peer_the_console_already_lists_is_read_once(monkeypatch):
    entries = CONSOLE_ENTRIES + [{"url": BETA_URL, "source": "peer", "role": "frame"}]
    ts, client = _discover(_pages([_peer("sandbox-beta", BETA_URL)]), monkeypatch, entries=entries, from_target=True)
    assert [t.source for t in ts if t.key == "sandbox-beta"] == ["peer"]
    assert client.asked.count(f"{BETA_URL}/.well-known/registry-card.json") == 1


def test_an_unreadable_peer_of_the_target_is_not_a_candidate(monkeypatch):
    ts, client = _discover(_pages([_peer("gone", "https://gone.example.org")]), monkeypatch, from_target=True)
    assert "https://gone.example.org/.well-known/registry-card.json" in client.asked, "the peer was asked"
    assert not any(t.source == "target-peer" for t in ts), [(t.key, t.source, t.url) for t in ts]


def test_the_router_reads_the_targets_federation_only_when_it_is_not_its_own_target(monkeypatch):
    import agentvault_registry.core.federation_view as fv
    import agentvault_registry.core.frame_posture as fp
    seen = []

    async def manifest():
        return {"self": {"key": "eu", "role": "frame", "public_url": EU_URL}, "peers": []}

    async def fake_discover(entries, client, **kw):
        seen.append(kw.get("from_target"))
        return []
    monkeypatch.setattr(fv, "manifest_now", manifest)
    monkeypatch.setattr(mt, "discover", fake_discover)
    for itself in (False, True):
        monkeypatch.setattr(fp, "targets_itself", lambda url, _v=itself: _v)
        asyncio.run(router._tester_targets(force=True))
    assert seen == [True, False]


# ── the target's own peers count for the pair's fit ONLY ──────────────────────────────────────────────────────────────────────────
# The console keeps offering exactly what it offered before: a sandbox registry the target federates with may hold data a tester run
# must never write to (the guided tours' demo data on Gallery and Sandbox Regulator), and widening what the tester targets is a separate
# decision, not this change's.
FED = "flow_federation_suite_complete"


def _console(monkeypatch, alpha_peers):
    """The old reading (from_target=False) and the new one (True) of the same console beside Sandbox Alpha; the router reads the new."""
    old, _ = _discover(_pages(alpha_peers), monkeypatch, from_target=False)
    new, _ = _discover(_pages(alpha_peers), monkeypatch, from_target=True)

    async def targets(force=False):
        return new
    monkeypatch.setattr(router, "_tester_targets", targets)
    monkeypatch.setattr(router, "_require_admin", lambda dev: None)
    return old, new


def test_the_pickers_list_beside_its_target_equals_the_old_list(monkeypatch):
    old, new = _console(monkeypatch, [_peer("sandbox-beta", BETA_URL), _peer("sandbox-gallery", "https://gone.example.org")])
    assert any(t.source == "target-peer" for t in new), "the new reading holds the target's peer (or this test proves nothing)"
    body = asyncio.run(router.list_targets(refresh=False, current_developer=object()))
    rows = [(r["key"], r["source"], r["url"]) for r in body["targets"]]
    assert rows == [(t.key, t.source, t.url) for t in old], rows
    alpha = next(r for r in body["targets"] if r["key"] == "sandbox-alpha")
    assert alpha["offers"][FED] == {"fits": True, "why": ""}, "the row it does show fits the federation suite: the pair is found"


def test_the_fit_still_finds_the_pair_and_a_run_goes_to_the_configured_target(monkeypatch):
    _console(monkeypatch, [_peer("sandbox-beta", BETA_URL)])
    t = asyncio.run(router._choose_target(FED, None))
    assert (t.key, t.source) == ("sandbox-alpha", "configured")


def test_a_run_naming_a_registry_of_the_targets_federation_is_refused(monkeypatch):
    import pytest
    from fastapi import HTTPException
    _console(monkeypatch, [_peer("sandbox-beta", BETA_URL)])
    with pytest.raises(HTTPException) as e:
        asyncio.run(router._choose_target(FED, "sandbox-beta"))
    assert e.value.status_code == 404 and "unknown_target" in e.value.detail and "sandbox-beta" not in e.value.detail.split("lists:")[1]
