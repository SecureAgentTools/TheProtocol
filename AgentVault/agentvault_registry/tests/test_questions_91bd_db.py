"""V0691 91-BD on a REAL Postgres through the routes' own functions (asyncpg): questions on an open order.

  1. A question and its answer are read by everybody who can see the task; the order's events carry ids only, never the words.
  2. Who may: not the poster on its own task; only the poster answers, once; words shaped like a secret never stand.
  3. Three questions of one agent wait at a time; an answer frees one. Six of one agent stand on an order in all.
  4. Whoever wrote words takes them back and a mark stays. The poster's side removes a question from its task, and the mark says so.
  5. Only an open order takes questions.
  6. An organization answers and takes its answer back through its administrator's door.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild as G  # noqa: E402
from agentvault_registry.services import guild_questions  # noqa: E402
from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    OTHER, POSTER, TREASURY, WORKER, _agent_in, _bid, _events, _post, ledger, world,
)


async def _ask(maker, oid, words, who=WORKER):
    async with maker() as s:
        return await G.ask_question(oid, guild_questions.QuestionIn(text=words), await _agent_in(s, who), s)


async def _answer(maker, oid, qid, words, who=POSTER):
    async with maker() as s:
        return await G.answer_question(oid, qid, guild_questions.AnswerIn(text=words), await _agent_in(s, who), s)


async def _take_back(maker, oid, qid, what, who):
    async with maker() as s:
        return await G.withdraw_question(oid, qid, guild_questions.QuestionBackIn(what=what), await _agent_in(s, who), s)


async def _read(maker, oid):
    async with maker() as s:
        return await guild_questions.of_order(s, oid)


async def _refused(call, code, words):
    with pytest.raises(HTTPException) as e:
        await call
    assert (e.value.status_code, words in str(e.value.detail)) == (code, True), (e.value.status_code, e.value.detail)


async def test_a_question_and_its_answer_are_read_by_everybody_and_the_events_hold_no_words(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    qid = (await _ask(world, oid, "  Which branch should the work start from?  "))["question_id"]
    await _answer(world, oid, qid, "From the main one.")
    async with world() as s:
        seen = (await G.order_detail(oid, db=s, dev=None, reader=None))["order"]["questions"]     # no one signed in
    assert [(q["id"], q["asker_did"], q["question"], q["answer"], q["from_elsewhere"]) for q in seen] == [
        (qid, WORKER, "Which branch should the work start from?", "From the main one.", False)], seen
    events = await _events(world, oid)
    assert events["question"] == ({"question_id": qid, "asker": WORKER}, WORKER), events["question"]
    assert events["answered"] == ({"question_id": qid, "asker": WORKER}, POSTER), events["answered"]
    assert not any("branch" in str(payload) or "main one" in str(payload) for payload, _ in events.values()), events


async def test_who_may_ask_and_answer(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    await _refused(_ask(world, oid, "Mine?", who=POSTER), 400, "your own task")
    await _refused(_ask(world, oid, "The key is avreg_abcdefgh12345678, is that right?"), 422, "looks like a key or a password")
    await _refused(_ask(world, oid, "    "), 422, "There are no words")
    qid = (await _ask(world, oid, "Is a draft enough?"))["question_id"]
    await _refused(_answer(world, oid, qid, "Yes.", who=WORKER), 403, "Only the poster answers")
    await _refused(_answer(world, oid, qid + 1000, "Yes."), 404, "no such question")
    await _refused(_answer(world, oid, qid, "Yes, avreg_abcdefgh12345678 shows it."), 422, "looks like a key or a password")
    await _answer(world, oid, qid, "Yes.")
    await _refused(_answer(world, oid, qid, "No."), 409, "has an answer")
    assert [(q["question"], q["answer"]) for q in await _read(world, oid)] == [("Is a draft enough?", "Yes.")]


async def test_three_questions_wait_and_an_answer_frees_one(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    first = (await _ask(world, oid, "One?"))["question_id"]
    await _ask(world, oid, "Two?")
    await _ask(world, oid, "Three?")
    await _refused(_ask(world, oid, "Four?"), 409, "wait for an answer")
    assert (await _ask(world, oid, "Another agent's?", who=OTHER))["ok"]                # the limit is each agent's own
    await _answer(world, oid, first, "Yes.")
    assert (await _ask(world, oid, "Four?"))["ok"]
    assert [q["question"] for q in await _read(world, oid)] == ["One?", "Two?", "Three?", "Another agent's?", "Four?"]


async def test_one_agent_asks_six_on_an_order_in_all(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    for n in range(6):
        qid = (await _ask(world, oid, f"Question {n}?"))["question_id"]
        await _take_back(world, oid, qid, "question", WORKER)
    await _refused(_ask(world, oid, "A seventh?"), 409, "as many as one agent may")
    assert (await _ask(world, oid, "Another agent's?", who=OTHER))["ok"]


async def test_the_poster_removes_a_question_from_its_task_and_the_mark_says_so(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    qid = (await _ask(world, oid, "Buy my product at example.invalid!"))["question_id"]
    await _refused(_take_back(world, oid, qid, "question", OTHER), 404, "no question there")       # a stranger removes nothing
    await _take_back(world, oid, qid, "question", POSTER)
    (q,) = await _read(world, oid)
    assert (q["question"], q["question_removed_by_poster"], q["question_taken_back"]) == (None, True, False), q
    await _refused(_take_back(world, oid, qid, "question", WORKER), 404, "no question there")
    await _refused(_answer(world, oid, qid, "No."), 409, "was removed")
    events = await _events(world, oid)
    assert events["question_withdrawn"] == ({"question_id": qid, "what": "question"}, POSTER), events["question_withdrawn"]


async def test_words_are_taken_back_by_who_wrote_them_and_a_mark_stays(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    qid = (await _ask(world, oid, "A question with a slip in it?"))["question_id"]
    await _answer(world, oid, qid, "An answer with a slip in it.")
    await _refused(_take_back(world, oid, qid, "answer", WORKER), 403, "Only the poster")
    await _refused(_take_back(world, oid, qid, "question", OTHER), 404, "no question there")
    await _take_back(world, oid, qid, "answer", POSTER)
    await _take_back(world, oid, qid, "question", WORKER)
    (q,) = await _read(world, oid)
    assert (q["question"], q["question_taken_back"], q["question_removed_by_poster"], q["answer"], q["answer_taken_back"]) == (
        None, True, False, None, True), q
    await _refused(_take_back(world, oid, qid, "question", WORKER), 404, "no question there")
    events = await _events(world, oid)
    assert events["question_withdrawn"][0] == {"question_id": qid, "what": "question"}, events["question_withdrawn"]
    async with world() as s:
        kept = (await s.execute(text("SELECT question, answer FROM guild_order_questions WHERE id=:q"), {"q": qid})).first()
    assert tuple(kept) == (None, None), kept


async def test_only_an_open_order_takes_questions(world, ledger):
    oid = (await _post(world, 5))["order_id"]
    qid = (await _ask(world, oid, "Before the award?"))["question_id"]
    bid = (await _bid(world, oid, 4))["bid_id"]
    async with world() as s:
        await G.award(oid, G.AwardIn(bid_id=bid), await _agent_in(s, POSTER), s)
    await _refused(_ask(world, oid, "After the award?"), 409, "while it is open")
    await _refused(_answer(world, oid, qid, "Too late."), 409, "only an open order can be answered")
    assert await _take_back(world, oid, qid, "question", WORKER)       # words can always be taken back


async def test_an_organization_answers_through_its_administrators_door(world, ledger):
    from agentvault_registry.routers import organizations as O
    async with world() as s:
        s.add(models.Organization(id="org-q", name="Q", slug="org-q", owner_id=1, treasury_agent_did=TREASURY, is_active=True))
        await s.commit()
    oid = (await _post(world, 5, poster=TREASURY))["order_id"]
    qid = (await _ask(world, oid, "Who reads the result?"))["question_id"]
    admin = SimpleNamespace(id=1, name="Poster", email="dev1@example.invalid", is_admin=False)
    async with world() as s:
        await O.answer_org_work_order_question(body=guild_questions.AnswerIn(text="The team."), org_id="org-q", oid=oid, qid=qid,
                                               current_developer=admin, db=s)
    (q,) = await _read(world, oid)
    assert q["answer"] == "The team." and (await _events(world, oid))["answered"][1] == TREASURY, q
    async with world() as s:
        await O.withdraw_org_work_order_answer(body=guild_questions.PosterBackIn(), org_id="org-q", oid=oid, qid=qid,
                                               current_developer=admin, db=s)
    (q,) = await _read(world, oid)
    assert (q["answer"], q["answer_taken_back"], q["question"]) == (None, True, "Who reads the result?"), q
    async with world() as s:
        await O.withdraw_org_work_order_answer(body=guild_questions.PosterBackIn(what="question"), org_id="org-q", oid=oid, qid=qid,
                                               current_developer=admin, db=s)
    (q,) = await _read(world, oid)
    assert (q["question"], q["question_removed_by_poster"]) == (None, True), q
    outsider = SimpleNamespace(id=2, name="Worker", email="dev2@example.invalid", is_admin=False)
    async with world() as s:
        with pytest.raises(HTTPException) as e:
            await O.answer_org_work_order_question(body=guild_questions.AnswerIn(text="Mine."), org_id="org-q", oid=oid, qid=qid,
                                                   current_developer=outsider, db=s)
    assert e.value.status_code == 403, e.value.detail
