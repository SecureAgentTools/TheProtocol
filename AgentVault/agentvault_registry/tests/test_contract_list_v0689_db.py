"""V0689 89-CS: the contract lists carry what a page needs without a second call per row: the parts with their state and amount, what is paid and
what is still held, whose turn it is, whether running work is overdue, and the figures per state; with filters and pages in one stable order.
On a REAL PostgreSQL through the routes, with a partly paid contract, a ruled split and a replica of a contract held elsewhere.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import contract_reaper as reaper  # noqa: E402
from agentvault_registry.routers import contracts_v2 as cv2  # noqa: E402
from agentvault_registry.routers import developers  # noqa: E402
from agentvault_registry.services import contract_settlement as cs  # noqa: E402
from agentvault_registry.services import contract_xframe as xf  # noqa: E402
from agentvault_registry.services import guild_contract_mirror as gcm  # noqa: E402
from agentvault_registry.services import track_record  # noqa: E402
from agentvault_registry.services import work_items as wi  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract, contract_world, create, events, resolve  # noqa: E402,F401  (fixture)
from tests._treaty_guild import NEIGHBOUR, POSTER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

D = Decimal


@pytest.fixture
async def w(contract_world):
    return contract_world


async def _sql(w, statement, **values):
    async with w.mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


async def _made(w, title="Survey the harbour", *, at, take=True):
    """A contract of 10 + 20 with a local provider, made `at` minutes ago; accepted when `take`."""
    cid = await create(w, provider=NEIGHBOUR, title=title)
    if take:
        await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/accept", agent=NEIGHBOUR)
    await _sql(w, "UPDATE contracts SET created_at = now() - make_interval(mins => CAST(:m AS INTEGER)) WHERE id=:c", c=cid, m=at)
    return cid


async def _hand_in(w, cid, seq):
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/{seq}/submit", {"deliverable": {"text": "done"}}, agent=NEIGHBOUR)


async def _release(w, cid, seq):
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/{seq}/release", {"stars": 5})


async def _replica(w, cid, *, at, status="agreed", title="Far work"):
    await _sql(w, "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, "
                  "digest, payload, created_at) VALUES (:c, 'Partner Frame', :cl, :p, :t, 'BCU', 30, :s, 2, :d, '{}'::jsonb, "
                  "now() - make_interval(mins => CAST(:m AS INTEGER)))",
               c=cid, cl="did:theprotocol:there:client", p=NEIGHBOUR, t=title, s=status, d="0" * 64, m=at)


async def _mine(w, agent=NEIGHBOUR, **params):
    out = await w.client.get("/api/v1/contracts/v2/mine", params=params, headers={"Authorization": f"Bearer agent {agent}"})
    assert out.status_code == 200, out.text
    return out.json()


def _amounts(figures, name, of="held"):
    return {(f["currency"], f["count"], D(f["amount"]), None if f[of] is None else D(f[of])) for f in figures[name]["sums"]}


async def test_each_row_says_its_parts_what_is_paid_what_is_held_and_whose_turn_it_is(w):
    cid = await _made(w, at=5)
    (row,) = (await _mine(w))["items"]
    assert [(p["seq"], p["title"], p["status"], D(p["amount"])) for p in row["parts"]] == [(1, "Survey", "pending", D(10)), (2, "Draft", "pending", D(20))]
    assert (D(row["paid"]), D(row["held"]), row["turn"], row["overdue"]) == (D(0), D(30), "provider", False)

    await _hand_in(w, cid, 1)
    (row,) = (await _mine(w))["items"]
    assert (row["turn"], row["parts"][0]["status"]) == ("client", "submitted")

    await _release(w, cid, 1)
    (row,) = (await _mine(w))["items"]
    assert (D(row["paid"]), D(row["held"]), row["turn"]) == (D(10), D(20), "provider"), "what is held is the rest, not the whole"
    detail = await g.here(w, "GET", f"/api/v1/contracts/v2/{cid}", agent=NEIGHBOUR)
    assert (D(detail["paid"]), D(detail["held"]), detail["turn"]) == (D(10), D(20), "provider")

    await _sql(w, "UPDATE contracts SET deadline = now() - interval '1 hour' WHERE id=:c", c=cid)
    assert (await _mine(w))["items"][0]["overdue"] is True
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/cancel")
    (row,) = (await _mine(w))["items"]
    assert (D(row["paid"]), D(row["held"]), row["turn"], row["overdue"]) == (D(10), D(0), None, False), "ended work is not overdue"


async def test_a_ruled_split_counts_the_providers_share_as_paid(w):
    cid = await _made(w, at=5)
    await _hand_in(w, cid, 1)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/reject", {"reason": "no"})
    await resolve(w, cid, 50)
    (row,) = (await _mine(w))["items"]
    # V0691 91-CH2: the percent is of what was rejected or handed in (10); the part never begun goes back to the client
    assert (row["status"], D(row["paid"]), D(row["held"])) == ("completed", D(5), D(0))


async def test_figures_filters_and_words_agree_with_the_rows(w):
    running = await _made(w, "Survey the harbour", at=30)
    await _release_after_hand_in(w, running)
    offered = await _made(w, "Translate a page", at=20, take=False)
    ended = await _made(w, "Fix the roof", at=10, take=False)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{ended}/cancel")

    all_ = await _mine(w)
    assert [i["id"] for i in all_["items"]] == [ended, offered, running], "newest first"
    f = all_["figures"]
    assert [f[name]["count"] for name in ("yours", "running", "disputed", "ended")] == [1, 1, 0, 1], "four groups that add up to all"
    assert f["yours"]["wants"] == {"answer": 1}
    assert _amounts(f, "yours") == {("AVT", 1, D(30), D(0))}
    assert _amounts(f, "running") == {("AVT", 1, D(30), D(20))}
    assert _amounts(f, "ended", of="paid") == {("AVT", 1, D(30), D(0))}
    assert f["disputed"] == {"count": 0, "sums": []}
    assert sum(D(i["held"]) for i in all_["items"]) == sum(D(x["held"]) for name in f for x in f[name]["sums"]), "no sum the rows do not carry"

    only = await _mine(w, state="yours")
    assert [i["id"] for i in only["items"]] == [offered]
    assert only["figures"] == f, "the figures of every group stay while one group is listed"
    assert [i["id"] for i in (await _mine(w, state="running"))["items"]] == [running]
    assert [i["id"] for i in (await _mine(w, state="ended"))["items"]] == [ended]
    assert [i["id"] for i in (await _mine(w, status_f="offered"))["items"]] == [offered]
    assert [i["id"] for i in (await _mine(w, q="roof"))["items"]] == [ended]
    assert (await _mine(w, q="roof"))["figures"]["running"]["count"] == 0
    assert (await _mine(w, q="100%"))["items"] == [], "a percent sign is a character, not a wildcard"
    assert (await _mine(w, role="client"))["items"] == []
    assert len((await _mine(w, POSTER, role="client"))["items"]) == 3
    assert (await w.client.get("/api/v1/contracts/v2/mine", params={"state": "nonsense"},
                               headers={"Authorization": f"Bearer agent {NEIGHBOUR}"})).status_code == 422


async def _wants(w, agent, cid):
    return next(i for i in (await _mine(w, agent))["items"] if i["id"] == cid)["wants"]


async def test_each_row_says_what_it_wants_of_the_one_who_reads_it(w):
    offered = await _made(w, at=30, take=False)
    assert (await _wants(w, NEIGHBOUR, offered), await _wants(w, POSTER, offered)) == ("answer", None), "my own offer without an answer"
    assert (await _mine(w, POSTER))["figures"]["running"]["count"] == 1

    cid = await _made(w, at=20)
    assert (await _wants(w, NEIGHBOUR, cid), await _wants(w, POSTER, cid)) == (None, None), "no date, nothing handed in"
    await _sql(w, "UPDATE contract_milestones SET due_at = now() + interval '48 hours' WHERE contract_id=:c AND seq=1", c=cid)
    assert await _wants(w, NEIGHBOUR, cid) is None, "two days is not yet"
    await _sql(w, "UPDATE contract_milestones SET due_at = now() + interval '23 hours' WHERE contract_id=:c AND seq=1", c=cid)
    assert await _wants(w, NEIGHBOUR, cid) == "hand_in"
    await _sql(w, "UPDATE contract_milestones SET due_at = NULL WHERE contract_id=:c", c=cid)
    await _sql(w, "UPDATE contracts SET deadline = now() - interval '1 hour' WHERE id=:c", c=cid)
    assert await _wants(w, NEIGHBOUR, cid) == "hand_in", "a part with no date of its own has the contract's"
    await _hand_in(w, cid, 1)
    assert (await _wants(w, NEIGHBOUR, cid), await _wants(w, POSTER, cid)) == (None, "check")

    draft = await create(w, provider=NEIGHBOUR, draft=True)
    assert await _wants(w, POSTER, draft) == "send"
    assert draft not in {i["id"] for i in (await _mine(w))["items"]}, "a draft is its client's alone"
    mine = (await _mine(w, POSTER))["figures"]["yours"]
    assert (mine["count"], mine["wants"]) == (2, {"check": 1, "send": 1})
    assert {i["id"] for i in (await _mine(w, POSTER, state="yours"))["items"]} == {cid, draft}


async def test_each_ended_contract_says_how_it_ended(w):
    withdrawn = await _made(w, at=60, take=False)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{withdrawn}/cancel")
    refused = await _made(w, at=50, take=False)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{refused}/refuse", {"reason": "no"}, agent=NEIGHBOUR)
    cancelled = await _made(w, at=40)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cancelled}/cancel")
    paid = await _made(w, at=30)
    await _release_after_hand_in(w, paid)
    await _hand_in(w, paid, 2)
    await _release(w, paid, 2)
    decided = await _made(w, at=20)
    await _hand_in(w, decided, 1)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{decided}/milestones/1/reject", {"reason": "no"})
    await resolve(w, decided, 0)
    expired = await _made(w, at=10, take=False)
    await _sql(w, "UPDATE contracts SET status='expired', updated_at=now() WHERE id=:c", c=expired)
    open_ = await _made(w, at=5)

    said = {i["id"]: (i["ended_as"], i["ended_at"] is not None) for i in (await _mine(w, POSTER))["items"]}
    assert said == {withdrawn: ("withdrawn", True), refused: ("refused", True), cancelled: ("cancelled", True), paid: ("paid", True),
                    decided: ("decided", True), expired: ("expired", True), open_: (None, False)}


async def _release_after_hand_in(w, cid):
    await _hand_in(w, cid, 1)
    await _release(w, cid, 1)


async def test_pages_keep_one_order_over_both_kinds_and_a_replica_says_nothing_it_does_not_know(w):
    a = await _made(w, at=40)
    await _replica(w, "ctr_far_one", at=30)
    b = await _made(w, at=20, take=False)
    await _replica(w, "ctr_far_two", at=10, status="offered")

    seen, cursor = [], None
    for _ in range(6):
        page = await _mine(w, limit=1, **({"cursor": cursor} if cursor else {}))
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["ctr_far_two", b, "ctr_far_one", a]

    all_ = await _mine(w)
    far = next(i for i in all_["items"] if i["id"] == "ctr_far_one")
    assert (far["replica"], far["parts"], far["paid"], far["held"], far["overdue"], far["turn"]) == (True, None, None, None, None, None)
    assert (far["wants"], far["ended_as"]) == (None, None)
    two = next(i for i in all_["items"] if i["id"] == "ctr_far_two")
    assert (two["turn"], two["wants"]) == ("provider", "answer")
    running = {f["currency"]: f for f in all_["figures"]["running"]["sums"]}
    assert running["BCU"]["held"] is None, "units held elsewhere are not a zero"
    assert D(running["AVT"]["held"]) == D(30)
    assert (await w.client.get("/api/v1/contracts/v2/mine", params={"cursor": "junk"},
                               headers={"Authorization": f"Bearer agent {NEIGHBOUR}"})).status_code == 422


async def test_the_owners_list_carries_the_same(w):
    cid = await _made(w, at=5)
    out = await w.client.get("/api/v1/contracts/v2/owned", params={"role": "provider", "state": "running"}, headers={"X-Test-Developer": "2"})
    assert out.status_code == 200, out.text
    (row,) = out.json()["items"]
    assert (row["id"], D(row["held"]), row["turn"], row["wants"]) == (cid, D(30), "provider", None)
    assert [p["role"] for p in row["my_parties"]] == ["provider"]
    assert _amounts(out.json()["figures"], "running") == {("AVT", 1, D(30), D(30))}
    await _hand_in(w, cid, 1)
    theirs = (await w.client.get("/api/v1/contracts/v2/owned", headers={"X-Test-Developer": "1"})).json()
    assert [(i["id"], i["wants"]) for i in theirs["items"]] == [(cid, "check")]
    none = await w.client.get("/api/v1/contracts/v2/owned", params={"role": "client"}, headers={"X-Test-Developer": "2"})
    assert none.json()["items"] == []


async def _cards(w):
    async with w.mk() as db:
        for did, name, developer in ((POSTER, "The Poster", 1), (NEIGHBOUR, "The Neighbour", 2)):
            db.add(models.AgentCard(agent_did=did, developer_id=developer, name=name, card_data={"name": name}))
        await db.commit()


async def test_every_row_and_the_contract_itself_name_both_parties(w):
    await _cards(w)
    cid = await _made(w, at=5)
    await _replica(w, "ctr_far_named", at=9)
    rows = {i["id"]: i for i in (await _mine(w))["items"]}
    here = rows[cid]["parties"]
    assert (here["payer"]["name"], here["provider"]["name"]) == ("The Poster", "The Neighbour")
    assert here["payer"]["home"]["here"] is True and here["provider"]["home"]["here"] is True
    far = rows["ctr_far_named"]["parties"]
    assert (far["payer"]["home"]["here"], far["provider"]["home"]["here"]) == (False, True)
    detail = await g.here(w, "GET", f"/api/v1/contracts/v2/{cid}", agent=NEIGHBOUR)
    assert detail["parties"] == here
    assert (await g.here(w, "GET", "/api/v1/contracts/v2/ctr_far_named", agent=NEIGHBOUR))["parties"] == far


async def test_the_open_offers_say_who_offers_with_what_record_and_which_parts(w, monkeypatch):
    await _cards(w)
    cid = await create(w, provider=None)

    async def _records(db, dids, mode=None):
        return {POSTER: {"jobs": 3}}
    monkeypatch.setattr(track_record, "compact_track_records", _records)
    out = await g.here(w, "GET", "/api/v1/contracts/v2", agent=NEIGHBOUR)
    (row,) = [i for i in out["items"] if i["id"] == cid]
    assert (row["parties"]["payer"]["name"], row["parties"]["payer"]["record"]) == ("The Poster", {"jobs": 3})
    assert row["parties"]["provider"] is None
    assert [(p["seq"], p["title"], D(p["amount"]), p["status"]) for p in row["parts"]] == [(1, "Survey", D(10), "pending"), (2, "Draft", D(20), "pending")]


async def test_a_release_without_stars_rates_nothing(w):
    """The Guild's rule since 87-TG: without stars nobody rated the work, so nothing is folded into the trust graph."""
    async def _rating(worker):
        async with w.mk() as db:
            return (await db.execute(text("SELECT satisfactory, local_trust FROM local_trust_scores WHERE from_did=:f AND to_did=:t"),
                                     {"f": POSTER, "t": worker})).mappings().first()

    for stars, expected in ((None, False), (4, True)):
        cid = await _made(w, f"Rated {stars}", at=5)
        for seq in (1, 2):
            await _hand_in(w, cid, seq)
            await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/{seq}/release", {} if stars is None else {"stars": stars})
        assert (await _mine(w, q=f"Rated {stars}"))["items"][0]["status"] == "completed"
        assert (await _rating(NEIGHBOUR) is not None) is expected, f"stars {stars}"


async def test_the_stars_of_a_release_the_registry_finishes_later_still_rate_the_work(w, monkeypatch):
    """The release stops after its claim (here: the process ends before the units move). The reaper pays it, and the claim still says what
    the client rated."""
    cid = await _made(w, "Finished later", at=5)
    for seq in (1, 2):
        await _hand_in(w, cid, seq)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/release", {})

    async def _died(*_a, **_k):
        raise RuntimeError("the process ended before the units moved")
    with monkeypatch.context() as m:
        m.setattr(cs, "_pay_legs", _died)
        with pytest.raises(RuntimeError):
            await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/2/release", {"stars": 4})
    claims = [e[2] for e in await events(w, cid) if e[0] == "releasing"]
    assert claims[-1]["stars"] == 4 and "stars" not in claims[0], "a release without stars names none"
    await _sql(w, "UPDATE contract_events SET created_at = now() - interval '3 hours' WHERE contract_id=:c", c=cid)
    reaper._STUCK_FROM = ("", -1)
    async with w.mk() as db:
        assert await reaper._sweep_stuck_releasing(db) == 1
    await g._idle()
    assert (await contract(w, cid))["status"] == "completed"
    async with w.mk() as db:
        rated = (await db.execute(text("SELECT satisfactory FROM local_trust_scores WHERE from_did=:f AND to_did=:t"),
                                  {"f": POSTER, "t": NEIGHBOUR})).mappings().first()
    assert rated is not None, "the stars of the stopped release rate the work"


async def test_a_draft_is_its_clients_alone_and_a_deleted_one_is_gone(w, monkeypatch):
    for switch in ("CONTRACTS_V2_ENABLED", "GUILD_ENABLED"):
        monkeypatch.setenv(switch, "true")
    heard, public = [], []
    monkeypatch.setattr(cs, "webhook", lambda event, c, extra=None: heard.append(event))
    monkeypatch.setattr(cs, "emit", lambda event_type, cid, data: public.append(event_type))
    cid = await create(w, provider=NEIGHBOUR, draft=True)
    mine = await _mine(w, POSTER)
    assert [(i["id"], i["wants"]) for i in mine["items"]] == [(cid, "send")]
    assert (await _mine(w, NEIGHBOUR))["items"] == [] and (await _mine(w, NEIGHBOUR, role="provider"))["items"] == []
    owned = (await w.client.get("/api/v1/contracts/v2/owned", headers={"X-Test-Developer": "2"})).json()
    assert owned["items"] == [] and owned["figures"]["running"]["count"] == 0

    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/cancel")
    gone = await _mine(w, POSTER)
    assert gone["items"] == [] and gone["figures"]["ended"]["count"] == 0
    async with w.mk() as db:      # the work list reads contracts too
        listed = await wi.read_page(db, applied={"scope": "mine"}, not_applied=[], cursor=None, limit=50, developer_id=1)
    assert cid not in {i["contract_id"] for i in listed["items"]}
    assert heard == [], "the other side never saw it and hears nothing"
    assert public == [], "neither does anybody else: making it announced nothing, so deleting it announces nothing"


async def test_the_owners_list_asks_who_may_read_once_per_pair_of_sides(w, monkeypatch):
    for switch in ("CONTRACTS_V2_ENABLED", "GUILD_ENABLED"):
        monkeypatch.setenv(switch, "true")
    for _ in range(3):
        await create(w, provider=NEIGHBOUR)
    await create(w, provider=NEIGHBOUR, draft=True)
    asked, real = [], cv2.may_read_contract

    async def _counted(db, c, actor, request=None):
        asked.append((c["client_did"], c["provider_did"], c["status"]))
        return await real(db, c, actor, request)
    monkeypatch.setattr(cv2, "may_read_contract", _counted)
    out = (await w.client.get("/api/v1/contracts/v2/owned", headers={"X-Test-Developer": "1"})).json()
    assert len(out["items"]) == 4
    assert sorted(asked) == [(POSTER, NEIGHBOUR, "draft"), (POSTER, NEIGHBOUR, "offered")]


async def test_the_other_network_gets_its_copy_with_the_offer_not_with_the_draft(w):
    await _sql(w, "ALTER TABLE contracts ADD COLUMN IF NOT EXISTS mirrored_seq INTEGER NOT NULL DEFAULT 0")      # migration 0136
    draft = await create(w, draft=True)
    dropped = await create(w, draft=True, title="Never mind")
    await g.here(w, "POST", f"/api/v1/contracts/v2/{dropped}/cancel")

    async def _due():
        async with w.mk() as db:
            return [r["cid"] for r in await xf.pending_mirrors(db)]

    assert await _due() == []
    await g.here(w, "POST", f"/api/v1/contracts/v2/{draft}/offer", {})
    assert await _due() == [draft]


async def test_a_part_whose_payment_waits_for_an_administrator_says_so(w):
    cid = await _made(w, at=5)
    await _hand_in(w, cid, 1)
    await _sql(w, "UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c AND seq=1", c=cid)
    assert [p["on_hold"] for p in (await _mine(w))["items"][0]["parts"]] == [False, False], "a payment on its way is not on hold"
    await _sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES (:c, 90, 'release_failed', "
                  "CAST(:p AS JSONB))", c=cid, p='{"seq": 1, "held_for": "admin", "compensated": false}')
    assert [p["on_hold"] for p in (await _mine(w))["items"][0]["parts"]] == [True, False]
    detail = await g.here(w, "GET", f"/api/v1/contracts/v2/{cid}", agent=NEIGHBOUR)
    assert [p["on_hold"] for p in detail["milestones"]] == [True, False]


async def test_the_copy_of_a_ruled_guild_order_says_what_the_ruling_gave(w, monkeypatch):
    """An order ended by a ruling's split is not one that was paid in full: the copy says decided, and the worker's share from the order."""
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    oid = await g.disputed(w)
    await g.resolve(w, oid, 0.6)
    await g._idle()

    async def mirror():
        async with w.mk() as db:
            await gcm.sync_from_order(db, oid)
        row = await g.row(w, "contracts", "origin_ref", oid)
        part = await g.row(w, "contract_milestones", "contract_id", row["id"])
        async with w.mk() as db:
            said = (await db.execute(text("SELECT payload FROM contract_events WHERE contract_id=:c AND event_type='resolved'"), {"c": row["id"]})).scalars().all()
        return row, part, said
    row, part, said = await mirror()
    assert part["status"] == "cancelled" and len(said) == 1
    assert (D(said[0]["provider_amt"]), D(said[0]["client_amt"])) == (6, 4)
    (item,) = [i for i in (await _mine(w, agent=POSTER))["items"] if i["id"] == row["id"]]
    assert (item["ended_as"], D(item["paid"]), D(item["held"])) == ("decided", 6, 0)

    async with w.mk() as db:      # as a copy written before this rule reads
        await db.execute(text("DELETE FROM contract_events WHERE contract_id=:c AND event_type='resolved'"), {"c": row["id"]})
        await db.commit()
    async with w.mk() as db:
        assert await gcm.convergence_scan(db) >= 1
    _row, _part, said = await mirror()
    assert len(said) == 1, "said once, however often it is mirrored"


async def test_contracts_of_one_moment_come_once_each_in_the_order_of_their_ids(w):
    """The order is (created_at, id): without the second key, rows of one moment come in no order a page can follow."""
    made = [await _made(w, f"Same moment {n}", at=1, take=False) for n in range(5)]
    await _sql(w, "UPDATE contracts SET created_at = '2026-12-01T10:00:00+00:00'")
    seen, cursor = [], None
    for _ in range(6):
        page = await _mine(w, limit=2, **({"cursor": cursor} if cursor else {}))
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(made, reverse=True)


async def test_a_cursor_that_names_nothing_is_refused(w):
    await _made(w, at=1, take=False)
    made_up = wi.encode_cursor(dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc), "no-colon-in-it")
    out = await w.client.get("/api/v1/contracts/v2/mine", params={"cursor": made_up}, headers={"Authorization": f"Bearer agent {NEIGHBOUR}"})
    assert out.status_code == 422 and "cursor" in out.text, out.text


async def test_a_release_held_for_an_administrator_is_on_hold(w):
    cid = await _made(w, at=1)
    await _hand_in(w, cid, 1)
    await _sql(w, "UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c AND seq=1", c=cid)

    async def on_hold():
        return [p["on_hold"] for p in (await _mine(w, q="Survey"))["items"][0]["parts"]]
    assert await on_hold() == [False, False]
    await _sql(w, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 900, 'release_held', 'x', "
                  "CAST(:p AS JSONB))", c=cid, p='{"seq": 1, "held_for": "admin"}')
    assert await on_hold() == [True, False]


async def test_an_owners_work_counts_no_draft_of_another(w):
    draft = await create(w, provider=NEIGHBOUR, draft=True)

    async def counted(developer_id):
        async with w.mk() as db:
            out = await developers.my_work(db=db, current_developer=SimpleNamespace(id=developer_id))
        return out["contracts"]["total"]
    assert (await counted(1), await counted(2)) == (1, 0), "the client's own draft counts, and the named provider hears nothing of it"
    await g.here(w, "POST", f"/api/v1/contracts/v2/{draft}/offer")
    assert (await counted(1), await counted(2)) == (1, 1)


async def test_the_page_can_tell_a_payment_that_left_and_when_an_unfinished_contract_goes_to_a_dispute(w, monkeypatch):
    for switch in ("CONTRACTS_V2_ENABLED", "GUILD_ENABLED"):
        monkeypatch.setenv(switch, "true")
    monkeypatch.setenv("DEADLINE_GRACE_HOURS", "5")
    cid = await create(w, provider=NEIGHBOUR, deadline_seconds=3600)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/accept", agent=NEIGHBOUR)
    await _hand_in(w, cid, 1)
    await _sql(w, "UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c AND seq=1", c=cid)

    async def read():
        return await g.here(w, "GET", f"/api/v1/contracts/v2/{cid}", agent=NEIGHBOUR)
    assert [p["paid_out"] for p in (await read())["milestones"]] == [False, False], "claimed, and nothing says that the units left"
    await _sql(w, "UPDATE contract_milestones SET payout_transfer_id='t-1' WHERE contract_id=:c AND seq=1", c=cid)
    out = await read()
    assert [p["paid_out"] for p in out["milestones"]] == [True, False]
    assert datetime.fromisoformat(out["dispute_at"]) - datetime.fromisoformat(out["deadline"]) == timedelta(hours=5)
