"""91-MT group 1: guildCrossRegistryBid's firm bid is refused for a bidder that is not in the organization it names
(earned_agent_public._firm_bid_refused, in lifecycle_earned_guild_cross_registry), and the peer frame is reached over the HTTP
road where no docker socket is mounted (_Peer.from_env).

After the run's own bid is listed at the peer, the same bidder bids again as the firm of an organization the run founds and
does not put it in: refused here, 403, "You are not a member of that organization"; right after, the peer's order lists the
same bids and the bidder's balance reads as before. A stand-in peer and registry keep the rule; each lie makes one part of it
false, and only the firm row turns red.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as E
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

XREG = E.GUILD_XREG
FIRM = ef.refusal_row(XREG, E.XBID_FIRM)


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    """The peer frame (an order, its bids) and this registry (the bidder's balance, the organizations the run founds)."""

    def __init__(self, lie: str = "", listed: bool = True):
        self.lie, self.listed = lie, listed
        self.bids, self.calls, self.orgs, self.deleted = [], [], [], []
        self.balance = "5.00"
        self.firm_asked = False

    # the peer, as _Peer reaches it
    async def rest(self, method, path, body=None, *, bearer="", form=False, timeout=30):
        if path == "/api/v1/auth/login":
            return 200, {"access_token": "dev-b"}
        if path == "/api/v1/public/registry-config":
            return 200, {"registry_name": "Peer Frame"}
        if path == "/api/v1/auth/agent/token":
            return 200, {"access_token": "jwt-poster"}
        if path == "/api/v1/teg/treasury/fund-agent":
            return 200, {"ok": True}
        if path == "/api/v1/guild/orders" and method == "POST":
            return 200, {"id": "gwo_1"}
        if path.startswith("/api/v1/agent-cards/discover"):
            return 200, {"items": [{"agent_did": "did:bidder", "is_bonded": True}]}
        if path == "/api/v1/guild/orders/gwo_1" and method == "GET":
            if self.lie == "unread" and self.firm_asked:
                return 503, {"detail": "busy"}
            return 200, {"bids": [dict(b) for b in self.bids]}
        return 200, {"ok": True}

    async def mcp(self, parse, tool, args, jwt):
        assert tool == "theprotocol_createAgent"
        return 200, {"did": "did:poster", "client_id": "c-poster", "client_secret": "s-poster"}

    # this registry, as the MCP calls reach it
    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createOrganization":
            self.orgs.append(args["name"])
            return True, _answer({"id": "org-run"}), "201"
        if tool == "theprotocol_deleteOrganization":
            self.deleted.append(args["org_id"])
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_getMyBalance":
            return True, _answer({"liquid_balance": self.balance}), "200"
        if tool == XREG:
            if not args.get("on_behalf_of_org_id"):          # the run's own bid
                if self.listed:
                    self.bids.append({"bidder_did": "did:bidder", "price": "0.01"})
                return True, _answer({"ok": True, "forwarded": True}), "200"
            self.firm_asked = True
            assert args["agent_jwt"] == "jwt-bidder" and args["on_behalf_of_org_id"] == "org-run", args
            if self.lie == "through":
                self.bids.append({"bidder_did": "did:bidder", "price": "0.01", "firm": "org-run"})
                return True, _answer({"ok": True, "forwarded": True}), "200"
            if self.lie == "words":
                return False, _answer({"error": "HTTP 403: Organization consent required"}), "403"
            if self.lie == "done":                         # refused in the right words, and yet a bid reached the peer
                self.bids.append({"bidder_did": "did:bidder", "price": "0.02"})
            if self.lie == "paid":                          # refused in the right words, and the bidder's balance moved
                self.balance = "4.99"
            return False, _answer({"error": "HTTP 403: You are not a member of that organization"}), "403"
        raise AssertionError(f"unexpected tool {tool}")


def _run(monkeypatch, world, *, peer=True):
    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def agent(self, dev, label=""):
            assert label == "bidder"
            return {"did": "did:bidder", "agent_jwt": "jwt-bidder", "owner_jwt": dev.get("access_token")}

        async def close(self):
            pass

    async def backstop(bag, parse, did, owner_jwt=None):
        return None

    async def db_one(bag, sql, params):
        return "Peer Frame", None

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(E, "_backstop", backstop)
    monkeypatch.setattr(E, "_db_one", db_one)
    monkeypatch.setattr(E._Peer, "from_env", classmethod(lambda cls: world if peer else None))
    monkeypatch.setattr(E.asyncio, "sleep", lambda *_a, **_k: asyncio.sleep(0))
    bag = SimpleNamespace(developer_jwt="admin-dev", developer_id="1", rpc_admin=None, flow_values={})
    outcomes = {}
    asyncio.run(E.lifecycle_earned_guild_cross_registry(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _ok(row):
    return row.get("healthy") is True and not row.get("skip_reason")


def test_the_firm_bid_of_a_bidder_outside_the_organization_is_refused_and_nothing_reaches_the_peer(monkeypatch):
    w = _World()
    out = _run(monkeypatch, w)
    assert _ok(out[XREG]), out[XREG]
    assert _ok(out[FIRM]), out[FIRM]
    assert w.orgs and w.deleted == ["org-run"], "the run founds its own organization and deletes it after"
    founded = [c for c in w.calls if c[0] == "theprotocol_createOrganization"]
    assert founded[0][2] == "admin-dev", "the organization is the run's own (its admin developer's)"
    assert len(w.bids) == 1, "only the run's own bid stands at the peer"


@pytest.mark.parametrize("lie, says", [("through", "expected 4xx, got 200"), ("words", "does not say"),
                                       ("done", "BUG-FIND"), ("paid", "BUG-FIND")])
def test_each_wrong_answer_turns_the_firm_row_red_and_no_other(monkeypatch, lie, says):
    out = _run(monkeypatch, _World(lie))
    row = out[FIRM]
    assert row["healthy"] is False and not row.get("skip_reason") and says in str(row.get("fail_reason")), row
    assert _ok(out[XREG]), "the run's own bid stays measured"


def test_a_peer_that_cannot_be_read_around_the_refusal_leaves_the_row_not_measured(monkeypatch):
    row = _run(monkeypatch, _World("unread"))[FIRM]
    assert row.get("healthy") is not True and "could not be read" in str(row.get("skip_reason")), row


def test_without_a_peer_or_a_listed_bid_the_firm_row_says_why(monkeypatch):
    out = _run(monkeypatch, _World(), peer=False)
    assert "needs the peer frame" in str(out[FIRM].get("skip_reason")), out[FIRM]
    unlisted = _World(listed=False)
    out = _run(monkeypatch, unlisted)
    assert out[XREG]["healthy"] is False and "NOT MEASURED" in str(out[FIRM].get("skip_reason")), out[FIRM]
    assert unlisted.calls and not [c for c in unlisted.calls if c[0] == "theprotocol_createOrganization"], \
        "no organization is founded when the run's own bid was not listed"


def test_the_peer_is_reached_over_the_http_road_where_no_socket_is_mounted(monkeypatch):
    from agentvault_registry.api_tests import http_road
    monkeypatch.setenv("API_TEST_FED_B_CONTAINER", "nt1b-registry")
    monkeypatch.setattr(E.os.path, "exists", lambda p: False)               # no docker socket in this process
    monkeypatch.setattr(http_road, "registry_base", lambda c: ("http://nt1b-registry:8000", "its own name resolves"))
    peer = E._Peer.from_env()
    assert peer is not None and peer.container == "nt1b-registry"
    monkeypatch.setattr(http_road, "registry_base", lambda c: (None, "no road"))
    assert E._Peer.from_env() is None, "neither a road nor a socket: no peer"
    monkeypatch.setattr(E.os.path, "exists", lambda p: p == "/var/run/docker.sock")
    assert E._Peer.from_env() is not None, "the socket is the second way"
    monkeypatch.delenv("API_TEST_FED_B_CONTAINER")
    assert E._Peer.from_env() is None
