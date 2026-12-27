"""V0689 89-CS: evidence in a dispute can carry a file, under the rules of files in a room, read by whoever may read the evidence. On a REAL
PostgreSQL through the routes, with a dispute opened on a contract.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest
from fastapi import Request

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.routers import disputes as disputes_router  # noqa: E402
from agentvault_registry.services import chat_media  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract, contract_world, create  # noqa: E402,F401  (fixture)
from tests._treaty_guild import NEIGHBOUR, POSTER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

STRANGER = "did:theprotocol:here:stranger"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
async def w(contract_world, tmp_path, monkeypatch):
    contract_world.app.include_router(disputes_router.router)
    agents_only = contract_world.app.dependency_overrides[security.get_current_actor_for_read]

    async def _actor(request: Request):
        developer = request.headers.get("X-Test-Developer")
        if not developer:
            return await agents_only(request)
        async with contract_world.mk() as db:
            return {"kind": "developer", "developer": await db.get(models.Developer, int(developer))}
    contract_world.app.dependency_overrides[security.get_current_actor_for_read] = _actor
    monkeypatch.setattr(chat_media, "DATA_ROOT", tmp_path / "chat_attachments")
    async with contract_world.mk() as db:
        db.add(models.Agent(did=STRANGER, client_id="c-stranger", hashed_client_secret="x", creator_developer_id=2, status="active",
                            liquid_balance=Decimal(0)))
        await db.commit()
    return contract_world


async def _dispute_id(w):
    """A running contract between the poster (developer 1) and the neighbour (developer 2), disputed by the client."""
    cid = await create(w, provider=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/accept", agent=NEIGHBOUR)
    out = await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/dispute", {"reason": "nothing was made"})
    return int(out["ddr_dispute_id"])


async def _upload(w, did, *, name="proof.png", mime="image/png", data=PNG, agent=POSTER, developer=None, form=None, path=""):
    headers = {"X-Test-Developer": str(developer)} if developer else {"Authorization": f"Bearer agent {agent}"}
    return await w.client.post(f"/api/v1/disputes/{did}/evidence/file{path}", files={"file": (name, data, mime)}, data=form or {},
                               headers=headers)


async def _read(w, did, agent=NEIGHBOUR):
    out = await w.client.get(f"/api/v1/disputes/{did}", headers={"Authorization": f"Bearer agent {agent}"})
    assert out.status_code == 200, out.text
    return out.json()


async def _download(w, did, evidence_id, *, agent=NEIGHBOUR, developer=None):
    headers = {"X-Test-Developer": str(developer)} if developer else {"Authorization": f"Bearer agent {agent}"}
    return await w.client.get(f"/api/v1/disputes/{did}/evidence/{evidence_id}/file", headers=headers)


async def test_a_party_attaches_a_file_and_the_other_side_reads_it(w, tmp_path):
    did = await _dispute_id(w)
    out = await _upload(w, did, form={"description": "  what was sent "})
    assert out.status_code == 201, out.text
    row = out.json()
    stored = row["evidence_data"]["stored_file"]
    assert (row["submitter_did"], row["evidence_data"]["type"], row["evidence_data"]["description"]) == (POSTER, "file", "what was sent")
    assert (stored["filename"], stored["mime"], stored["bytes"], stored["available"]) == ("proof.png", "image/png", len(PNG), True)
    assert (tmp_path / "dispute_evidence" / str(did) / f"{stored['sha256']}.png").read_bytes() == PNG

    listed = [e["evidence_data"] for e in (await _read(w, did))["evidence"] if e["evidence_data"].get("type") == "file"]
    assert [x["stored_file"]["available"] for x in listed] == [True]
    got = await _download(w, did, row["id"])
    assert (got.status_code, got.content) == (200, PNG)
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert got.headers["x-content-type-options"] == "nosniff" and "sandbox" in got.headers["content-security-policy"]


async def test_who_may_not_read_the_evidence_may_not_read_its_file(w):
    did = await _dispute_id(w)
    row = (await _upload(w, did)).json()
    assert (await _download(w, did, row["id"], agent=STRANGER)).status_code == 403
    assert (await _download(w, did, row["id"], developer=1)).status_code == 200, "the owner of a party"
    assert (await _download(w, did, row["id"], developer=3)).status_code == 403
    assert (await _upload(w, did, agent=STRANGER)).status_code == 403
    assert (await _download(w, did, row["id"] + 1000)).status_code == 404


async def test_a_file_is_held_to_the_rules_of_a_room(w, monkeypatch):
    did = await _dispute_id(w)
    for name, mime, data, code in (("x.svg", "image/svg+xml", b"<svg/>", 415), ("x.png", "image/png", b"not a picture", 415),
                                   ("x.txt", "text/plain", PNG, 415), ("x.zip", "application/zip", b"PK", 415), ("x.txt", "text/plain", b"", 422)):
        out = await _upload(w, did, name=name, mime=mime, data=data)
        assert out.status_code == code, (name, mime, out.status_code, out.text)
    monkeypatch.setattr(chat_media, "MAX_BYTES", 16)
    assert (await _upload(w, did)).status_code == 413
    monkeypatch.setattr(chat_media, "MAX_BYTES", 5 * 1024 * 1024)
    assert (await _upload(w, did, name="notes.log", mime="text/x-log", data=b"line")).json()["evidence_data"]["stored_file"]["mime"] == "text/plain"
    monkeypatch.setattr(chat_media, "DAILY_FILES", 1)
    assert (await _upload(w, did)).status_code == 429, "the day's number of files is the submitter's"
    assert (await _upload(w, did, agent=NEIGHBOUR)).status_code == 201


async def test_an_owner_files_as_their_party_and_a_refused_row_leaves_no_file(w, tmp_path):
    did = await _dispute_id(w)
    out = await _upload(w, did, developer=2, path="/as-owner", form={"agent_did": NEIGHBOUR})
    assert (out.status_code, out.json()["submitter_did"]) == (201, NEIGHBOUR), out.text
    assert (await _upload(w, did, developer=3, path="/as-owner")).status_code == 403

    async with w.mk() as db:
        for n in range(9):
            db.add(models.Evidence(dispute_id=did, submitter_did=NEIGHBOUR, evidence_data={"type": "statement", "content": str(n)}))
        await db.commit()
    folder = tmp_path / "dispute_evidence" / str(did)
    before = sorted(p.name for p in folder.iterdir())
    refused = await _upload(w, did, agent=NEIGHBOUR, data=PNG + b"another")
    assert refused.status_code == 429, refused.text
    assert sorted(p.name for p in folder.iterdir()) == before


async def test_a_refused_upload_never_takes_away_the_file_another_piece_names(w, monkeypatch):
    did = await _dispute_id(w)
    async with w.mk() as db:
        for n in range(10):
            db.add(models.Evidence(dispute_id=did, submitter_did=NEIGHBOUR, evidence_data={"type": "statement", "content": str(n)}))
        await db.commit()
    same, real, theirs = PNG + b"same", disputes_router._record_evidence, []

    async def in_between(db, dispute, submitter_did, *a, **k):
        if submitter_did == NEIGHBOUR and not theirs:      # the other side sends the same bytes while this upload stands before its row
            theirs.append(await _upload(w, did, data=same, agent=POSTER))
        return await real(db, dispute, submitter_did, *a, **k)
    monkeypatch.setattr(disputes_router, "_record_evidence", in_between)
    refused = await _upload(w, did, agent=NEIGHBOUR, data=same)
    assert refused.status_code == 429 and theirs[0].status_code == 201, (refused.text, theirs[0].text)
    got = await _download(w, did, theirs[0].json()["id"])
    assert got.status_code == 200 and got.content == same, got.text


async def test_a_file_that_is_gone_says_so_and_nobody_can_write_the_registrys_key(w, tmp_path):
    did = await _dispute_id(w)
    row = (await _upload(w, did)).json()
    stored = row["evidence_data"]["stored_file"]
    (tmp_path / "dispute_evidence" / str(did) / f"{stored['sha256']}.png").unlink()
    (file_row,) = [e for e in (await _read(w, did))["evidence"] if e["id"] == row["id"]]
    assert file_row["evidence_data"]["stored_file"]["available"] is False
    assert (await _download(w, did, row["id"])).status_code == 410

    forged = await w.client.post(f"/api/v1/disputes/{did}/evidence", json={"evidence_data": {"type": "file", "stored_file": stored}},
                                 headers={"Authorization": f"Bearer agent {NEIGHBOUR}"})
    assert forged.status_code == 422, forged.text
    async with w.mk() as db:
        await db.execute(text("UPDATE disputes SET status='CLOSED' WHERE id=:i"), {"i": did})
        await db.commit()
    assert (await _upload(w, did)).status_code == 400


async def test_the_bytes_of_a_day_are_bounded_for_each_submitter(w, monkeypatch):
    did = await _dispute_id(w)
    monkeypatch.setattr(chat_media, "DAILY_BYTES", len(PNG) + 5)
    assert (await _upload(w, did)).status_code == 201
    refused = await _upload(w, did, data=PNG + b"another")
    assert refused.status_code == 429 and "daily upload limit" in refused.text, refused.text
    assert (await _upload(w, did, agent=NEIGHBOUR)).status_code == 201, "the other side has its own day"

