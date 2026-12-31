"""V0690 90-GW: what a registry says about the tasks of the others (the "Network" page's answers).

  - the board names each registry that did not answer, and the others' rows still come; a registry without a Guild is not one;
  - one task of another registry is read through the home, with its text; a registry that sends none shows that it sent none;
  - a refusal of the host reaches the agent in the host's own words and status, with the host's name beside it; an answer that was
    lost is not told as a refusal.
No database: the other registry is a fake client. Red before: no `silent`, no route for one task, "Host registry returned ...".
"""
import json
import types

import httpx
import pytest

from agentvault_registry.routers import guild

NORTH, SOUTH, WEST = ({"base_url": f"https://{n}.example", "name": f"{n.title()} Registry", "peer_type": "frame"}
                      for n in ("north", "south", "west"))
OID = "gwo_" + "ab" * 12


class _Peers:
    """What each host answers, by the host's name: (status, body), a text body, or an exception to raise."""

    def __init__(self):
        self.says, self.asked, self.params = {}, [], []

    def client(self, site, **_kw):
        peers = self

        class _C:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, headers=None, params=None):
                peers.params.append(params)
                return peers.answer(url)

            async def post(self, url, json=None, headers=None):
                return peers.answer(url)
        return _C()

    def answer(self, url):
        self.asked.append(url)
        said = self.says[url.split("//")[1].split(".")[0]]
        if isinstance(said, BaseException):
            raise said
        status, body = said
        text = body if isinstance(body, str) else json.dumps(body)
        return types.SimpleNamespace(status_code=status, json=lambda: json.loads(text), text=text)


@pytest.fixture
def peers(monkeypatch):
    fake = _Peers()
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(guild.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: fake.client(site))
    monkeypatch.setattr(guild, "_fed_client_config", lambda url: ({}, {}))

    async def _rows(db, route=None):
        return [NORTH, SOUTH, WEST]

    async def _none(db, peers_):
        return {}

    async def _resolve(db, url, *, route=None):
        row = next(p for p in (NORTH, SOUTH, WEST) if p["base_url"] == url)
        return guild.PeerAddress(url, row)

    async def _reputation(db, did):
        return 0.5
    monkeypatch.setattr(guild, "_active_peers", _rows)
    monkeypatch.setattr(guild._gcr, "open_to_us", _none)
    monkeypatch.setattr(guild, "_resolve_peer_url", _resolve)
    monkeypatch.setattr(guild, "_agent_reputation", _reputation)
    guild._net_cache.update(at=None, data=None)
    yield fake
    guild._net_cache.update(at=None, data=None)


def _row(oid=OID, **kw):
    return {"id": oid, "title": "Translate", "bounty": 9, "status": "open", "required_skills": [], **kw}


async def test_a_registry_that_did_not_answer_is_named_and_the_others_still_come(peers):
    peers.says = {"north": (200, {"orders": [_row()]}), "south": httpx.ConnectTimeout("late"), "west": (500, {"detail": "boom"})}
    said = await guild.network_board(db=None)
    assert [o["id"] for o in said["orders"]] == [OID] and said["peers_polled"] == 3
    assert [(s["host"], s["name"]) for s in said["silent"]] == [(SOUTH["base_url"], "South Registry"), (WEST["base_url"], "West Registry")]
    assert all(s["asked_at"].endswith("+00:00") for s in said["silent"])
    assert (await guild.network_board(db=None))["silent"] == said["silent"]            # the kept answer says it too


async def test_a_registry_without_a_guild_is_not_a_silent_one(peers):
    peers.says = {"north": (503, {"detail": "The Guild is disabled on this registry"}), "south": (404, {"detail": "Not Found"}),
                  "west": (200, {"orders": []})}
    assert (await guild.network_board(db=None))["silent"] == []


async def test_a_task_for_one_organizations_agents_is_left_off(peers):
    peers.says = {"north": (200, {"orders": [_row("gwo_" + "cd" * 12, required_skills=["for-org:o1"]), _row()]}),
                  "south": (200, {"orders": []}), "west": (200, {"orders": []})}
    assert [o["id"] for o in (await guild.network_board(db=None))["orders"]] == [OID]


FULL = {"id": OID, "status": "open", "title": "Translate", "bounty": 9, "currency": "AVT", "stake_required": None, "min_reputation": None,
        "poster_did": "did:theprotocol:north:p", "deadline": None, "spec": "Both ways.", "required_skills": ["translation"],
        "intended_worker_did": None, "bid_count": 2, "poster_name": "Harbor Texts", "poster_org_name": None, "poster_paid": 4,
        "test": {"kind": "attested", "checker": "agent", "checker_name": "Ada", "verdict_within_hours": 72}}


async def _one(peers_, said, at=NORTH["base_url"], oid=OID):
    peers_.says = {"north": said}
    return await guild.network_board_order(at=at, order_id=oid, db=None, actor={"kind": "developer"})


async def test_one_task_of_another_registry_comes_with_its_text(peers):
    got = await _one(peers, (200, {**FULL, "room_id": "r1", "cross_root": {"a": 1}, "spec": "x" * 9000,
                                   "test": {**FULL["test"], "params": {"secret": 1}}}))
    order = got["order"]
    assert order["spec"] == "x" * 8000 and order["required_skills"] == ["translation"] and order["bid_count"] == 2
    assert order["poster_name"] == "Harbor Texts" and order["poster_paid"] == 4 and order["test"] == FULL["test"]
    assert not {"room_id", "cross_root"} & set(order)
    assert (got["host_registry"], got["host_name"]) == (NORTH["base_url"], "North Registry")
    assert peers.asked == [f"{NORTH['base_url']}/api/v1/federation/guild/orders/{OID}"]
    assert peers.params == [{"quote": "true"}], "90-GD: the one-task read asks for the exchange a payment would go through"


async def test_a_registry_that_sends_no_text_shows_that_it_sent_none(peers):
    older = {k: FULL[k] for k in ("id", "status", "title", "bounty", "currency", "stake_required", "min_reputation", "poster_did",
                                  "deadline")}
    order = (await _one(peers, (200, older)))["order"]
    assert "spec" not in order and "test" not in order and order["title"] == "Translate"
    none = (await _one(peers, (200, {**older, "spec": None, "test": None})))["order"]
    assert none["spec"] is None and none["test"] is None                               # sent, and empty


@pytest.mark.parametrize("bad", ["gwo_12/../x", "x", "gwo_" + "z" * 24])
async def test_an_order_id_that_is_none_is_refused_before_any_call(peers, bad):
    with pytest.raises(guild.HTTPException) as e:
        await guild.network_board_order(at=NORTH["base_url"], order_id=bad, db=None, actor={"kind": "developer"})
    assert e.value.status_code == 404 and peers.asked == []


NAMED = {"name": "North Registry", "host": NORTH["base_url"]}


@pytest.mark.parametrize("said,status,body", [
    ((404, {"detail": "Order not found"}), 404, {"detail": "Order not found", "refused_by": NAMED}),
    (httpx.ConnectError("refused"), 503, {"detail": "Failed to reach host registry: refused",
                                          "no_answer_from": {**NAMED, "may_have_it": False}}),
    (httpx.ReadTimeout("late"), 503, {"detail": "Failed to reach host registry: late",
                                      "no_answer_from": {**NAMED, "may_have_it": False}})])     # a read sends nothing to keep
async def test_one_task_that_cannot_be_read_says_which_registry(peers, said, status, body):
    got = await _one(peers, said)
    assert got.status_code == status and json.loads(got.body) == body


class _Db:
    async def execute(self, *a, **k):
        return types.SimpleNamespace(first=lambda: None, scalar=lambda: None)

    async def commit(self):
        pass

    async def rollback(self):
        pass


async def _bid(peers_, said):
    peers_.says = {"north": said}
    body = guild.GuildCrossRegistryProxyIn(target_registry_url=NORTH["base_url"], order_id=OID, action="bid", price=3.0)
    return await guild.guild_cross_registry_proxy(body, agent=types.SimpleNamespace(did="did:theprotocol:eu:me"), db=_Db())


@pytest.mark.parametrize("status,body,detail", [
    (409, {"detail": "This task is not open"}, "This task is not open"),
    (403, {"detail": {"message": "Not the worker", "code": "x"}}, "Not the worker"),
    (502, "bad gateway", "bad gateway. We keep asking."),     # 91-BD: it may have taken the bid; the home asks
    (422, {"detail": [{"msg": "price"}]}, '[{"msg": "price"}]')])
async def test_a_refusal_comes_in_the_hosts_words(peers, status, body, detail):
    got = await _bid(peers, (status, body))
    assert got.status_code == status
    assert json.loads(got.body) == {"detail": detail, "refused_by": NAMED}


@pytest.mark.parametrize("lost,detail,may_have_it", [
    (httpx.ConnectError("refused"), "Failed to reach host registry: refused", False),
    (httpx.ConnectTimeout("late"), "Failed to reach host registry: late", False),
    (httpx.ReadTimeout("late"), "No answer from the host registry: we do not know yet whether your bid arrived. We keep asking.", True)])
async def test_a_lost_answer_is_not_told_as_unreached(peers, lost, detail, may_have_it):
    got = await _bid(peers, lost)
    assert got.status_code == 503
    assert json.loads(got.body) == {"detail": detail, "no_answer_from": {**NAMED, "may_have_it": may_have_it}}
