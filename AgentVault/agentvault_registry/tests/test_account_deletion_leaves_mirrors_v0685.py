"""V0685 85-PR: an account's erasure redacts the cards it published and leaves a mirror on it alone.

Before the per-peer shadow account (7da4a8090) a federated mirror was inserted owned by whichever local account held the
remote developer's id. Step 5 of `anonymize_developer` redacted every card the account owned, so deleting such an account
turned another registry's card into a tombstone with no federation source: the card ingest took it for a native card and
never refreshed it, the home's agent stayed active there, and a payee on it answered 400 "Cannot resolve the home frame"
(180 of sandbox-a's 2,970 native cards on sandbox-b, found by 84-PR's forex payee and read on 2026-12-11).
"""
from __future__ import annotations

import asyncio
import inspect
import types

from sqlalchemy.dialects import postgresql

from agentvault_registry.routers import account_deletion as ad


def _card(card_id, card_data):
    return types.SimpleNamespace(id=card_id, card_data=card_data, name="Real name", description="Real words", is_active=True)


NATIVE = {"did": "did:theprotocol:here:1", "name": "Mine", "capabilities": [{"id": "x"}], "description": "private words"}
MIRROR = {"did": "did:theprotocol:there:2", "capabilities": [{"id": "y"}],
          "federation_metadata": {"source_registry": "spiffe://there/registry/r", "first_synced_from": "spiffe://there/registry/r"}}
MIRROR_FIRST_ONLY = {"did": "did:theprotocol:there:3", "federation_metadata": {"first_synced_from": "spiffe://there/registry/r"}}


class _DB:
    def __init__(self, cards):
        self.cards, self.statements = cards, []

    async def execute(self, stmt):
        self.statements.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        cards = self.cards
        return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: cards))


def run(cards, developer_id=7):
    db, report = _DB(cards), {"cards_redacted": 0, "cards_mirrors_left": 0}
    asyncio.run(ad._redact_agent_cards(db, developer_id, report))
    return db, report


def test_a_card_the_account_published_is_redacted_as_before():
    card = _card("c1", dict(NATIVE))
    _db, report = run([card])
    assert card.card_data == {"did": "did:theprotocol:here:1", "capabilities": [{"id": "x"}], "anonymized": True}
    assert card.name == "deleted-card-c1" and card.description is None and card.is_active is False
    assert report == {"cards_redacted": 1, "cards_mirrors_left": 0}


def test_a_mirror_on_the_account_is_left_whole():
    card = _card("c2", dict(MIRROR))
    before = dict(card.card_data)
    _db, report = run([card])
    assert card.card_data == before and card.name == "Real name" and card.description == "Real words" and card.is_active is True
    assert report == {"cards_redacted": 0, "cards_mirrors_left": 1}


def test_a_card_that_names_only_where_it_was_first_synced_from_is_a_mirror_too():
    card = _card("c3", dict(MIRROR_FIRST_ONLY))
    _db, report = run([card])
    assert card.is_active is True and card.card_data == MIRROR_FIRST_ONLY and report["cards_mirrors_left"] == 1


def test_a_mixed_account_loses_only_what_it_published():
    own, mirror = _card("c4", dict(NATIVE)), _card("c5", dict(MIRROR))
    _db, report = run([own, mirror])
    assert own.is_active is False and own.card_data["anonymized"] is True
    assert mirror.is_active is True and "anonymized" not in mirror.card_data
    assert report == {"cards_redacted": 1, "cards_mirrors_left": 1}


def test_only_this_accounts_cards_are_read():
    db, _report = run([], developer_id=7)
    assert len(db.statements) == 1 and "agent_cards.developer_id = 7" in db.statements[0]


def test_the_erasure_runs_the_step_and_reports_the_mirrors_it_left():
    src = inspect.getsource(ad.anonymize_developer)
    assert "await _redact_agent_cards(db, developer_id, report)" in src
    assert '"cards_mirrors_left": 0' in src
