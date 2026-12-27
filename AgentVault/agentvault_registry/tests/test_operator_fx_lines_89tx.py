"""89-TX: a standing operator gets its exchange route the way a new one does.

One function (cloud_provisioner.operator_fx_route) makes the lines for a new operator and for the verb that prints them
for a standing one (services/operator_fx_lines.py). The gateway's id follows the name the operator's peer row for this
network carries, which the card name does not always: where the two differ, an id taken from the card matches no row,
and the route's own lookup (_fx_route_find_active_peer) is what these tests ask.
"""
import ast
import asyncio
import inspect
import logging
from types import SimpleNamespace

import pytest

from agentvault_registry.config import settings
from agentvault_registry.routers import agent_locations, teg_integration
from agentvault_registry.services import cloud_provisioner as cp
from agentvault_registry.services import operator_fx_lines as verb

CARD = "Washington Registry (demonstration network)"
ROW = "Washington Registry"
TD = "washington.theprotocol.cloud"
DID = "did:theprotocol:11111111-2222-3333-4444-555555555555"


def route(card=CARD, row=ROW, declared=True, td=TD, did=DID, fx=True):
    return cp.operator_fx_route(td, card, row, declared, did, fx)


def found(rows, registry_id):
    """The route's own lookup over peer rows with these names."""
    peers = [SimpleNamespace(name=n, status="ACTIVE") for n in rows]
    return asyncio.run(teg_integration._fx_route_find_active_peer(verb._Rows(peers), registry_id))


# ── the shared function ──────────────────────────────────────────────────

def test_a_network_whose_names_are_one_writes_what_it_wrote_before():
    assert route("EU", "EU", td="eu.theprotocol.cloud").env_lines() == [
        "FX_ROUTE_ENABLED=true",
        "FX_ROUTE_GATEWAY_REGISTRY_ID=eu",
        f"FX_ROUTE_GATEWAY_ROUTER_DID={DID}",
        "FX_ROUTE_GATEWAY_TEG_ID=teg-layer-eu",
        "FX_ROUTE_GATEWAY_URL=https://eu.theprotocol.cloud:8443",
    ]


def test_the_gateway_id_follows_the_name_in_the_operators_row():
    r = route()
    assert (r.registry_id, r.teg_id) == ("washington-registry", "teg-layer-washington-registry")
    row = found([ROW], r.registry_id)
    assert row is not None and row.name == ROW


def test_control_an_id_taken_from_the_card_name_matches_no_row():
    reg = cp.derived_fx_gateway(TD, CARD, DID)[0]
    assert "(" in reg and found([ROW], reg) is None


def test_the_row_name_is_the_one_the_provisioner_writes():
    src = inspect.getsource(cp.provision_cloud_operator)
    call = next(n for n in ast.walk(ast.parse(inspect.cleandoc("if 1:\n" + src) if src.startswith(" ") else src))
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "operator_fx_route")
    assert [ast.unparse(a) for a in call.args][2:4] == ["BILATERAL_PEER_NAME", "peer_row_name_declared()"]
    assert "'{BILATERAL_PEER_NAME}'" in src, "the operator's row is written with that very name"


def test_the_provisioner_writes_no_route_line_of_its_own():
    src = inspect.getsource(cp.provision_cloud_operator)
    assert "FX_ROUTE_GATEWAY" not in src and "FX_ROUTE_ENABLED=" not in src
    assert "_fx.env_lines()" in src


def test_without_a_declared_row_name_the_card_name_is_used_and_it_says_so(caplog):
    with caplog.at_level(logging.WARNING, logger=cp.logger.name):
        r = route(row="Registry-A", declared=False)
    assert r.registry_id == cp.derived_fx_gateway(TD, CARD, DID)[0]
    assert sum("BILATERAL_PEER_NAME is not set" in m for m in caplog.messages) == 1


def test_without_a_declared_row_name_nothing_is_said_where_the_names_match(caplog):
    with caplog.at_level(logging.WARNING, logger=cp.logger.name):
        r = route("Sandbox Alpha", "Sandbox Alpha", declared=False, td="sandbox-a.theprotocol.cloud")
    assert r.registry_id == "sandbox-alpha" and not caplog.messages


@pytest.mark.parametrize("card,did", [(None, DID), ("", DID), (CARD, ""), (CARD, "  ")])
def test_a_network_that_cannot_name_itself_names_nothing(card, did):
    r = route(card, did=did)
    assert not r.named and r.env_lines() == [
        "FX_ROUTE_ENABLED=false", "FX_ROUTE_GATEWAY_REGISTRY_ID=", "FX_ROUTE_GATEWAY_ROUTER_DID=",
        "FX_ROUTE_GATEWAY_TEG_ID=",
    ]


def test_a_network_with_no_exchange_gives_its_operators_none():
    assert route(fx=False).env_lines()[0] == "FX_ROUTE_ENABLED=false"


@pytest.mark.parametrize("td,reg,teg,url,es,passport", [
    ("frame-b.x", "registry-frame-b", "teg-layer", "https://frame-b.x:8443", None, False),
    ("frame-c.x", "registry-frame-c", "teg-layer", "https://frame-c.x:8443", "https://events.theprotocol.cloud", True),
    ("agentvault.com", "registry-a", "teg-layer-a", None, None, True),
    ("", "registry-a", "teg-layer-a", None, None, True),
])
def test_the_three_older_branches_are_as_they_were(td, reg, teg, url, es, passport):
    r = route(td=td)
    assert (r.registry_id, r.teg_id, r.url, r.es_a_url, r.passport, r.enabled) == (reg, teg, url, es, passport, True)
    assert len(r.env_lines()) == (5 if url else 4)


# ── the verb ─────────────────────────────────────────────────────────────

class Db:
    """Answers the two reads the verb makes, and has no way to write."""

    def __init__(self, card=CARD, rows=None):
        self.card, self.rows, self.statements = card, rows, []
        if rows is None:
            self.rows = [SimpleNamespace(name="Texas", peer_type="cloud_operator", status="ACTIVE",
                                         base_url="https://texas.op.theprotocol.cloud:8443")]

    async def execute(self, statement):
        text = str(statement)
        self.statements.append(text)
        if "FROM registry_card" in text:
            # a real row holds the owner's own words: no identity block, so no name (the card is SERVED with federation_name)
            card = None if self.card is None else SimpleNamespace(card_json={"description": "a network", "display_name": self.card})
            return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: card))
        assert "peer_registries" in text
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self.rows)))


@pytest.fixture
def network(monkeypatch):
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", CARD)
    monkeypatch.setenv("FX_ROUTER_DID", DID)
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("BILATERAL_PEER_NAME", ROW)
    monkeypatch.setattr(cp, "BILATERAL_PEER_NAME", ROW)
    monkeypatch.setattr(cp, "TRUST_DOMAIN", TD)


def ask(db=None, operator="Texas", frames=None, partners=None):
    async def frames_of(base_url):
        if isinstance(frames, Exception):
            raise frames
        return [{"name": ROW, "status": "ACTIVE"}] if frames is None else frames

    async def partners_of():
        if isinstance(partners, Exception):
            raise partners
        return [{"teg_id": "teg-texas", "registry_id": "texas"}] if partners is None else partners

    return asyncio.run(verb.report(db or Db(), operator, frames_of=frames_of, partners_of=partners_of))


def test_the_verb_prints_what_a_new_operator_would_get(network):
    db = Db()
    r = ask(db)
    assert (r.code, r.lines) == (0, route().env_lines())
    assert any("found on the operator" in n for n in r.notes) and any("teg-texas" in n for n in r.notes)
    assert db.statements and all(s.startswith("SELECT") for s in db.statements)


def test_it_names_a_row_that_does_not_match(network):
    r = ask(frames=[{"name": "Washington", "status": "ACTIVE"}, {"name": ROW, "status": "INACTIVE"}])
    assert r.code == 1 and r.lines
    note = next(n for n in r.notes if n.startswith("MISSING on the operator"))
    assert "'washington-registry'" in note and "'Washington'" in note and "'Washington Registry'," not in note


def test_it_names_a_ledger_that_does_not_hold_the_operator(network):
    r = ask(partners=[{"teg_id": "teg-layer-test", "registry_id": "registry-test"}])
    assert r.code == 1 and r.lines
    assert any("MISSING on this network's ledger" in n and "teg-texas" in n for n in r.notes)


@pytest.mark.parametrize("held", ["teg-texas", "teg-layer-texas", "registry-texas"])
def test_the_ledger_knows_a_peer_under_each_of_its_ids(network, held):
    assert ask(partners=[{"teg_id": held, "registry_id": ""}]).code == 0


@pytest.mark.parametrize("which", ["frames", "partners"])
def test_what_cannot_be_checked_is_said(network, which):
    r = ask(**{which: RuntimeError("answered 502")})
    assert r.code == 1 and r.lines and any(n.startswith("COULD NOT CHECK") and "502" in n for n in r.notes)


@pytest.mark.parametrize("case", ["no router", "no name", "no exchange", "unknown", "inactive", "a network row"])
def test_no_line_where_there_is_no_route_to_give(network, monkeypatch, case):
    db, operator = Db(), "Texas"
    if case == "no router":
        monkeypatch.delenv("FX_ROUTER_DID")
    elif case == "no name":
        monkeypatch.delenv("REGISTRY_FEDERATION_NAME")
        monkeypatch.setattr(settings, "REGISTRY_NAME", "")
    elif case == "no exchange":
        monkeypatch.delenv("FX_ENABLED")
        monkeypatch.delenv("FX_ROUTE_ENABLED", raising=False)
    elif case == "unknown":
        operator = "Austin"
    elif case == "inactive":
        db.rows[0].status = "INACTIVE"
    else:
        db.rows[0].peer_type = "frame"
    r = ask(db, operator)
    assert (r.code, r.lines) == (2, []) and r.notes[0].startswith("no line: ")


def test_the_name_is_the_one_the_card_is_served_with_and_needs_no_stored_card(network):
    """A network's stored card need not hold its name, and may not exist at all: the served card takes it from the settings."""
    for db in (Db(), Db(card=None)):
        r = ask(db, "Texas")
        assert r.lines and "FX_ROUTE_ENABLED=true" in r.lines, r.notes


def test_stdout_carries_the_lines_and_nothing_else(monkeypatch, capsys):
    async def fake(operator):
        print("noise from a module")
        return verb.Report(code=1, lines=["FX_ROUTE_ENABLED=true"], notes=["MISSING on the operator: x"])

    monkeypatch.setattr(verb, "_run", fake)
    assert verb.main(["texas"]) == 1
    out, err = capsys.readouterr()
    assert out == "FX_ROUTE_ENABLED=true\n"
    assert "noise from a module" in err and "[operator-fx-lines] MISSING" in err


def test_the_operators_rows_are_read_from_its_public_topology(monkeypatch):
    asked = []

    async def get(client, base_url, path, **kw):
        asked.append((base_url, path))
        return SimpleNamespace(status_code=200, json=lambda: {"frames": [{"name": ROW, "status": "ACTIVE"}]})

    monkeypatch.setattr(agent_locations, "_crawl_get", get)
    rows = asyncio.run(verb._operator_frames("https://texas.op.theprotocol.cloud:8443"))
    assert rows == [{"name": ROW, "status": "ACTIVE"}]
    assert asked == [("https://texas.op.theprotocol.cloud", "/api/v1/public/topology")]


def test_the_ledger_is_only_read(monkeypatch):
    asked = []

    class Client:
        async def get(self, url, **kw):
            asked.append(url)
            return SimpleNamespace(status_code=200, json=lambda: {"partner_tegs": []})

    monkeypatch.setattr(teg_integration, "_get_teg_client", lambda: Client())
    assert asyncio.run(verb._ledger_partners()) == []
    assert asked and asked[0].endswith("/api/v1/cross-teg/config")
