"""V0685 85-PR (fix round): an owner's card never says it is a mirror.

`is_native` reads `federation_metadata.source_registry` and `first_synced_from`. The card model, the canonicalizer and
`strip_home_extensions` let an owner's `federation_metadata` through, so a native card that carried either key was classed a
mirror: the erasure of its owner's account (which now spares mirrors) left it whole, and the home extensions were served as
the owner wrote them. Every owner-content write path (the card create, the card update, the CI/CD restore) now drops the two
keys through `services/home_extensions.keep_home_claims`; the held card's own claim stands, and the federated ingest does not
call it.
"""
from __future__ import annotations

import asyncio
import ast
import json
import os
import pathlib
import types

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

from agentvault_registry.services.home_extensions import is_native, keep_home_claims  # noqa: E402

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
HOME = "spiffe://there.example/registry/r"


def _card(**over):
    card = {
        "protocolVersion": "1.0", "humanReadableId": "v0685/claimant", "agentVersion": "1.0.0",
        "name": "Claimant", "description": "An owner's own card.",
        "provider": {"name": "Brussels"}, "capabilities": {"a2aVersion": "1.0", "streaming": False},
        "supportedInterfaces": [{"url": "https://claimant.example/a2a", "protocolBinding": "JSONRPC"}],
        "securitySchemes": {}, "security": [],
    }
    card.update(over)
    return card


class _Session:
    """Enough of an AsyncSession for the card create and update: nothing is read."""
    def __init__(self):
        self.added = []

    def add(self, o):
        self.added.append(o)

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def refresh(self, o):
        pass

    async def get(self, *a, **k):
        return None

    async def execute(self, *a, **k):
        raise RuntimeError("no database in this test")


# ── the helper ──────────────────────────────────────────────────

def test_a_claimed_source_registry_is_dropped_and_the_rest_of_the_metadata_stays():
    out = keep_home_claims({"federation_metadata": {"source_registry": HOME, "origin_registry_name": "There"}})
    assert out["federation_metadata"] == {"origin_registry_name": "There"}


def test_a_claimed_first_synced_from_is_dropped_too():
    out = keep_home_claims({"federation_metadata": {"first_synced_from": HOME}})
    assert out["federation_metadata"] == {} and is_native(out)


def test_a_claim_with_an_empty_value_is_dropped_as_well():
    out = keep_home_claims({"federation_metadata": {"source_registry": "", "first_synced_from": None, "k": 1}})
    assert out["federation_metadata"] == {"k": 1}


def test_control_a_card_that_claims_nothing_is_the_same_object():
    for card in ({"name": "x"}, {"federation_metadata": {"origin_registry_name": "There"}}, {"federation_metadata": "x"}):
        assert keep_home_claims(card) is card


def test_control_what_is_not_a_card_comes_back_untouched():
    assert keep_home_claims(None) is None and keep_home_claims("x") == "x" and keep_home_claims([1]) == [1]


def test_the_held_card_that_is_a_mirror_keeps_its_own_metadata_against_a_different_write():
    held = {"federation_metadata": {"source_registry": HOME, "first_synced_from": HOME, "origin_registry_name": "There"}}
    for written in ({"federation_metadata": {}}, {"federation_metadata": {"source_registry": "spiffe://other/registry/r"}},
                    {"federation_metadata": None}, {"name": "no metadata at all"}):
        out = keep_home_claims(dict(written), held)
        assert out["federation_metadata"] == held["federation_metadata"], written
        assert not is_native(out)


def test_control_the_held_mirror_with_the_same_metadata_is_the_same_object():
    held = {"federation_metadata": {"source_registry": HOME}}
    written = {"name": "x", "federation_metadata": {"source_registry": HOME}}
    assert keep_home_claims(written, held) is written


def test_the_held_card_that_is_native_does_not_let_a_write_make_it_a_mirror():
    held = {"name": "mine", "federation_metadata": {"origin_registry_name": "Here"}}
    out = keep_home_claims({"name": "mine", "federation_metadata": {"source_registry": HOME, "origin_registry_name": "Here"}}, held)
    assert is_native(out) and out["federation_metadata"] == {"origin_registry_name": "Here"}


# ── the writes ──────────────────────────────────────────────────

@pytest.mark.parametrize("key", ["source_registry", "first_synced_from"])
async def test_create_does_not_store_a_claim_to_be_a_mirror(key):
    from agentvault_registry import schemas
    from agentvault_registry.crud.agent_card import create_agent_card
    card = _card(federation_metadata={key: HOME, "origin_registry_name": "There"})
    row = await create_agent_card(_Session(), 1, schemas.AgentCardCreate(card_data=card))
    assert is_native(row.card_data), row.card_data.get("federation_metadata")
    assert key not in (row.card_data.get("federation_metadata") or {})


async def test_control_create_without_metadata_adds_none():
    from agentvault_registry import schemas
    from agentvault_registry.crud.agent_card import create_agent_card
    row = await create_agent_card(_Session(), 1, schemas.AgentCardCreate(card_data=_card()))
    assert "source_registry" not in (row.card_data.get("federation_metadata") or {}) and is_native(row.card_data)


@pytest.mark.parametrize("key", ["source_registry", "first_synced_from"])
async def test_update_does_not_make_a_native_card_a_mirror(key):
    from agentvault_registry import models, schemas
    from agentvault_registry.crud.agent_card import update_agent_card
    row = models.AgentCard(developer_id=1, card_data=_card(), name="Claimant", description="d", is_active=True)
    out = await update_agent_card(_Session(), row, schemas.AgentCardUpdate(
        card_data=_card(description="Edited.", federation_metadata={key: HOME, "origin_registry_name": "There"})))
    assert is_native(out.card_data), out.card_data.get("federation_metadata")
    assert out.card_data["description"] == "Edited.", "the owner's real edit still lands"


async def test_update_leaves_a_held_mirror_a_mirror_whatever_the_write_says():
    """The routes refuse a mirror before this runs; the function holds the line on its own."""
    from agentvault_registry import models, schemas
    from agentvault_registry.crud.agent_card import update_agent_card
    held_fm = {"source_registry": HOME, "first_synced_from": HOME}
    row = models.AgentCard(developer_id=1, card_data=_card(federation_metadata=dict(held_fm)), name="Claimant",
                           description="d", is_active=True)
    out = await update_agent_card(_Session(), row, schemas.AgentCardUpdate(card_data=_card(federation_metadata={})))
    assert not is_native(out.card_data) and out.card_data["federation_metadata"] == held_fm


# ── the CI/CD restore ───────────────────────────────────────────

class _Rows:
    def __init__(self, row):
        self._row = row
        self.rowcount = 1

    def first(self):
        return self._row


class _CicdDb:
    def __init__(self, snapshot, held):
        self.snapshot, self.held, self.updates = snapshot, held, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "FROM agent_versions" in sql:
            return _Rows(types.SimpleNamespace(version="1.0.0", config_snapshot={"card_data": self.snapshot}))
        if "SELECT card_data FROM agent_cards" in sql:
            return _Rows(None if self.held is None else types.SimpleNamespace(card_data=self.held))
        if "UPDATE agent_cards" in sql:
            self.updates.append(json.loads(params["cd"]))
        return _Rows(None)

    async def commit(self):
        pass


def _rollback(snapshot, held):
    from agentvault_registry.services import agent_cicd_service as cs
    svc = cs.AgentCICDService()
    db = _CicdDb(snapshot, held)

    async def _ok(*a, **k):
        return None

    async def _emit(*a, **k):
        return None

    svc._get_agent_with_permission, svc.activate_version = _ok, _ok
    saved = cs._emit_cicd_event
    cs._emit_cicd_event = _emit
    try:
        asyncio.run(svc.rollback_version(db, "did:theprotocol:here:1", "v1", 1))
    finally:
        cs._emit_cicd_event = saved
    return db


@pytest.mark.parametrize("key", ["source_registry", "first_synced_from"])
def test_a_restored_snapshot_does_not_make_a_native_card_a_mirror(key):
    db = _rollback(_card(federation_metadata={key: HOME, "origin_registry_name": "There"}), _card())
    assert len(db.updates) == 1
    assert is_native(db.updates[0]) and db.updates[0]["federation_metadata"] == {"origin_registry_name": "There"}


def test_a_restored_snapshot_does_not_turn_a_held_mirror_native():
    held = _card(federation_metadata={"source_registry": HOME, "first_synced_from": HOME})
    db = _rollback(_card(), held)
    assert not is_native(db.updates[0]) and db.updates[0]["federation_metadata"] == held["federation_metadata"]


def test_a_held_mirror_read_as_a_json_string_still_stays_a_mirror():
    """A raw text() read of a JSONB column comes back as a string on asyncpg."""
    held = _card(federation_metadata={"source_registry": HOME})
    db = _rollback(_card(), json.dumps(held))
    assert not is_native(db.updates[0]) and db.updates[0]["federation_metadata"] == {"source_registry": HOME}


def test_a_held_card_that_cannot_be_read_does_not_stop_the_restore():
    db = _rollback(_card(federation_metadata={"source_registry": HOME}), "{not json")
    assert len(db.updates) == 1 and is_native(db.updates[0])


def test_control_a_snapshot_without_claims_is_restored_as_it_is():
    snap = _card(description="Older words.")
    db = _rollback(snap, _card())
    assert db.updates == [snap]


# ── the pull-sync keeps its own rule, and the ingest stays off these paths ──

def test_control_the_pullsync_merge_ignores_a_claim_in_the_published_card():
    """Passes on both trees: the pull-sync keeps the stored federation_metadata and ignores the agent's."""
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    stored = _card(federation_metadata={"origin_registry_name": "Here"})
    fresh = _card(federation_metadata={"source_registry": HOME})
    merged, _drift = ps._merge_pulled_card(stored, fresh)
    assert is_native(merged) and merged["federation_metadata"] == {"origin_registry_name": "Here"}


def _names(path):
    tree = ast.parse((SRC / path).read_text())
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} \
        | {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}


def test_the_federated_ingest_does_not_call_the_owner_content_guard():
    for path in ("crud/crud_peer_registry.py", "routers/federation_sync.py", "background_tasks/federation_card_gc.py"):
        assert "keep_home_claims" not in _names(path), path


def test_every_owner_content_write_calls_the_guard_beside_the_strip():
    """The three sites that run strip_home_extensions on a write all run keep_home_claims too (the pull-sync merge and the
    reads call the strip alone: the merge ignores the agent's federation_metadata, a read serves a native card)."""
    for path in ("crud/agent_card.py", "services/agent_cicd_service.py"):
        names = _names(path)
        assert "strip_home_extensions" in names and "keep_home_claims" in names, path


# ── the erasure this protects ───────────────────────────────────

async def test_a_card_that_claimed_to_be_a_mirror_is_still_redacted_at_its_owner_erasure():
    from agentvault_registry import schemas
    from agentvault_registry.crud.agent_card import create_agent_card
    from agentvault_registry.routers import account_deletion as ad
    row = await create_agent_card(_Session(), 1, schemas.AgentCardCreate(
        card_data=_card(federation_metadata={"source_registry": HOME, "first_synced_from": HOME})))
    row.id = "c-claimant"

    class _DB:
        async def execute(self, stmt):
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: [row]))

    report = {"cards_redacted": 0, "cards_mirrors_left": 0}
    await ad._redact_agent_cards(_DB(), 1, report)
    assert report == {"cards_redacted": 1, "cards_mirrors_left": 0}
    assert row.is_active is False and row.name == "deleted-card-c-claimant"
