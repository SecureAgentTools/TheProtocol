"""V0692 92-CN: what a deleted account's agent wrote on orders of another registry is taken back there.

  1. Its questions go (a mark stays) and the words of its bid, also after the order was awarded to another one. The home asks once.
  2. A bid that was awarded keeps its words.
  3. A host of an earlier release is asked again in each cycle and done without after 90 days; a silent one the same.
  4. Only the registry that brought the words takes them back, a partner's frame by its own rule, and the treaty names the path.

The two registries, the host's door and the home's pass are real (the harness of test_remote_bid_change_91bd_db).

Two REAL Postgres databases it may wipe (ORGS_TEST_DB, ORGS_TEST_PEER_DB); skipped without them."""
import os
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import text

# The skip stands before the harnesses are imported: they skip at import, and pytest would count that under their names.
if not (os.environ.get("ORGS_TEST_DB") and os.environ.get("ORGS_TEST_PEER_DB")):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_declared_links_v0677_db import ASIA_WORKER, OTHER_PEER, SPIFFE, URL, homes  # noqa: F401,E402
from tests.test_remote_bid_change_91bd_db import OID, _ask_from_asia, w  # noqa: F401,E402
from agentvault_registry.services import account_erasure, treaty_acts  # noqa: E402

PITCH = "zyx-pitch words"
NOTHING = {"words_elsewhere": 0, "failed": 0}


@pytest.fixture
async def left(w, monkeypatch):  # noqa: F811
    """ASIA's agent has bid and asked on EU's order. `delete` anonymizes its person's account, `passed` runs the pass at ASIA."""
    async with w.homes.on("ASIA") as s:
        await s.execute(text("ALTER TABLE guild_remote_work ADD COLUMN IF NOT EXISTS words_taken_at TIMESTAMPTZ"))
        await s.commit()
    code, said = await w.act("bid", price=3.0, pitch=PITCH)
    assert code == 200, said
    code, said = await _ask_from_asia(w, action="ask", text="Which format?", order_title="An order")
    assert code == 200, said
    monkeypatch.setattr(account_erasure, "get_db_context", lambda: w.homes.on("ASIA"))

    async def delete(days=0):
        async with w.homes.on("ASIA") as s:
            await s.execute(text("UPDATE developers SET deletion_status = 'anonymized', anonymized_at = now() - make_interval(days => :n) "
                                 "WHERE id = (SELECT creator_developer_id FROM agents WHERE did = :d)"), {"n": days, "d": ASIA_WORKER})
            await s.commit()

    async def passed():
        counts = dict(NOTHING)
        await account_erasure._guild_words_elsewhere(counts)
        return counts

    async def at_eu(sql):
        async with w.homes.on("EU") as s:
            await s.execute(text(sql), {"o": OID})
            await s.commit()

    async def at_host():
        asked = await w.one("EU", "SELECT question_withdrawn_at IS NOT NULL AS gone FROM guild_order_questions WHERE order_id = :o", o=OID)
        bid = await w.one("EU", "SELECT pitch FROM guild_bids WHERE order_id = :o", o=OID)
        return asked["gone"], bid["pitch"]

    async def noted():
        bid = await w.one("ASIA", "SELECT words_taken_at IS NOT NULL AS n FROM guild_remote_work WHERE order_id = :o", o=OID)
        asked = await w.one("ASIA", "SELECT words_taken_at IS NOT NULL AS n FROM guild_remote_questions WHERE order_id = :o", o=OID)
        return bid["n"], asked["n"]

    def asks():
        return len([u for m, u in w.lane.seen if m == "POST" and u.endswith("/words/withdraw")])

    return types.SimpleNamespace(w=w, G=w.G, delete=delete, passed=passed, at_eu=at_eu, at_host=at_host, noted=noted, asks=asks)


async def _take_back(left, peer, home=URL["ASIA"]):
    body = left.G.FederatedWordsBackIn(agent_did=ASIA_WORKER, home_registry_url=home)
    async with left.w.homes.on("EU") as s:
        try:
            return 200, await left.G.withdraw_words_federated(OID, body, db=s, peer_spiffe_id=peer)
        except HTTPException as e:
            return e.status_code, e.detail


async def test_nothing_is_asked_while_the_account_stands(left):
    assert await left.passed() == NOTHING and left.asks() == 0 and await left.at_host() == (False, PITCH)


async def test_the_words_go_also_after_the_order_was_awarded_to_another_one(left):
    await left.at_eu("UPDATE guild_work_orders SET status = 'awarded' WHERE id = :o")
    await left.delete()
    assert await left.passed() == {"words_elsewhere": 1, "failed": 0}
    assert await left.at_host() == (True, None) and await left.noted() == (True, True)
    assert await left.passed() == NOTHING and left.asks() == 1
    code, said = await _take_back(left, SPIFFE["ASIA"])
    assert code == 200 and (said["questions"], said["pitches"]) == (0, 0), said     # asked again, it finds nothing left


async def test_a_bid_that_was_awarded_keeps_its_words(left):
    await left.at_eu("UPDATE guild_bids SET status = 'awarded' WHERE order_id = :o")
    await left.delete()
    assert await left.passed() == {"words_elsewhere": 1, "failed": 0}
    assert await left.at_host() == (True, PITCH) and await left.noted() == (True, True)


@pytest.mark.parametrize("how", ["no_door", "never_sent"])
async def test_a_host_that_gives_no_yes_is_asked_again_and_done_without_after_90_days(left, how):
    await left.delete()
    for n in (1, 2):
        left.w.lane.does = how
        assert await left.passed() == NOTHING and left.asks() == n and await left.noted() == (False, False)
    await left.delete(days=91)
    left.w.lane.does = how
    assert await left.passed() == NOTHING and await left.noted() == (True, True) and await left.at_host() == (False, PITCH)


async def test_only_the_registry_that_brought_the_words_takes_them_back(left):
    code, said = await _take_back(left, OTHER_PEER)
    assert code == 403, said
    await left.at_eu("UPDATE guild_order_questions SET home_registry_url = 'https://third.example' WHERE order_id = :o")
    code, said = await _take_back(left, SPIFFE["ASIA"])
    assert code == 403 and await left.at_host() == (False, PITCH), said


async def test_a_partners_frame_takes_back_what_it_brought_for_its_own_agents(left, monkeypatch):
    frame = types.SimpleNamespace(trust_domain=left.G._gcr.frame_of(ASIA_WORKER), base_url=URL["ASIA"])

    async def partner(db, spiffe_id, act=None):
        return frame
    monkeypatch.setattr(left.G._gcr, "caller", partner)
    own, frame.trust_domain = frame.trust_domain, "elsewhere.example"
    code, said = await _take_back(left, SPIFFE["ASIA"])
    assert code == 403 and await left.at_host() == (False, PITCH), said
    frame.trust_domain, frame.base_url = own, "https://elsewhere.example"
    code, said = await _take_back(left, SPIFFE["ASIA"])
    assert code == 403 and await left.at_host() == (False, PITCH), said
    frame.base_url = URL["ASIA"]
    code, said = await _take_back(left, SPIFFE["ASIA"])
    assert code == 200 and (said["questions"], said["pitches"]) == (1, 1) and await left.at_host() == (True, None), said


async def test_the_deletion_pass_runs_it(left, monkeypatch):
    async def nothing(counts):
        return None
    for name in ("_erase_lines", "_guild_words", "_memory", "_sessions", "_end_seats", "_free_names"):
        monkeypatch.setattr(account_erasure, name, nothing)
    await left.delete()
    counts = await account_erasure.run()
    assert counts["erasure_words_elsewhere"] == 1 and counts["erasure_failed"] == 0 and await left.at_host() == (True, None), counts


def test_the_treaty_names_the_path(monkeypatch):
    path = "/api/v1/federation/guild/orders/gwo_" + "a" * 24 + "/words/withdraw"
    monkeypatch.setenv("TREATY_GUILD_MODE", "on")
    assert treaty_acts.route_act("POST", path) == treaty_acts.GUILD
    monkeypatch.setenv("TREATY_GUILD_MODE", "off")
    assert treaty_acts.route_act("POST", path) is None
