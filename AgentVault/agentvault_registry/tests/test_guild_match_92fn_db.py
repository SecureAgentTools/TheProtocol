"""92-FN: the questions a list of open tasks can be asked, on a REAL PostgreSQL: the board of orders, the desk's list and the rows other
registries sent give the same answer to the same question; a sorted list's pages hold every task once, also when two have the same amount or
deadline; a value no filter takes and a cursor of another sorting are refused.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import os
import pytest
from fastapi import HTTPException

# its own skip first: else CI counts it under the file whose database it imports
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_bid_rules_92fn_db import _BUILT, _order, _world, mk  # noqa: F401  (mk is the fixture)

from agentvault_registry.routers import guild as G
from agentvault_registry.services import guild_match as gm
from agentvault_registry.services import work_items as wi

@pytest.fixture(scope="module", autouse=True)
def _own_schema():
    """A file run between the two may have wiped the database and left tables of its own: this one has the migrations build theirs again."""
    _BUILT.clear()


T = dt.datetime(2027, 3, 1, tzinfo=dt.timezone.utc)
MADE = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


async def _tasks(mk):
    """Six open tasks of one poster. `a` to `f` in the order they were posted; two share an amount, two have no deadline."""
    w = await _world(mk)
    async with mk() as db:          # the world's own task is put away: these six are the board
        from sqlalchemy import text
        await db.execute(text("UPDATE guild_work_orders SET status = 'cancelled'"))
        await db.commit()
    rows = {
        "a": dict(title="Translate the delivery terms", spec="Into Portuguese.", bounty=40, deadline=T + dt.timedelta(days=2)),
        "b": dict(title="Check addresses", spec="Two hundred of them.", bounty=25, required_skills=["Data checking"],
                  deadline=T + dt.timedelta(days=3), acceptance_kind="attested"),
        "c": dict(title="Summary of support messages", spec="Portuguese customers only.", bounty=25, stake_required=Decimal(5)),
        "d": dict(title="Draw a stock plan", spec="100% of the spring stock_list.", bounty=120, deadline=T + dt.timedelta(days=9)),
        "e": dict(title="Label pictures", spec="Kites.", bounty=60, required_skills=["labelling", "for-org:org-77"]),
        "f": dict(title="Price watch", spec="Weekly.", bounty=30, deadline=T + dt.timedelta(days=2)),
    }
    ids = {}
    for n, (key, row) in enumerate(rows.items()):
        ids[key] = f"gwo_{w.n}_{key}"
        await _order(mk, w, ids[key], created_at=MADE + dt.timedelta(minutes=n), **row)
    return w, {v: k for k, v in ids.items()}


def _params(**over):
    return {"scope": "board", **over}


async def _board(mk, names, limit=50, **ask):
    """(the letters the order board answers, page by page)."""
    pages, cursor = [], None
    for _ in range(20):
        async with mk() as db:
            got = await G.list_orders(db=db, limit=limit, cursor=cursor, **ask)
        pages.append([names[o["id"]] for o in got["orders"]])
        cursor = got["next_cursor"]
        if not cursor:
            return pages
    raise AssertionError("the pages do not end")


async def _desk(mk, names, limit=50, **ask):
    pages, cursor = [], None
    for _ in range(20):
        applied, not_applied = wi.parse_filters(_params(**ask), query_keys=[], developer=False, admin=False, tests_served=True)
        assert not not_applied
        async with mk() as db:
            got = await wi.read_page(db, applied=applied, not_applied=[], cursor=cursor, limit=limit, developer_id=None)
        pages.append([names[i["order_id"]] for i in got["items"]])
        cursor = got["next_cursor"]
        if not cursor:
            return pages
    raise AssertionError("the pages do not end")


QUESTIONS = [
    ({}, "fedcba"),
    ({"q": "portuguese"}, "ca"),                         # in the text of the task, either case
    ({"q": "portuguese delivery"}, "a"),                 # every word
    ({"q": "checking"}, "b"),                            # in a skill
    ({"q": "org-77"}, ""),                               # a tag of the registry's own is no word
    ({"q": "100%"}, "d"),                                # a sign that means something to LIKE is itself
    ({"q": "stock_list"}, "d"),
    ({"q": "st_ck"}, ""),
    ({"skill": "data checking"}, "b"),
    ({"skill": "data"}, ""),
    ({"min_amount": "30", "max_amount": "60"}, "fea"),
    ({"has_test": True}, "b"),
    ({"has_test": False}, "fedca"),
    ({"no_bond": True}, "fedba"),
    ({"no_bond": False}, "c"),
    ({"sort": "amount"}, "deaf" + "cb"),                 # of the two with 25 the higher id first
    ({"sort": "due"}, "afbd" + "ce"),                    # without a deadline last, the older first
    ({"sort": "due", "q": "s"}, "abd" + "ce"),
]


@pytest.mark.parametrize("ask,expected", QUESTIONS)
async def test_the_board_and_the_desk_answer_a_question_alike(mk, ask, expected):
    _w, names = await _tasks(mk)
    assert "".join(sum(await _board(mk, names, **ask), [])) == expected
    assert "".join(sum(await _desk(mk, names, **ask), [])) == expected


@pytest.mark.parametrize("sort", [None, "newest", "amount", "due"])
@pytest.mark.parametrize("limit", [1, 2])
async def test_pages_hold_every_task_once_in_the_order_of_one_page(mk, sort, limit):
    _w, names = await _tasks(mk)
    ask = {"sort": sort} if sort else {}
    for read in (_board, _desk):
        whole = sum(await read(mk, names, **ask), [])
        paged = sum(await read(mk, names, limit=limit, **ask), [])
        assert paged == whole and sorted(whole) == list("abcdef")


async def test_a_value_or_a_cursor_that_does_not_fit_is_refused(mk):
    _w, names = await _tasks(mk)
    for bad in ({"sort": "cheapest"}, {"min_amount": "much"}, {"max_amount": "-1"}, {"min_amount": "NaN"}):
        async with mk() as db:
            with pytest.raises(HTTPException) as e:
                await G.list_orders(db=db, **bad)
        assert e.value.status_code == 422
        with pytest.raises(wi.WorkItemsRefusal) as r:
            wi.parse_filters(_params(**bad), query_keys=[], developer=False, admin=False, tests_served=True)
        assert r.value.status_code == 422
    cursors = {}
    for sort in (None, "amount", "due"):
        async with mk() as db:
            cursors[sort] = (await G.list_orders(db=db, limit=1, sort=sort))["next_cursor"]
    for given in cursors:
        for asked in cursors:
            if given == asked:
                continue
            async with mk() as db:
                with pytest.raises(HTTPException) as e:
                    await G.list_orders(db=db, cursor=cursors[given], sort=asked)
            assert e.value.status_code == 422, (given, asked)
            applied, _ = wi.parse_filters(_params(sort=asked), query_keys=[], developer=False, admin=False, tests_served=True)
            async with mk() as db:
                with pytest.raises(wi.WorkItemsRefusal):
                    await wi.read_page(db, applied=applied, not_applied=[], cursor=cursors[given], limit=1, developer_id=None)


def test_outside_the_board_the_narrowing_words_are_named_as_not_applied():
    applied, not_applied = wi.parse_filters({"scope": "mine", "q": "plan", "sort": "due"}, query_keys=["q", "sort"], developer=True,
                                            admin=False, tests_served=True)
    assert "q" not in applied and applied["sort"] == "due"
    assert not_applied == [{"name": "q", "why": wi.ONLY_THE_BOARD}]


def _far(key, **row):
    return {"id": key, "title": "A task", "bounty": "10", "created_at": f"2026-12-0{'abc'.index(key) + 1}T00:00:00", "deadline": None,
            "required_skills": [], "has_test": False, "stake_required": "0", **row}


async def test_the_other_registries_rows_are_asked_the_same_questions(monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    rows = [_far("a", title="Translate terms", bounty="40", deadline="2027-03-03T00:00:00"),
            _far("b", required_skills=["Data checking"], has_test=True, stake_required="5"),
            _far("c", bounty=25.0, deadline="2027-03-02T00:00:00")]
    monkeypatch.setattr(G, "_net_cache", {"at": dt.datetime.now(dt.timezone.utc),
                                          "data": {"orders": rows, "total": 3, "peers_polled": 1, "silent": []}})

    async def ids(**ask):
        got = await G.network_board(db=None, **ask)
        assert got["total"] == len(got["orders"]) and got["peers_polled"] == 1
        return "".join(o["id"] for o in got["orders"])

    assert await ids() == "abc"
    assert await ids(q="TRANSLATE") == "a"
    assert await ids(q="checking") == "b" == await ids(skill="data checking") == await ids(has_test=True) == await ids(no_bond=False)
    assert await ids(min_amount="20", max_amount="30") == "c"
    assert await ids(no_bond=True) == "ac"
    assert await ids(sort="amount") == "acb"
    assert await ids(sort="due") == "cab"
    assert await ids(sort="newest") == "cba"
    assert await ids() == "abc", "one question must not answer the next"


def test_up_to_six_words_and_only_what_was_asked():
    assert gm.ask({"q": "A b a c d e f g"})["q"] == list("abcdef")
    assert gm.ask({"q": "  ", "skill": "", "sort": None}) == {}
