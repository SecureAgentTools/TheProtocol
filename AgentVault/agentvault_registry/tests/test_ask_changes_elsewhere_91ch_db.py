"""V0691 91-CH: a round of changes for a worker on another registry (here a partner network, the hardest case). It opens only
where the worker's registry says that it takes rounds; the words and the date travel to it; its answer comes back through that
registry. The worker's home side and the provider's copy of a contract are held here too.

The two registries' routes are real (tests/_treaty_guild, tests/_treaty_contracts); the other registry answers what the test
tells it. A REAL Postgres database it may wipe (ORGS_TEST_DB); skipped without it."""
import datetime as dt
import json
import os

import pytest

# the skip stands under this file's own name: the peer module below skips at its import, and CI counts a skip by the file it names
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import COURIER, contract_world, delivered, relay  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)
from tests._treaty_guild import NEIGHBOUR, THEIRS, WORKER, guild_world  # noqa: E402,F401  (fixture and names)
from agentvault_registry.services import contract_views, contract_xframe, guild_remote_work, step_notices  # noqa: E402

NOTICE = "/api/v1/federation/guild/notice"
COMMAND = "/api/v1/federation/contract-command"
WORDS = "Name the sources."
ELSEWHERE_ORDER = "gwo_0123456789abcdef01234567"


def _until(days: int = 4) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


def _takes_rounds(w, yes: bool = True) -> None:
    w.there.says[COURIER] = {**w.there.says[COURIER], "steps": ["test", "rounds"] if yes else ["test"]}
    w.there.says[NOTICE] = {"ok": True}


async def _order_delivered(w) -> str:
    oid = await g.post(w)
    await g.award(w, oid, await g.bid(w, oid))
    await g.submit(w, oid)
    return oid


async def _one(w, sql: str, **values):
    async with w.mk() as db:
        row = (await db.execute(text(sql), values)).mappings().first()
    return dict(row) if row else None


async def _order(w, oid: str):
    return await _one(w, "SELECT status, again_by, again_until, round_no FROM guild_work_orders WHERE id = :o", o=oid)


async def _rounds(w, work: str) -> int:
    return (await _one(w, "SELECT count(*) AS n FROM work_steps WHERE work = :work", work=work))["n"]


def _notices(w, kind: str):
    return [a["body"] for a in w.there.asked_for(NOTICE) if a["body"].get("kind") == kind]


async def _ask(w, oid: str, status: int = 200, until: str = ""):
    return await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/changes", {"words": WORDS, "until": until or _until()}, status=status)


async def test_an_orders_round_opens_only_where_the_workers_registry_takes_rounds(contract_world):
    w = contract_world
    oid = await _order_delivered(w)
    w.there.says[NOTICE] = {"ok": True}
    said = await _ask(w, oid, status=409)            # its courier names no `rounds`
    assert "takes no round of changes yet" in said["detail"] and "Nothing was sent" in said["detail"]
    assert await _order(w, oid) == {"status": "submitted", "again_by": None, "again_until": None, "round_no": 0}
    assert await _rounds(w, oid) == 0 and _notices(w, "changes_asked") == []
    courier = w.there.says[COURIER]
    w.there.says[COURIER] = (500, {"detail": "broken"})
    assert "could not be asked" in (await _ask(w, oid, status=503))["detail"]
    assert await _rounds(w, oid) == 0
    w.there.says[COURIER] = courier
    _takes_rounds(w)
    until = _until()
    assert (await _ask(w, oid, until=until))["round"] == 1
    assert (await _order(w, oid))["again_by"] == "payer" and await _rounds(w, oid) == 1
    [notice] = _notices(w, "changes_asked")
    assert notice["worker_did"] == WORKER and notice["feedback"] == WORDS
    assert dt.datetime.fromisoformat(notice["again_until"]) == dt.datetime.fromisoformat(until)


async def test_the_workers_registry_says_that_the_delivery_stays(contract_world):
    w = contract_world
    oid = await _order_delivered(w)
    _takes_rounds(w)
    await _ask(w, oid)
    door = f"/api/v1/federation/guild/orders/{oid}/changes/stays"
    await g.there(w, "POST", door, {"worker_did": NEIGHBOUR}, status=403)          # not the awarded worker
    assert (await _order(w, oid))["again_by"] == "payer"
    out = await g.there(w, "POST", door, {"worker_did": WORKER})
    assert out["answer"] == "stays" and (await _order(w, oid))["again_by"] is None
    assert (await _one(w, "SELECT answer, answered_by FROM work_steps WHERE work = :work", work=oid)) == {"answer": "stays", "answered_by": WORKER}
    said = await g.there(w, "POST", door, {"worker_did": WORKER}, status=409)
    assert said["detail"] == "No changes are asked for at the moment."


async def test_more_time_reaches_a_worker_elsewhere_whatever_its_registry_takes(contract_world):
    w = contract_world
    oid = await _order_delivered(w)
    _takes_rounds(w)
    await _ask(w, oid)
    _takes_rounds(w, False)
    until = _until(9)
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/more-time", {"until": until})
    [notice] = _notices(w, "more_time")
    assert dt.datetime.fromisoformat(notice["again_until"]) == dt.datetime.fromisoformat(until)


async def test_a_contracts_round_opens_only_where_the_providers_registry_takes_rounds_and_its_answer_is_relayed(contract_world):
    w = contract_world
    cid = await delivered(w)
    path = f"/api/v1/contracts/v2/{cid}/milestones/1/changes"
    part = "SELECT again_by, round_no FROM contract_milestones WHERE contract_id = :c AND seq = 1"
    said = await g.here(w, "POST", path, {"words": WORDS, "until": _until()}, status=409)
    assert "takes no round of changes yet" in said["detail"]
    assert await _one(w, part, c=cid) == {"again_by": None, "round_no": 0} and await _rounds(w, cid) == 0
    _takes_rounds(w)
    await g.here(w, "POST", path, {"words": WORDS, "until": _until()})
    assert await _one(w, part, c=cid) == {"again_by": "payer", "round_no": 1}
    async with w.mk() as db:
        copy = (await contract_views.agreed_of(db, cid))["parts"][0]
    assert copy["again_by"] == "payer" and copy["round_no"] == 1
    assert [(c["round"], c["words"], c["answer"]) for c in copy["changes"]] == [(1, WORDS, None)]
    out = await relay(w, cid, "changes.stays", payload={"seq": 1}, key=f"xfr-{cid}-changes.stays-1")
    assert out["applied"] is True
    assert await _one(w, part, c=cid) == {"again_by": None, "round_no": 1}
    async with w.mk() as db:
        copy = (await contract_views.agreed_of(db, cid))["parts"][0]
    assert "again_by" not in copy and copy["changes"][0]["answer"] == "stays"


async def test_this_registry_says_that_it_takes_rounds(contract_world):
    w = contract_world
    said = await g.there(w, "GET", COURIER)
    assert "rounds" in said["steps"] and "changes.stays" in said["actions"]


async def test_a_workers_home_tells_it_the_words_and_the_date(contract_world, monkeypatch):
    w = contract_world
    lines = []

    async def _line(db, did, line, key, before_commit=None):
        lines.append((did, line))
        await before_commit()
        await db.commit()
        return True
    from agentvault_registry.services import guild_thread
    monkeypatch.setattr(guild_thread, "post_notice", _line)
    async with w.mk() as db:
        await guild_remote_work.record_bid(db, order_id=ELSEWHERE_ORDER, host_url=THEIRS, host_name="pframe", partner=True,
                                           bidder_did=NEIGHBOUR, price=5, title="Translate a page")
        await db.commit()
    until = _until()
    out = await g.there(w, "POST", NOTICE, {"order_id": ELSEWHERE_ORDER, "kind": "changes_asked", "worker_did": NEIGHBOUR,
                                            "feedback": WORDS, "again_until": until, "seq": 5, "title": "Translate a page"})
    assert out["notified"] is True
    event, dids, data = w.hooks[-1]
    assert event == "guild.changes_asked" and dids == [NEIGHBOUR] and data["feedback"] == WORDS and data["until"] == until
    [(did, line)] = lines
    assert did == NEIGHBOUR and line.startswith("The poster asks for changes on") and "or say that it stays" in line
    assert WORDS not in line


async def test_a_workers_home_names_the_new_date_of_work_whose_network_was_off(contract_world, monkeypatch):
    w = contract_world        # 91-SC: the webhook a worker of another network gets carries `until`, as one here does
    lines = []

    async def _line(db, did, line, key, before_commit=None):
        lines.append((did, line))
        await before_commit()
        await db.commit()
        return True
    from agentvault_registry.services import guild_thread
    monkeypatch.setattr(guild_thread, "post_notice", _line)
    async with w.mk() as db:
        await guild_remote_work.record_bid(db, order_id=ELSEWHERE_ORDER, host_url=THEIRS, host_name="pframe", partner=True,
                                           bidder_did=NEIGHBOUR, price=5, title="Translate a page")
        await db.commit()
    until = _until()
    out = await g.there(w, "POST", NOTICE, {"order_id": ELSEWHERE_ORDER, "kind": "dates_moved", "worker_did": NEIGHBOUR,
                                            "again_until": until, "seq": 5, "title": "Translate a page"})
    assert out["notified"] is True
    event, dids, data = w.hooks[-1]
    assert event == "guild.dates_moved" and dids == [NEIGHBOUR] and data["until"] == until
    [(did, line)] = lines
    assert did == NEIGHBOUR and "network that holds it was off" in line and "New date: " in line


async def test_the_workers_registry_carries_stays_to_the_host(contract_world):
    w = contract_world
    door = f"/api/v1/federation/guild/orders/{ELSEWHERE_ORDER}/changes/stays"
    w.there.says[door] = {"ok": True, "order_id": ELSEWHERE_ORDER, "answer": "stays"}
    out = await g.here(w, "POST", "/api/v1/guild/cross-registry/proxy",
                       {"target_registry_url": THEIRS, "order_id": ELSEWHERE_ORDER, "action": "stays"}, agent=NEIGHBOUR)
    assert out["answer"] == "stays"
    [call] = w.there.asked_for(door)
    assert call["body"] == {"worker_did": NEIGHBOUR}


async def test_the_providers_copy_says_that_changes_are_asked_and_not_that_a_test_failed(contract_world, monkeypatch):
    heard = []

    async def _deliver(db, did, code, facts, key, line=True):
        heard.append((did, code, facts.get("until"), facts.get("again_until"), key))
    monkeypatch.setattr(step_notices, "deliver", _deliver)
    until = _until()
    part = {"seq": 1, "status": "submitted", "delivery": 1, "again_until": until}
    base = {"cid": "ctr_copy1", "provider_did": NEIGHBOUR, "title": "Survey", "total_amount": "10", "currency": "ECU"}
    contract_xframe._notify_opened_parts({**base, contract_xframe.AGREED: {"parts": [{**part, "again_by": "payer", "round_no": 2}]}})
    await g._idle()
    contract_xframe._notify_opened_parts({**base, contract_xframe.AGREED: {"parts": [{**part, "again_by": "test"}]}})
    await g._idle()
    later = _until(9)          # the client gave more time in the same round: a new line, with the new date
    contract_xframe._notify_opened_parts({**base, contract_xframe.AGREED: {"parts": [{**part, "again_until": later, "again_by": "payer",
                                                                                     "round_no": 2}]}})
    await g._idle()
    key = lambda by: "st-ctr_copy1-round1-2-" + "".join(c for c in by if c.isdigit())[:12]
    assert heard == [(NEIGHBOUR, "C15", until, None, key(until)), (NEIGHBOUR, "C4f", None, until, "st-ctr_copy1-open1-1"),
                     (NEIGHBOUR, "C15", later, None, key(later))]


async def test_stays_on_a_copy_goes_to_the_contracts_home_under_the_rounds_number(contract_world):
    w = contract_world
    cid = "ctr_0123456789abcdef01234567"
    home = (await _one(w, "SELECT name FROM peer_registries WHERE base_url = :u", u=THEIRS))["name"]     # a copy names its home by the peer's name
    async with w.mk() as db:
        await db.execute(text(
            "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, status, seq, currency, total_amount, digest, payload) "
            "VALUES (:c, :h, :cl, :pr, 'in_progress', 3, 'ECU', 10, 'not-checked-here', CAST(:p AS JSONB))"),
            {"c": cid, "h": home, "cl": WORKER, "pr": NEIGHBOUR,
             "p": json.dumps({"agreed": {"parts": [{"seq": 1, "status": "submitted", "delivery": 1, "round_no": 2}]}})})
        await db.commit()
    w.there.says[COMMAND] = {"ok": True, "cid": cid, "action": "changes.stays", "applied": True, "answer": "stays"}
    out = await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/changes/stays", {}, agent=NEIGHBOUR)
    assert out["answer"] == "stays"
    [call] = w.there.asked_for(COMMAND)
    assert call["body"]["action"] == "changes.stays" and call["body"]["payload"] == {"seq": 1}
    assert call["body"]["idempotency_key"] == f"xfr-{cid}-changes.stays-1-2"
