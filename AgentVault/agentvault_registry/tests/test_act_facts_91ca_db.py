"""91-CA A9 through the real routes on a REAL Postgres: a card's act_facts are recorded and shown, its use brings the same or opens
nothing, a plan compares each step's own, a changed step brings new ones, and the phone's confirmation reads them from the record.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.services import chat_approvals as ca  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from tests.test_act_facts_91ca import FACTS, _sized  # noqa: E402
from tests.test_chat_approval_amendments_v0678_db import (  # noqa: E402,F401 (w, signer: its fixtures)
    NEW, ROOM, SHA, _amend, _decide, _h, _owner, _plan, _runner, _set, signer, w)

OTHER = {**FACTS, "does": [FACTS["does"][0], "Deletes the old volume"]}
STEP2 = {"does": ["Copies its database to the new volume"], "where": ["Pier operator"], "version": None, "way_back": "Yes: point it back",
         "starts": None}
ASK_URL = f"/api/v1/chat/conversations/{ROOM}/approvals"


async def _ask(w, ref, **body):
    return await w.c.post(ASK_URL, headers=_runner(w), json={"client_ref": ref, "title": "the roll", "artifact_sha256": SHA[0],
                                                             "production_impact": True, **body})


async def _digests(w, ids):
    """What a page names as `shown`: the request_digest of each card it drew."""
    return [(await _get(w, i))["request_digest"] for i in ids]


async def _decide_request(w, ids, decision="approve", **body):
    return await w.c.post(f"{ASK_URL}/decide", headers=_owner(), json={"decision": decision, "approval_ids": ids, **body})


async def _approve(w, aid):
    d = await _decide_request(w, [aid], shown=await _digests(w, [aid]))
    assert d.status_code == 200 and d.json()["decided"], d.text


async def _accept_change(w, aid, amid, **body):
    return await w.c.post(f"/api/v1/chat/approvals/{aid}/amendments/{amid}/decide", headers=_owner(),
                          json={"decision": "approve", **body})


async def _plan_with_facts(w, steps, ref):
    aid = await _plan(w, steps=steps, ref=ref, decide=False)
    await _approve(w, aid)
    return aid


async def _use(w, aid, sha=SHA[0], step=None, **body):
    return await w.c.post(f"/api/v1/chat/approvals/{aid}/consume", headers=_runner(w),
                          json={"act_label": "the act", "act_sha256": sha, "production": step is None, **({"step": step} if step else {}),
                                **body})


async def _one(w, sql, **p):
    async with w.mk() as s:
        return (await s.execute(text(sql), p)).scalar_one()


async def _get(w, aid):
    return (await w.c.get(f"/api/v1/chat/approvals/{aid}", headers=_owner())).json()


async def _card(w, aid):
    async with w.mk() as s:
        rows = (await s.execute(select(models.ChatMessage).where(models.ChatMessage.kind == "card"))).scalars().all()
    return next(m.card for m in rows if m.card["data"].get("approval_id") == aid)


async def test_a_card_records_and_shows_the_facts_and_its_use_brings_the_same(w):
    sent = {**FACTS, "does": ["  " + FACTS["does"][0] + " ", FACTS["does"][1]]}
    r = await _ask(w, "facts-ref-0001", act_facts=sent)
    assert r.status_code == 201, r.text
    aid = r.json()["approval"]["id"]
    assert r.json()["approval"]["act_facts"] == FACTS
    got = await _get(w, aid)
    assert got["act_facts"] == FACTS == got["facts"]["act_facts"] and got["request_digest"] == ca.digest(got["facts"])
    assert (await _card(w, aid))["data"]["act_facts"] == FACTS
    listed = (await w.c.get(ASK_URL, headers=_owner())).json()["items"]
    assert [x["act_facts"] for x in listed if x["id"] == aid] == [FACTS]
    await _approve(w, aid)
    missing = await _use(w, aid)
    assert missing.status_code == 409 and "must bring the same act_facts" in missing.text, missing.text
    other = await _use(w, aid, act_facts=OTHER)
    assert other.status_code == 409 and "line 2 of" in other.text and "Deletes the old volume" in other.text, other.text
    bad = await _use(w, aid, act_facts={**FACTS, "note": "x"})
    assert bad.status_code == 422, bad.text
    assert await _one(w, "SELECT consumed_at IS NULL FROM chat_approvals WHERE id = :a", a=aid)
    ok = await _use(w, aid, act_facts=sent)
    assert ok.status_code == 200 and ok.json()["approval"]["consumed"], ok.text


async def test_a_card_without_facts_is_used_without_them_and_not_with_them(w):
    aid = (await _ask(w, "facts-ref-0002")).json()["approval"]["id"]
    got = await _get(w, aid)
    assert "act_facts" not in got and "act_facts" not in got["facts"] and "act_facts" not in (await _card(w, aid))["data"]
    await _approve(w, aid)
    r = await _use(w, aid, act_facts=FACTS)
    assert r.status_code == 409 and "showed no facts" in r.text, r.text
    assert (await _use(w, aid)).status_code == 200


async def test_facts_that_cannot_stand_store_nothing(w):
    for n, body in enumerate(({"act_facts": {**FACTS, "note": "x"}}, {"act_facts": {**FACTS, "does": ["x"] * 7}},
                              {"act_facts": {**FACTS, "does": ["Look at https://example.org"]}}, {"act_facts": _sized(2001)},
                              {"act_facts": FACTS, "options": ["yes", "no"], "artifact_sha256": None},
                              {"act_facts": FACTS, "artifact_sha256": None},        # no use could ever compare them
                              {"act_facts": FACTS, "artifact_sha256": None,
                               "steps": [{"label": "one", "artifact_sha256": SHA[0]}, {"label": "two", "artifact_sha256": SHA[1]}]},
                              {"artifact_sha256": None, "steps": [{"label": "one", "artifact_sha256": SHA[0], "act_facts": {"does": []}},
                                                                  {"label": "two", "artifact_sha256": SHA[1]}]})):
        r = await _ask(w, f"facts-bad-{n:04d}", **body)
        assert r.status_code == 422, (n, r.status_code, r.text)
    assert await _one(w, "SELECT count(*) FROM chat_approvals") == 0


async def test_a_members_ask_states_no_facts(w):
    async with w.mk() as s:
        dev = (await s.execute(select(models.Developer).where(models.Developer.id == 1))).scalars().first()
        req = chat_routes.ApprovalRequestBody(client_ref="member-ref-0001", title="draw", act_facts=FACTS)
        with pytest.raises(cs.ChatError) as e:
            await chat_routes.request_approval_as_developer(s, ROOM, dev, req)
    assert e.value.status_code == 422 and "no act_facts" in e.value.detail


def _steps(**first):
    return [{"label": "stop its worker", "artifact_sha256": SHA[0], **first},
            {"label": "move its data", "artifact_sha256": SHA[1], "act_facts": STEP2}]


async def test_a_plan_compares_each_steps_own_facts(w):
    aid = await _plan_with_facts(w, _steps(act_facts=FACTS), "facts-plan-0001")
    got = await _get(w, aid)
    assert [x.get("act_facts") for x in got["plan"]["steps"]] == [FACTS, STEP2]
    assert [x.get("act_facts") for x in got["facts"]["steps"]] == [FACTS, STEP2]
    assert all("act_facts" not in x for x in (await _card(w, aid))["data"]["steps"])
    swapped = await _use(w, aid, sha=SHA[0], step=1, act_facts=STEP2)
    assert swapped.status_code == 409 and "step 1:" in swapped.text, swapped.text
    assert (await _use(w, aid, sha=SHA[0], step=1)).status_code == 409
    first = await _use(w, aid, sha=SHA[0], step=1, act_facts=FACTS)
    assert first.status_code == 200, first.text
    assert [x.get("act_facts") for x in first.json()["approval"]["plan"]["steps"]] == [FACTS, STEP2]
    assert (await _use(w, aid, sha=SHA[1], step=2, act_facts=FACTS)).status_code == 409
    assert (await _use(w, aid, sha=SHA[1], step=2, act_facts=STEP2)).status_code == 200


async def test_the_largest_facts_on_twelve_steps_still_make_a_card(w):
    steps = [{"label": f"step {n}", "artifact_sha256": SHA[n], "act_facts": _sized(2000)} for n in range(12)]
    aid = await _plan(w, steps=steps, ref="facts-plan-0012", decide=False)
    assert len((await _get(w, aid))["plan"]["steps"]) == 12


async def test_a_changed_step_brings_new_facts_and_only_those_open_it(w, signer):
    aid = await _plan_with_facts(w, _steps(), "facts-plan-0002")
    bare = await _amend(w, aid, n=2)
    assert bare.status_code == 422 and "names the new act's act_facts" in bare.text, bare.text
    body = {"client_ref": "facts-amend-0001", "artifact_sha256": NEW, "label": "move its data, fixed", "act_facts": OTHER}
    url = f"/api/v1/chat/approvals/{aid}/steps/2/amend"
    asked = await w.c.post(url, headers=_runner(w), json=body)
    assert asked.status_code == 201, asked.text
    amid, seen = asked.json()["amendment"]["id"], [asked.json()["amendment"]["facts_digest"]]
    assert (asked.json()["amendment"]["old"]["act_facts"], asked.json()["amendment"]["new"]["act_facts"]) == (STEP2, OTHER)
    assert (await w.c.post(url, headers=_runner(w), json=body)).json()["already"] is True
    assert (await w.c.post(url, headers=_runner(w), json={**body, "act_facts": FACTS})).status_code == 409
    assert (await _get(w, aid))["plan"]["steps"][1]["act_facts"] == STEP2            # until it is decided, what was asked
    # accepted only by a page that drew this change: the plan's own digest does not stand for it
    for drawn in (None, [], await _digests(w, [aid])):
        old_page = await _accept_change(w, aid, amid, **({} if drawn is None else {"shown": drawn}))
        assert old_page.status_code == 409 and ca.UNSEEN in old_page.text, (drawn, old_page.text)
    assert (await _accept_change(w, aid, amid, shown=seen)).status_code == 200
    after = await _get(w, aid)
    assert after["plan"]["steps"][1]["act_facts"] == OTHER and after["facts"]["steps"][1]["act_facts"] == STEP2
    assert (await _use(w, aid, sha=SHA[0], step=1)).status_code == 200
    old = await _use(w, aid, sha=NEW, step=2, act_facts=STEP2)
    assert old.status_code == 409 and "line 1 of" in old.text, old.text
    assert (await _use(w, aid, sha=NEW, step=2, act_facts=OTHER)).status_code == 200


def _presence(monkeypatch):
    from agentvault_registry.services import governance_presence, stepup

    async def factors(db, dev):
        return {"device": True, "totp": False, "password": True}

    async def announce(*a, **k):
        return None
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "all")
    monkeypatch.setattr(stepup, "available_factors", factors)
    monkeypatch.setattr(governance_presence, "announce_challenge", announce)


async def _asked_phone(w, ids):
    r = await _decide_request(w, ids, shown=await _digests(w, ids))
    assert r.status_code == 428, r.text
    return r.json()["step_up"]["facts"]


async def test_the_phone_reads_the_facts_from_the_record(w, monkeypatch):
    _presence(monkeypatch)
    with_facts = (await _ask(w, "facts-ref-0003", act_facts=FACTS)).json()["approval"]["id"]
    without = (await _ask(w, "facts-ref-0004", title="another")).json()["approval"]["id"]
    facts = await _asked_phone(w, [with_facts, without])
    assert {x["approval_id"]: (x["act_facts"], x["production"]) for x in facts["acts"]} == {with_facts: (FACTS, True),
                                                                                           without: (None, True)}
    assert "acts" not in await _asked_phone(w, [without])
    plan = await _plan(w, steps=_steps(act_facts=FACTS), ref="facts-plan-0003", decide=False)
    facts = await _asked_phone(w, [plan])
    assert [x.get("act_facts") for x in facts["plan_steps"]] == [FACTS, STEP2] and "acts" not in facts


async def test_the_phone_shows_a_change_with_both_sets_and_later_the_current_one(w, monkeypatch, signer):
    _presence(monkeypatch)
    aid = await _plan(w, steps=_steps(act_facts=FACTS), ref="facts-plan-0004", decide=False)
    await _set(w, "UPDATE chat_approvals SET status = 'approved', decided_by_developer_id = 1, decided_at = now() WHERE id = :a", a=aid)
    url = f"/api/v1/chat/approvals/{aid}/steps/2/amend"
    am = (await w.c.post(url, headers=_runner(w), json={"client_ref": "facts-amend-0002", "artifact_sha256": NEW,
                                                        "act_facts": OTHER})).json()["amendment"]
    amid = am["id"]
    unseen = await _accept_change(w, aid, amid)
    assert unseen.status_code == 409 and ca.UNSEEN in unseen.text, unseen.text       # no phone is asked for an old page
    r = await _accept_change(w, aid, amid, shown=[am["facts_digest"]])
    assert r.status_code == 428, r.text
    facts = r.json()["step_up"]["facts"]
    assert (facts["amendment"]["old"]["act_facts"], facts["amendment"]["new"]["act_facts"]) == (STEP2, OTHER)
    assert [x.get("act_facts") for x in facts["plan_steps"]] == [FACTS, STEP2]           # nothing is changed until it is approved
    await _set(w, "UPDATE chat_approval_amendments SET status = 'approved', decided_at = now() WHERE id = :a", a=amid)
    am2 = (await w.c.post(url, headers=_runner(w), json={"client_ref": "facts-amend-0003", "artifact_sha256": SHA[5],
                                                         "act_facts": FACTS})).json()["amendment"]
    later = (await _accept_change(w, aid, am2["id"], shown=[am2["facts_digest"]])).json()["step_up"]["facts"]
    assert [x.get("act_facts") for x in later["plan_steps"]] == [FACTS, OTHER] and later["amendment"]["old"]["act_facts"] == OTHER


# a page from before the field shows such a card without its facts, and may not approve it

async def _status(w, aid):
    return await _one(w, "SELECT status FROM chat_approvals WHERE id = :a", a=aid)


async def test_a_card_with_facts_is_approved_only_by_a_page_that_drew_them(w, monkeypatch):
    aid = (await _ask(w, "facts-old-0001", act_facts=FACTS)).json()["approval"]["id"]
    seen = await _digests(w, [aid])
    for body in ({}, {"shown": []}, {"shown": ["0" * 64]}):
        r = await _decide_request(w, [aid], **body)
        assert r.status_code == 409 and ca.UNSEEN in r.text, (body, r.text)
        assert await _status(w, aid) == "pending"
    _presence(monkeypatch)
    old = await _decide_request(w, [aid])
    assert old.status_code == 409 and "step_up" not in old.text, old.text            # refused before any phone is asked
    assert (await _decide_request(w, [aid], shown=seen)).status_code == 428
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "off")
    ok = await _decide_request(w, [aid], shown=seen)
    assert ok.status_code == 200 and await _status(w, aid) == "approved", ok.text


async def test_denying_never_asks_what_was_drawn(w):
    aid = (await _ask(w, "facts-old-0002", act_facts=FACTS)).json()["approval"]["id"]
    r = await _decide_request(w, [aid], decision="deny")
    assert r.status_code == 200 and await _status(w, aid) == "denied", r.text


async def test_one_undrawn_card_in_a_batch_decides_nothing(w):
    a = (await _ask(w, "facts-old-0003", act_facts=FACTS)).json()["approval"]["id"]
    b = (await _ask(w, "facts-old-0004", title="another")).json()["approval"]["id"]
    r = await _decide_request(w, [a, b])
    assert r.status_code == 409 and ca.UNSEEN in r.text, r.text
    assert (await _status(w, a), await _status(w, b)) == ("pending", "pending")
    ok = await _decide_request(w, [a, b], shown=await _digests(w, [a]))           # the card without facts needs no naming
    assert ok.status_code == 200 and (await _status(w, a), await _status(w, b)) == ("approved", "approved"), ok.text


async def test_a_plan_with_facts_on_one_step_is_approved_only_when_drawn(w):
    steps = [{"label": "one", "artifact_sha256": SHA[0]}, {"label": "two", "artifact_sha256": SHA[1], "act_facts": STEP2}]
    aid = await _plan(w, steps=steps, ref="facts-old-plan1", decide=False)
    r = await _decide_request(w, [aid])
    assert r.status_code == 409 and ca.UNSEEN in r.text and await _status(w, aid) == "pending", r.text
    assert (await _decide_request(w, [aid], shown=await _digests(w, [aid]))).status_code == 200
