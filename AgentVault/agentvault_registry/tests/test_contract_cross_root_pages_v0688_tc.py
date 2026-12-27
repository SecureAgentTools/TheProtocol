"""V0688 87-TC (7): the pages, lists and the partners page name the other network and count both directions.

  - a contract of this registry whose provider is on a partner network says `provider_home_root`, the root of that network, from the treaty it was
    agreed under; an ordinary contract says None;
  - a replica on the provider's registry says `home_network`: the root that the home registry's address belongs to, found in this registry's peer rows
    of frames of partner roots (the whole host decides); a registry of this network, or an address no partner row holds, says None;
  - the partners page counts, per root, the contracts of this registry with a provider over there that are not over yet (`here`) and the rooms
    that network keeps on this frame's ledger for its contracts (`there`).
"""
from __future__ import annotations

import types

import pytest

from agentvault_registry.routers import contracts_v2 as v2
from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import treaty_stamp
from tests.test_twoagent_g2_contract_relay import _run

STAMP = {"home_root": "partner-root.example", "host_root": "eu-root.example", "treaty": "t", "governing_policy": "p"}


def test_a_contract_with_a_provider_on_a_partner_network_names_its_root():
    out = v2._contract_out({"id": "c", "total_amount": 5, "cross_root": STAMP})
    assert out["provider_home_root"] == "partner-root.example" and out["total_amount"] == "5"


@pytest.mark.parametrize("stamp", [None, {}, "", "{}"])
def test_an_ordinary_contract_names_no_other_network(stamp):
    assert v2._contract_out({"id": "c", "cross_root": stamp})["provider_home_root"] is None


def test_the_stamp_may_come_as_text():
    import json
    assert v2._contract_out({"id": "c", "cross_root": json.dumps(STAMP)})["provider_home_root"] == "partner-root.example"


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows

    def scalar_one(self):
        return self.rows


class DB:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    async def execute(self, clause, params=None):
        self.sql.append((str(clause), params))
        return Rows(self.rows)


@pytest.fixture()
def peers(monkeypatch):
    seen = types.SimpleNamespace(root={"p1": "partner-root.example"})

    async def partner_root_of(db, row):
        return seen.root.get(row.name, "")
    monkeypatch.setattr(treaty_stamp, "partner_root_of", partner_root_of)
    return seen


def peer(name, url):
    return types.SimpleNamespace(name=name, base_url=url)


def test_a_replicas_home_is_named_by_the_root_of_the_partner_row_that_holds_its_address(peers):
    db = DB([peer("p0", "https://other.example"), peer("p1", "https://partner.example/api")])
    assert _run(cx.network_of_home(db, "https://partner.example")) == "partner-root.example"


def test_a_home_no_partner_row_holds_is_no_other_network(peers):
    db = DB([peer("p1", "https://partner.example")])
    assert _run(cx.network_of_home(db, "https://eu.example")) is None
    assert _run(cx.network_of_home(db, None)) is None and _run(cx.network_of_home(db, "")) is None


def test_a_partner_row_whose_root_is_not_on_the_list_names_none(peers):
    peers.root = {}
    assert _run(cx.network_of_home(DB([peer("p1", "https://partner.example")]), "https://partner.example")) is None


def test_only_the_rows_of_partner_frames_are_asked():
    db = DB([])
    _run(cx.network_of_home(db, "https://partner.example"))
    sql, _ = db.sql[0]
    assert "FROM peer_registries" in sql and "WHERE peer_registries.peer_type =" in sql


def test_no_row_is_read_for_a_home_that_names_nothing(peers):
    db = DB([peer("p1", "https://partner.example")])
    assert _run(cx.network_of_home(db, None)) is None and _run(cx.network_of_home(db, "")) is None and db.sql == []


class Mapped:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class ListDB:
    """Answers the list route's reads: the page it picks (V0689 89-CS), the contracts the agent is a party to, and the replicas of those held
    for another registry; every other read (parts, names, figures) finds nothing."""

    def __init__(self, contracts, replicas):
        self.contracts, self.replicas = contracts, replicas

    async def execute(self, clause, params=None):
        sql = str(clause)
        if "SELECT id, replica, paid, held, wants, created_at FROM w" in sql:
            return Mapped([{"id": c.get("id") or c["cid"], "replica": "cid" in c, "paid": None, "held": None, "wants": None, "created_at": None}
                           for c in self.contracts + self.replicas])
        if "FROM contracts WHERE id = ANY" in sql:
            return Mapped(self.contracts)
        if "r.cid = ANY" in sql:
            return Mapped(self.replicas)
        return Mapped([])


def test_the_list_names_the_network_of_a_replicas_home_and_of_a_contract_it_holds(monkeypatch):
    monkeypatch.setattr(v2, "_require_enabled", lambda: None)
    seen = []

    async def network(db, home):
        seen.append(home)
        return "partner-root.example"
    monkeypatch.setattr(v2, "_cx_network", network)
    replica = {"cid": "ctr_r", "home_registry": "https://partner.example", "client_did": "c", "provider_did": "p", "title": "T", "currency": "AVT",
               "total_amount": 5, "status": "agreed", "stale": False, "updated_at": None, "released_milestones": None}
    own = {"id": "ctr_o", "client_did": "c", "provider_did": "p", "total_amount": 7, "cross_root": STAMP, "status": "agreed"}
    out = _run(v2.my_contracts(role=None, status_f=None, limit=50, agent=types.SimpleNamespace(did="p"), db=ListDB([own], [replica])))
    by_id = {i["id"]: i for i in out["items"]}
    assert by_id["ctr_o"]["provider_home_root"] == "partner-root.example"
    assert by_id["ctr_r"]["replica"] is True and by_id["ctr_r"]["home_network"] == "partner-root.example" and seen == ["https://partner.example"]


def test_a_name_that_could_not_be_read_never_fails_a_list(monkeypatch):
    async def boom(db, home):
        raise RuntimeError("no")
    monkeypatch.setattr(cx, "network_of_home", boom)
    assert _run(v2._cx_network(None, "https://partner.example")) is None


def test_the_count_here_is_the_contracts_that_are_not_over_whatever_became_of_the_treaty():
    db = DB(3)
    assert _run(cx.count_here(db, "partner-root.example")) == 3
    sql, params = db.sql[0]
    assert "cross_root ->> 'home_root' = :r" in sql and "status IN ('agreed', 'in_progress', 'disputed')" in sql
    assert params == {"r": "partner-root.example"}


def test_the_partners_page_documents_both_counts():
    from agentvault_registry.routers import federation_licence as fed
    assert "contract_work" in fed.partners_status.__doc__ and "one for each milestone" in fed.partners_status.__doc__
    assert fl.PARTNER
