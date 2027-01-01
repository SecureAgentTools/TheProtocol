"""V0692 92-M3: the search in a memory against a REAL Postgres (ORGS_TEST_DB): the words written and emptied with their entry,
what each agent may find, the brief's task, the names of what sounds alike, and the call over HTTP.

The cast is the store's: two agents of one account and one of another (tests/test_memory_store_92m2_db).
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.services import memory_brief as mb, memory_store as ms  # noqa: E402
from tests.test_memory_routes_92m2_db import call  # noqa: E402,F401
from tests.test_memory_store_92m2_db import (ME, MINE, OWNER, STRANGER, THEIR_WORDS, TWIN, TWINS, _do, _erase, _give,  # noqa: E402,F401
                                             _lane, _line, _room, _sql, _write, mk)


async def _find(mk, who, words, most=5):
    return await _do(mk, ms.search, who, words, most)


async def _ids(mk, who, words):
    return [f["id"] for f in await _find(mk, who, words)]


async def _words_of(mk, entry):
    n = int(entry.lstrip("e"))
    rows = await _sql(mk, "SELECT word FROM memory_words WHERE entry_id = :i", i=n)
    counted = (await _sql(mk, "SELECT word_count FROM memory_entries WHERE id = :i", i=n))[0][0]
    return {r[0] for r in rows}, counted


async def test_a_search_finds_through_every_lane_the_agent_may_read_and_no_other(mk):
    shared = await _lane(mk)
    writer = await _write(mk, MINE, kind="lesson", role="writer", body="The supplier changes the price list on Mondays.")
    checker = await _write(mk, MINE, kind="lesson", role="checker", body="Every price carries its date and its source.")
    await _give(mk, shared["id"], TWIN, read=True, add=True)
    theirs = await _write(mk, TWINS, kind="lesson", lane_ref="catalogue", body="The printer takes only landscape pages.")
    assert (await _ids(mk, MINE, "when does the supplier change the price list"))[0] == writer["id"]
    assert checker["id"] in await _ids(mk, MINE, "price date"), "my own lane of another role too"
    assert await _ids(mk, MINE, "landscape printer") == []                       # no right in the shared lane yet
    await _give(mk, shared["id"], ME, read=True)
    assert await _find(mk, MINE, "landscape printer") == [
        {"id": theirs["id"], "lane": "catalogue", "kind": "lesson", "by": "household", "title": "The printer takes only landscape pages."}]
    assert await _ids(mk, TWINS, "supplier") == [], "another agent's own lane is not mine to read"
    await _do(mk, ms.take, OWNER, shared["id"], ME)
    assert await _ids(mk, MINE, "landscape printer") == []


async def test_what_a_lane_holds_never_counts_for_who_may_not_read_it(mk):
    for i in range(40):
        await _write(mk, TWINS, kind="lesson", body=f"zebra entry number {i} of the other one")
    for i in range(35):
        await _write(mk, MINE, kind="lesson", body=f"ordinary entry number {i} about catalogues")
    mine = await _write(mk, MINE, kind="lesson", body="The zebra crossing is repainted in May.")
    # counted over that lane too, "zebra" would stand in half of all entries and say nothing
    assert await _ids(mk, MINE, "zebra") == [mine["id"]]


async def test_an_entry_with_a_strangers_words_shows_only_its_number(mk):
    room = await _room(mk, ME, STRANGER)
    line = await _line(mk, room, STRANGER, THEIR_WORDS)
    marked = await _write(mk, MINE, kind="lesson", body="they asked for units", line=line)
    assert await _find(mk, MINE, "units asked") == [{"id": marked["id"], "title": "words of a stranger"}]
    assert await _find(mk, MINE, ["units asked", "what they asked for"]) == [{"id": marked["id"], "title": "words of a stranger"}]


async def test_each_wording_is_searched_by_itself_and_the_answer_is_one_list(mk):
    gate = await _write(mk, MINE, kind="lesson", body="The depot gate code changes monthly.")
    freight = [await _write(mk, MINE, kind="lesson", body=f"Freight {i}: rate, weight, zone, parcel, surcharge and invoice.")
               for i in range(2)]
    for body in ("The printer takes landscape pages.", "The cover is blue.", "The meeting moved to nine."):
        await _write(mk, MINE, kind="lesson", body=body)
    got = await _ids(mk, MINE, ["freight rate weight zone parcel surcharge invoice", "depot gate"])
    # put together as one question, both freight entries would stand before the gate
    assert set(got) == {gate["id"], freight[0]["id"], freight[1]["id"]} and gate["id"] in got[:2]
    assert await _ids(mk, MINE, ["no such thing", "depot gate", "depot gate"]) == [gate["id"]]
    assert await _ids(mk, MINE, ["!!", "??"]) == []


async def test_waiting_closed_and_erased_entries_are_not_found_and_an_erased_one_keeps_no_words(mk):
    rule = await _write(mk, MINE, kind="rule", body="Invoices are paid within ten days.")
    assert await _ids(mk, MINE, "invoices ten days") == [], "a proposal shows as a number, not as an entry"
    await _do(mk, ms.confirm, OWNER, rule["id"], version=1, yes=True)
    assert await _ids(mk, MINE, "invoices ten days") == [rule["id"]]
    await _do(mk, ms.close, OWNER, rule["id"])
    assert await _ids(mk, MINE, "invoices ten days") == []
    lesson = await _write(mk, MINE, kind="lesson", body="The plumber comes on Fridays.")
    assert (await _words_of(mk, lesson["id"]))[0] >= {"plumber", "fridays"}
    await _do(mk, ms.erase, OWNER, lesson["id"])
    assert await _words_of(mk, lesson["id"]) == (set(), 0)
    assert await _ids(mk, MINE, "plumber fridays") == []


async def test_a_changed_entry_is_found_by_its_new_words_and_a_taken_back_one_by_its_old(mk):
    state = await _write(mk, MINE, body="Done: the index of suppliers.")
    assert await _ids(mk, MINE, "index suppliers") == [state["id"]]
    await _write(mk, MINE, body="Done: the pictures of the covers.", replaces=state["id"], seen_version=1)
    assert await _ids(mk, MINE, "index suppliers") == [] and await _ids(mk, MINE, "pictures covers") == [state["id"]]
    await _do(mk, ms.take_back_one, OWNER, state["id"], seen_version=2)
    assert await _ids(mk, MINE, "index suppliers") == [state["id"]] and await _ids(mk, MINE, "pictures covers") == []


async def test_a_yes_to_a_change_gives_the_rule_the_new_words(mk):
    rule = await _write(mk, MINE, kind="rule", body="Prices carry their date.")
    await _do(mk, ms.confirm, OWNER, rule["id"], version=1, yes=True)
    change = await _write(mk, MINE, kind="rule", body="Prices carry their source.", replaces=rule["id"], seen_version=1)
    assert await _ids(mk, MINE, "source") == [], "it waits"
    await _do(mk, ms.confirm, OWNER, change["id"], version=1, yes=True, rule_version=1)
    assert await _ids(mk, MINE, "source") == [rule["id"]] and await _ids(mk, MINE, "date") == []


async def test_an_erased_line_takes_its_words_out_of_the_search_too(mk):
    room = await _room(mk, ME, STRANGER)
    line = await _line(mk, room, STRANGER, THEIR_WORDS)
    entry = await _write(mk, MINE, kind="lesson", body=f"Lesson from the call: {THEIR_WORDS} Then nothing else.")
    assert await _ids(mk, MINE, "account named yesterday") == [entry["id"]]
    await _erase(mk, line)
    assert await _ids(mk, MINE, "account named yesterday") == []
    assert await _ids(mk, MINE, "lesson from the call") == [entry["id"]], "my own words are still found"
    assert "account" not in (await _words_of(mk, entry["id"]))[0]


async def test_a_write_names_up_to_three_entries_that_sound_alike_and_nothing_else(mk):
    first = await _write(mk, MINE, kind="lesson", body="The warehouse closes on Friday afternoon at four.")
    await _write(mk, MINE, kind="lesson", body="Invoices are paid within ten days of arrival.")
    again = await _write(mk, MINE, kind="lesson", body="The warehouse closes at four on Friday afternoon.")
    assert again["similar"] == [{"id": first["id"], "lane": first["lane"], "title": "The warehouse closes on Friday afternoon at four."}]
    assert "similar" not in await _write(mk, MINE, kind="lesson", body="Freight is charged by weight from January on.")
    # what it replaces is not named back, and another agent's lane never shows
    changed = await _write(mk, MINE, kind="lesson", body="The warehouse closes on Friday at five.", replaces=again["id"], seen_version=1)
    assert [s["id"] for s in changed.get("similar", [])] == [first["id"]]
    assert "similar" not in await _write(mk, TWINS, kind="lesson", body="The warehouse closes on Friday afternoon at four.")


async def test_at_most_three_are_named(mk):
    for i in range(5):
        await _write(mk, MINE, kind="lesson", body=f"Deliveries to the Harbour Street depot need a printed slip, copy {i}.")
    last = await _write(mk, MINE, kind="lesson", body="Deliveries to the Harbour Street depot need a printed slip.")
    assert len(last["similar"]) == 3


async def test_the_brief_names_what_fits_the_task_and_nothing_twice(mk):
    state = await _write(mk, MINE, body="Done: chapter four. Next: order the pictures for chapter five.")
    fits = await _write(mk, MINE, kind="lesson", body="The supplier changes the price list on Mondays.")
    for i in range(6):
        await _write(mk, MINE, kind="lesson", body=f"Unrelated note {i} about the coffee machine.")
    brief = await _do(mk, mb.brief, MINE, task="check the price list of the supplier")
    assert [e["id"] for e in brief["for_this_task"]] == [fits["id"]]
    assert fits["id"] not in [t["id"] for t in brief["titles"]] and state["id"] not in [e["id"] for e in brief["for_this_task"]]
    assert "Fits what you are about to do" in mb.as_text(brief) and fits["id"] in mb.as_text(brief)
    assert (await _do(mk, mb.brief, MINE))["for_this_task"] == []
    later = await _do(mk, mb.brief, MINE, mark=brief["mark"], task="price list")
    assert [e["id"] for e in later["for_this_task"]] == [fits["id"]] and later["changed"] == []
    assert "for_this_task" not in await _do(mk, mb.brief, MINE, mark=brief["mark"])


async def test_the_search_call_answers_an_agent_and_bounds_what_it_names(call):
    for i in range(22):
        await call("POST", "/memory/write", kind="lesson", text=f"The depot gate code changes each month, note {i}.")
    found = (await call("POST", "/memory/search", words="depot gate"))["found"]
    assert len(found) == 20 and all(f["title"].startswith("The depot gate") for f in found)
    assert len((await call("POST", "/memory/search", words="depot gate", limit=2))["found"]) == 2
    assert len((await call("POST", "/memory/search", words=["depot gate", "month note", "code"], limit=7))["found"]) == 7
    for bad in ({"words": ""}, {"words": "x" * 501}, {"words": "a", "limit": 0}, {"words": "a", "limit": 21}, {},
                {"words": []}, {"words": ["a"] * 7}, {"words": ["a", ""]}):
        await call("POST", "/memory/search", 422, **bad)
    call.seat["actor"] = {"kind": "developer", "credential": "api_key"}
    assert (await call("POST", "/memory/search", 403, words="depot"))["detail"]["error"] == "sign_in_as_agent"

