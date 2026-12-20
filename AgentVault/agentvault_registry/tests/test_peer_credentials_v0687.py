"""V0687 87-TG: core/peer_credentials, the one place that says what a call to another registry carries, and the source tree held to it.

  - the peer row decides: a registry of this network gets the internal headers the caller names, a registry of a partner network and an address without
    a row get none;
  - a call to a partner's registry is refused unless the treaty's list of routes names it, the same list that says what a partner may ask here;
  - the two header names are written in that module, and by the files named here, which call this registry's own store, its own parent or itself.

The callers are driven in tests/test_peer_credentials_v0687_db.py.
"""
from __future__ import annotations

import ast
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentvault_registry.core import mtls_auth, peer_credentials as pc
from agentvault_registry.identity import svid_client
from agentvault_registry.routers import teg_integration as ti

SRC = Path(pc.__file__).resolve().parents[1]
LICENCE, SECRET, SPIFFE = "X-Federation-License", "X-Federation-Secret", "X-Federation-SPIFFE-ID"


def _row(name="sister", kind="frame", url="https://sister.our.test:8443", state="licensed", **more):
    return SimpleNamespace(name=name, peer_type=kind, base_url=url, licence_state=state, trust_domain=None, status="ACTIVE", **more)


OURS = _row()
THEIRS = _row("partner", "partner", "https://frame.partner.test:8443", "partner")


@pytest.fixture(autouse=True)
def here(monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "key")
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", "secret")
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: "spiffe://us/registry")
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda url: url)
    monkeypatch.setattr(pc, "_WARNED", {})


# --- what a row says --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind, state, partner", [
    ("partner", "partner", True), ("partner", "draining", True), ("partner", None, True), ("Partner", "", True), ("partner", "revoked", True),
    ("frame", "partner", True), ("frame", "draining", True),                      # the verdict says it before the row is typed
    ("frame", "licensed", False), ("cloud_operator", None, False), ("direct_peer", None, False), ("discovered", "unlicensed", False),
])
def test_a_partner_is_known_by_its_type_or_its_verdict(kind, state, partner):
    row = _row("x", kind, state=state)
    as_mapping = {"name": "x", "peer_type": kind, "licence_state": state}
    for said in (row, as_mapping, pc.PeerAddress("https://x", row), pc.facts_of(row)):
        assert pc.is_partner(said) is partner, said


def test_nothing_is_assumed_about_a_row_that_does_not_say_its_type():
    for said in (None, "https://x", SimpleNamespace(name="x", base_url="https://x"), {"name": "x"}, pc.PeerAddress("https://x")):
        assert pc.facts_of(said) is None and pc.is_partner(said) is False and pc.partner_refusal(said) is None


def test_an_address_is_a_string_that_carries_its_row():
    address = pc.PeerAddress("https://frame.partner.test:8443/", THEIRS)
    assert address == "https://frame.partner.test:8443/" and address.partner and address.peer.name == "partner"
    assert address.at("/a") == "https://frame.partner.test:8443/a" and address.at("/a").partner
    assert not isinstance(address + "/a", pc.PeerAddress), "a concatenation is a plain string again: no row, so no headers"
    assert pc.PeerAddress(None).peer is None and pc.PeerAddress(None) == ""


# --- the headers ------------------------------------------------------------------------------------------------------------------------------


def _sent(which, row=OURS, **kw):
    return pc.peer_headers(pc.PeerAddress(row.base_url, row), which, **kw)


def test_a_registry_of_this_network_gets_what_its_caller_names(monkeypatch):
    pair = {SECRET: "secret", SPIFFE: "spiffe://us/registry"}
    assert _sent(pc.LICENCE) == {LICENCE: "key"}
    assert _sent(pc.SECRET) == pair
    assert _sent(pc.EITHER) == {LICENCE: "key"}
    assert _sent(pc.BOTH) == {LICENCE: "key", **pair}
    assert _sent(pc.SECRET, spiffe_id="spiffe://us/other") == {SECRET: "secret", SPIFFE: "spiffe://us/other"}
    monkeypatch.delenv("FEDERATION_LICENSE_KEY")
    assert _sent(pc.EITHER) == pair and _sent(pc.BOTH) == pair and _sent(pc.LICENCE) == {}


def test_an_unset_value_is_left_out_or_sent_empty(monkeypatch):
    for name in ("FEDERATION_LICENSE_KEY", "FEDERATION_INTERNAL_SECRET"):
        monkeypatch.delenv(name)
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: None)
    for which in (pc.SECRET, pc.EITHER, pc.BOTH):
        assert _sent(which) == {} and _sent(which, blanks=True) == {SECRET: "", SPIFFE: ""}
    assert _sent(pc.LICENCE, blanks=True) == {}, "the licence key is never sent empty"


@pytest.mark.parametrize("which", [pc.LICENCE, pc.SECRET, pc.EITHER, pc.BOTH])
def test_a_partner_and_an_address_without_a_row_get_none(which, caplog):
    with caplog.at_level(logging.WARNING, logger=pc.logger.name):
        assert _sent(which, THEIRS, blanks=True) == {} and caplog.records == [], "a partner is nothing to warn about"
        for to in ("https://sister.our.test:8443", pc.PeerAddress("https://sister.our.test")):
            assert pc.peer_headers(to, which, blanks=True) == {}
    assert [r.getMessage() for r in caplog.records] == ["[peer-call] no peer row for sister.our.test: certificate only"]


def test_the_line_comes_back_after_an_hour(monkeypatch, caplog):
    now = [100.0]
    monkeypatch.setattr(pc.time, "monotonic", lambda: now[0])
    with caplog.at_level(logging.WARNING, logger=pc.logger.name):
        for at in (100.0, 3699.0, 3701.0):
            now[0] = at
            pc.peer_headers("https://nobody.example.org", pc.BOTH)
    assert len(caplog.records) == 2


# --- the row behind an address ----------------------------------------------------------------------------------------------------------------


def test_the_row_is_found_by_host_and_a_port_decides_between_two():
    rows = [OURS, THEIRS, _row("other", url="https://sister.our.test:9443")]
    assert pc.row_of_host("https://sister.our.test:8443/path", rows) is OURS
    assert pc.row_of_host("https://sister.our.test:9443", rows) is rows[2]
    assert pc.row_of_host("https://SISTER.our.test", rows) is OURS, "no port of either: the first"
    assert pc.row_of_host("https://frame.partner.test", rows) is THEIRS
    for nobody in ("https://our.test", "https://sister.our.test.example.org", "", None, "sister.our.test", "https://[broken"):
        assert pc.row_of_host(nobody, rows) is None, nobody


def test_where_two_rows_share_a_host_a_partners_counts_first():
    ours = _row(url="https://shared.example.org:8443")
    theirs = _row("partner", "partner", "https://shared.example.org:9443", "partner")
    assert pc.row_of_host("https://shared.example.org", [ours, theirs]) is theirs
    assert pc.row_of_host("https://shared.example.org:8443", [ours, theirs]) is ours, "the port says which"


def test_the_row_is_found_through_the_dials_own_remap(monkeypatch):
    inside = {"https://sister.our.test": "https://sister-nginx:8443", "https://sister.our.test:8443": "https://sister-nginx:8443"}
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda url: inside.get(url, url))
    assert pc.row_of_host("https://sister-nginx:8443", [THEIRS, OURS]) is OURS
    assert pc.row_of_host("https://sister-nginx", [THEIRS, OURS]) is OURS


# --- what the treaty does not carry -----------------------------------------------------------------------------------------------------------


def test_the_refusal_names_the_registry_and_what_was_asked():
    assert pc.partner_refusal(OURS, "chat") is None
    assert pc.partner_refusal(THEIRS, "chat") == ("partner is a registry of another network, and the treaty with it does not carry chat. "
                                                  "Nothing was sent.")
    refusal = pc.PartnerRefusal(pc.partner_refusal(THEIRS))
    assert refusal.status_code == 403 and "does not carry this" in refusal.detail


def test_a_call_to_a_partner_and_a_partners_call_here_read_one_list(monkeypatch):
    """What a partner may ask here is what this registry may ask there, with every act off, and with one switched on."""
    monkeypatch.setattr(mtls_auth, "_PARTNER_TRUST_DOMAINS", frozenset({"frame.partner.test"}))
    always = sorted(mtls_auth.PARTNER_FEDERATION_ROUTES) + [("HEAD", "/.well-known/registry-card.json"), ("get", "/.well-known/registry-card.json/?x=1")]
    never = [("POST", "/.well-known/registry-card.json"), ("HEAD", "/api/v1/federation/audit-read"), ("GET", "/api/v1/federation/audit-read"),
             ("POST", "/api/v1/federation/guild/stake"), ("GET", "/api/v1/federation/guild/board"), ("POST", "/api/v1/federation/agora-order")]
    audit = ("POST", "/api/v1/federation/audit-read")
    for mode, served in (("", False), ("off", False), ("closing", True), ("on", True)):
        monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", mode)
        for route, carried in [(r, True) for r in always] + [(r, False) for r in never] + [(audit, served)]:
            assert (pc.partner_refusal(THEIRS, route=route) is None) is carried, (mode, route)
            assert (mtls_auth.treaty_scope_refusal_for_td("frame.partner.test", *route) is None) is carried, (mode, route)


# --- the source tree --------------------------------------------------------------------------------------------------------------------------

# Who writes one of the two headers, by file and function: the one place for a peer, and those whose call goes to no peer. A new one belongs here only
# when it calls this registry's own store, its own parent or itself; a call to a peer takes its headers from core/peer_credentials.
WRITERS = {
    "core/peer_credentials.py": {"peer_headers"},
    # this registry's own event store
    "event_emitter.py": {"_auth_headers"},
    "background_tasks/reactor_base.py": {"backstop_client_config"},
    "background_tasks/saga_timeout_checker.py": {"_find_settled_transfer_ids"},
    # an operator's own parent
    "background_tasks/fiat_routed_local_reconciler.py": {"_reconcile_one"},
    "email_utils.py": {"relay_send"},
    "routers/fiat_onramp.py": {"_create_operator_routed_checkout"},
    "routers/operator_portal_actions.py": {"_call_parent"},
    "services/agent_spire.py": {"_proxy_headers"},
    # this registry itself
    "routers/cloud_operators.py": {"provision_cloud"},
    "mcp/tools_developer.py": {"rotate_federation_license_self"},
    # the tester
    "routers/admin_api_test.py": {"test_endpoint"},
    "api_tests/auth_manager.py": {"get_headers"},
    "api_tests/federation/test_sync.py": {"test_peer_health"},
    "api_tests/federation/test_disputes.py": {"<module>"},
}
NAMES = {LICENCE.lower(), SECRET.lower()}


def _writes(tree: ast.AST):
    """(function, line) of every place that writes one of the header names: a string that is one of them, unless it is read (the argument of a .get(), one
    side of a comparison) or describes a header a route accepts (alias= or name= of a declared header, "name" of a described one)."""
    read = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                read.update(id(a) for a in node.args[:1])
            read.update(id(k.value) for k in node.keywords if k.arg in ("alias", "name"))
        elif isinstance(node, ast.Dict):
            read.update(id(v) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "name")
        elif isinstance(node, ast.Compare):
            for side in (node.left, *node.comparators):
                read.update(id(n) for n in ast.walk(side))

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and child.value.strip().lower() in NAMES and id(child) not in read:
                yield function, child.lineno
            yield from visit(child, inside)
    return list(visit(tree, "<module>"))


def test_the_reader_tells_a_write_from_a_read():
    def found(code):
        return [f for f, _ in _writes(ast.parse(code))]
    assert found("def a():\n    h = {'X-Federation-License': k}") == ["a"]
    assert found("async def b():\n    h['x-federation-secret'] = s") == ["b"]
    assert found("def c():\n    h.update({'X-Federation-Secret': s})\n    def d():\n        h.setdefault('X-Federation-License', k)") == ["c", "d"]
    assert found("H = 'X-Federation-License'") == ["<module>"], "a name for the header is a write: it is used somewhere"
    assert found("def e(r):\n    return r.headers.get('x-federation-license'), Header(None, alias='X-Federation-License')") == []
    assert found("def f(h):\n    return {k: v for k, v in h.items() if k.lower() != 'x-federation-secret'}, 'x-federation-license' in h") == []
    assert found("def g():\n    return 'the X-Federation-License header', {'in': 'header', 'name': 'X-Federation-License'}") == []


def test_the_header_names_are_written_in_one_place():
    seen = {}
    for path in sorted(SRC.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if not any(n in source.lower() for n in NAMES):
            continue
        for function, line in _writes(ast.parse(source)):
            seen.setdefault(str(path.relative_to(SRC)), set()).add(function)
    assert seen == WRITERS, {k: (sorted(seen.get(k, ())), sorted(WRITERS.get(k, ()))) for k in sorted({*seen, *WRITERS}) if seen.get(k) != WRITERS.get(k)}
