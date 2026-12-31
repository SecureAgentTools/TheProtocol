"""§MCPTEST30 (2026-10-01) — one read rule for a bundle by id: manifest, download and restore (every fork is a restore).

The MCP tester's owner-scoping sweep found a second developer reading the manifest of another developer's PRIVATE
snapshot on sbx-alpha (13 of the owner's 13 values); reading the code beside it found restore_bundle loading any bundle
by id, so a fork turned a stranger's private snapshot into copies of its agents in the forker's account. The rule
(owner: any of theirs; anybody: public or official; nobody: hidden) is bundle_visible_to; a bundle the caller may not
see answers as one that does not exist, and its bytes are never read. Since D6-481 an 'org' bundle is also read by its
organization's owner, admins and members (org_reader_of; tests/test_org_bundle_visibility.py), which a row without an
organization never asks.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from agentvault_registry.services.bundles import service as S

OWNER, STRANGER = 7, 8


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row

    def scalar(self):
        return self._row


class FakeDB:
    """Answers the by-id SELECT with one row shaped as each caller selects it; records UPDATEs."""

    def __init__(self, *, source_dev_id=OWNER, visibility="private", is_official=False, is_hidden=False, exists=True,
                 source_org_id=None):
        self.b = dict(source_dev_id=source_dev_id, visibility=visibility, is_official=is_official, is_hidden=is_hidden,
                      source_org_id=source_org_id)
        self.exists, self.updates = exists, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().upper().startswith("UPDATE"):
            self.updates.append(sql)
            return _Result(None)
        if not self.exists:
            return _Result(None)
        b = self.b
        if "SELECT manifest_json" in sql:
            return _Result(({"bundle_kind": "snapshot"}, b["source_dev_id"], b["visibility"], b["is_official"], b["is_hidden"],
                            b["source_org_id"]))
        if "SELECT storage_key, source_dev_id" in sql:
            return _Result(("key-1", b["source_dev_id"], b["visibility"], b["is_official"], b["is_hidden"],
                            b["source_org_id"]))
        if "SELECT id, storage_key, source_dev_id" in sql:
            return _Result(("bnd-1", "key-1", b["source_dev_id"], b["visibility"], b["is_official"], b["is_hidden"],
                            b["source_org_id"]))
        raise AssertionError(f"unexpected SQL: {sql[:80]}")

    async def commit(self):
        return None


class FakeStorage:
    def __init__(self):
        self.reads = 0

    async def read(self, key):
        self.reads += 1
        raise RuntimeError("stop after the read: the restore itself is not under test")


@pytest.mark.parametrize("kw,owner_sees,stranger_sees", [
    (dict(visibility="private"), True, False),
    (dict(visibility="org"), True, False),
    (dict(visibility="public"), True, True),
    (dict(visibility="private", is_official=True), True, True),
    (dict(visibility="public", is_hidden=True), False, False),
])
def test_the_rule(kw, owner_sees, stranger_sees):
    args = (OWNER, kw.get("visibility"), kw.get("is_official", False), kw.get("is_hidden", False))
    assert S.bundle_visible_to(*args, OWNER) is owner_sees
    assert S.bundle_visible_to(*args, STRANGER) is stranger_sees
    assert S.bundle_visible_to(*args, None) is (stranger_sees and not kw.get("is_hidden", False))


def test_a_private_manifest_is_the_owners_only():
    assert asyncio.run(S.get_manifest(FakeDB(), "bnd-1", OWNER)) == {"bundle_kind": "snapshot"}
    assert asyncio.run(S.get_manifest(FakeDB(), "bnd-1", STRANGER)) is None
    assert asyncio.run(S.get_manifest(FakeDB(visibility="public"), "bnd-1", STRANGER)) == {"bundle_kind": "snapshot"}
    assert asyncio.run(S.get_manifest(FakeDB(), "bnd-1")) is None, "no caller named is nobody's owner"


def test_a_stranger_cannot_restore_or_fork_a_private_bundle_and_its_bytes_are_never_read(monkeypatch):
    storage = FakeStorage()
    monkeypatch.setattr(S, "get_bundle_storage", lambda: storage)
    with pytest.raises(S.NotYours, match="^Bundle not found$"):
        asyncio.run(S.restore_bundle(db=FakeDB(), installer_dev_id=STRANGER, bundle_row_id="bnd-1"))
    assert storage.reads == 0
    # control: the same row as the OWNER (or a public one) goes on to read the bytes
    with pytest.raises(RuntimeError, match="stop after the read"):
        asyncio.run(S.restore_bundle(db=FakeDB(), installer_dev_id=OWNER, bundle_row_id="bnd-1"))
    with pytest.raises(RuntimeError, match="stop after the read"):
        asyncio.run(S.restore_bundle(db=FakeDB(visibility="public"), installer_dev_id=STRANGER, bundle_row_id="bnd-1"))
    assert storage.reads == 2


def test_a_hidden_bundle_downloads_for_nobody_and_counts_nothing(monkeypatch):
    storage = FakeStorage()
    monkeypatch.setattr(S, "get_bundle_storage", lambda: storage)
    db = FakeDB(is_hidden=True)
    assert asyncio.run(S.download_bytes(db, "bnd-1", OWNER)) is None and not db.updates and storage.reads == 0


def test_the_routes_name_the_caller():
    from agentvault_registry.routers import bundles as R
    src = inspect.getsource(R)
    assert "bundles_svc.get_manifest(db, bundle_id, current_developer.id)" in src
    assert src.count("installer_dev_id=") >= 4, "every restore names who installs"


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def test_the_doors_answer_404_for_what_is_not_the_callers(monkeypatch):
    """90-NF: restore and both forks of a bundle one may not see are 404 with the same sentence, and a restore's key keeps no
    such answer; a new bundle of somebody else's agent is 404 too, every other refusal of a new bundle stays 400."""
    from fastapi import HTTPException
    from agentvault_registry.routers import bundles as R
    kept, storage = [], FakeStorage()
    monkeypatch.setattr(S, "get_bundle_storage", lambda: storage)

    async def nothing(*a, **k):
        return None, None

    async def store(*a, **k):
        kept.append(a)
    monkeypatch.setattr(S, "idempotency_lookup", nothing)
    monkeypatch.setattr(S, "idempotency_store", store)
    who = type("D", (), {"id": STRANGER, "name": "s", "email": "s@example.org", "is_admin": False})()
    agent = type("A", (), {"creator_developer_id": STRANGER, "did": "did:a:s"})()
    fork = R.ForkRequest()
    for call in (lambda: R.restore_bundle("bnd-1", R.RestoreRequest(), idempotency_key="k1", current_developer=who, db=FakeDB()),
                 lambda: R.fork_bundle("bnd-1", fork, current_developer=who, db=FakeDB()),
                 lambda: R.fork_bundle_as_agent("0b7e7c1e-1111-4222-8333-944444444444", fork, agent=agent, db=FakeDB())):
        with pytest.raises(HTTPException) as e:
            asyncio.run(call())
        assert (e.value.status_code, e.value.detail) == (404, "Bundle not found")
    assert kept == [] and storage.reads == 0

    async def eligible(*a, **k):
        return None
    monkeypatch.setattr(R, "_validate_publish_eligibility", eligible)

    async def nobody(db, did, dev_id):
        return None
    monkeypatch.setattr(S, "_fetch_agent_full", nobody)
    for kind, want in (("snapshot", (404, "Agent did:a:other not found or not owned by you")), ("no-such-kind", (400, None))):
        body = R.CreateBundleRequest.model_construct(agent_dids=["did:a:other"], name="n", kind=kind)     # past the field's pattern
        with pytest.raises(HTTPException) as e:
            asyncio.run(R.create_bundle(body, current_developer=who, db=FakeDB()))
        assert e.value.status_code == want[0] and (want[1] is None or e.value.detail == want[1])


def test_the_forge_template_reads_what_a_fork_answers(monkeypatch):
    """90-NF: the template read "bundle_id", which a fork never answers, so its own fork always came back empty."""
    import re
    from pathlib import Path
    from agentvault_registry.routers import bundles as R

    async def restored(**kwargs):
        return {"success": True, "produced_agents": [{"did": "did:a:copy"}], "warnings": [], "errors": [], "install_id": "i"}

    async def child(*a, **k):
        return "child-1"
    monkeypatch.setattr(R, "_restored", restored)
    monkeypatch.setattr(R, "_fork_create_child", child)
    monkeypatch.setattr(R, "_emit_bundle", lambda *a, **k: None)
    agent = type("A", (), {"creator_developer_id": OWNER, "did": "did:a:o"})()
    answer = asyncio.run(R.fork_bundle_as_agent("0b7e7c1e-1111-4222-8333-944444444444", R.ForkRequest(), agent=agent, db=FakeDB()))
    template = (Path(R.__file__).parents[1] / "agent_templates" / "self-improving-coder" / "src" / "main.py.j2").read_text()
    method = template.split("def fork_bundle(", 1)[1].split("\n    # ", 1)[0]
    (key,) = re.findall(r'\.json\(\) or \{\}\)\.get\("(\w+)"\)', method)
    assert answer.get(key) == "child-1", key

