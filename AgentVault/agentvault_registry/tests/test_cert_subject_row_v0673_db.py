"""V0673 73-F2 (order gwo_a6ba1212204d2e37b6805c50; found by 73-R3's gate on V0672, work room seq 956-960), on a REAL PostgreSQL through the
REAL delivery (services/regulatory_certificates.deliver and withdraw): a certificate goes to its subject's OWN peer row, never to an operator that
shares the certified frame's trust domain.

Measured on V0672: the delivery took the FIRST active peer row with the subject's trust domain, and a cloud operator's row shares its parent
frame's trust domain, so Beta's certificate went to Beta's operator (sbxbetaop) and Beta never held it.

Pinned (the order's list): a frame and its operator sharing a trust domain, the operator's row the older one: the delivery goes to the frame; the
operator as the certificate's subject (named by its registry name or its base_url) goes to the operator; two rows that both answer for one
subject are refused with both named and nothing is sent. Beside them: no frame row (only an operator's) delivers nothing rather than guessing;
a frame named by a display name its row does not carry still reaches its frame row; the withdrawal follows the same rule; the certified frame's
check of its regulator reads the regulator's frame row, never an operator sharing its trust domain.

RED before: `_subject_peer` returned the first row of the trust domain. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
The wire (`send`) is recorded, not dialled.
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import regulatory_certificates as rc  # noqa: E402

BETA_TD = "sandbox-b.test"


@pytest.fixture
async def regulator(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True))
        await db.commit()
    sent = []

    async def send(db, peer_name, path, body):
        sent.append((peer_name, path))
        return 200, {"held": True}
    monkeypatch.setattr(rc, "send", send)

    async def own_role(db):
        return {}
    monkeypatch.setattr(rc, "_own_role", own_role)
    yield SimpleNamespace(mk=mk, sent=sent)
    await engine.dispose()


async def peer(w, name, *, td=BETA_TD, peer_type="frame", url=None, status="ACTIVE"):
    async with w.mk() as db:
        row = models.PeerRegistry(owner_developer_id=1, name=name, base_url=url or f"https://{name.lower().replace(' ', '-')}.example:8443",
                                  admin_contact_email="ops@example.org", status=status, discovery_auth_info={}, peer_type=peer_type,
                                  trust_domain=td)
        db.add(row)
        await db.commit()
        return row.id


async def certificate(w, *, name="Sandbox Beta", td=BETA_TD, h="c" * 64):
    now = dt.datetime.now(dt.timezone.utc)
    async with w.mk() as db:
        db.add(models.IssuedCertificate(hash=h, subject_trust_domain=td, subject_name=name, payload={"subject": {"trust_domain": td, "name": name}},
                                        jws="eyJ.x.y", approval_id="apr_x", issued_at=now, expires_at=now + dt.timedelta(days=90)))
        await db.commit()
    return h


async def deliver(w, h):
    async with w.mk() as db:
        cert = await db.get(models.IssuedCertificate, h)
        await rc.deliver(db, cert, "licence.jws")
    async with w.mk() as db:
        return await db.get(models.IssuedCertificate, h)


@pytest.mark.asyncio
async def test_a_frame_subject_goes_to_the_frame_row_never_the_operator_sharing_its_trust_domain(regulator):
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")             # the older row: the first the old lookup took
    await peer(regulator, "Sandbox Beta")
    cert = await deliver(regulator, await certificate(regulator))
    assert regulator.sent == [("Sandbox Beta", rc.FEDERATION_PATH)]
    assert cert.delivered_at is not None and cert.delivery_error is None


@pytest.mark.asyncio
async def test_a_frame_named_by_a_display_name_its_row_does_not_carry_still_reaches_its_frame_row(regulator):
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    await peer(regulator, "sandbox-b")                                          # the standup's stack name, not the card's registry name
    await deliver(regulator, await certificate(regulator, name="Sandbox Beta"))
    assert regulator.sent == [("sandbox-b", rc.FEDERATION_PATH)]


@pytest.mark.asyncio
@pytest.mark.parametrize("subject", ["sbxbetaop", "SBXBETAOP", "https://sbxbetaop.example:8443/"])   # its registry name, or its base_url
async def test_an_operator_named_as_the_subject_is_refused_and_nothing_is_sent(regulator, subject):
    """V0679 79-OPC (superseding 73-F2's "an operator subject goes to the operator's own row"): an operator is certified as an operator, through
    its parent frame (79-OPR's design, option A, 79-OPD). A frame's certificate naming it is refused here, before anything is sent."""
    await peer(regulator, "Sandbox Beta")
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    cert = await deliver(regulator, await certificate(regulator, name=subject))
    assert regulator.sent == [] and cert.delivered_at is None
    assert "cloud operator" in (cert.delivery_error or "") and "nothing is sent" in cert.delivery_error


@pytest.mark.asyncio
async def test_two_rows_for_one_subject_are_refused_with_both_named_and_nothing_is_sent(regulator):
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    await peer(regulator, "Sandbox Beta")
    await peer(regulator, "sandbox-b")                                          # a second frame row of the same trust domain
    cert = await deliver(regulator, await certificate(regulator, name="someone"))
    assert regulator.sent == [] and cert.delivered_at is None
    assert "Sandbox Beta" in cert.delivery_error and "sandbox-b" in cert.delivery_error and BETA_TD in cert.delivery_error


@pytest.mark.asyncio
async def test_with_no_frame_row_nothing_is_delivered_and_the_operator_is_never_guessed(regulator):
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    cert = await deliver(regulator, await certificate(regulator))
    assert regulator.sent == [] and cert.delivered_at is None and "frame" in cert.delivery_error and BETA_TD in cert.delivery_error


@pytest.mark.asyncio
async def test_an_inactive_frame_row_is_not_a_delivery_address(regulator):
    await peer(regulator, "Sandbox Beta", status="INACTIVE")
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    cert = await deliver(regulator, await certificate(regulator))
    assert regulator.sent == [] and cert.delivered_at is None


@pytest.mark.asyncio
async def test_the_withdrawal_goes_to_the_frame_row_too(regulator):
    await peer(regulator, "sbxbetaop", peer_type="cloud_operator")
    await peer(regulator, "Sandbox Beta")
    h = await certificate(regulator)
    async with regulator.mk() as db:
        await rc.withdraw(db, h, "test")
    assert regulator.sent == [("Sandbox Beta", rc.WITHDRAWALS_PATH)]


# V0676 76-RC (order gwo_02b02aa5395c4badb0add60c; the regulator gate on the rebuilt Sandbox Regulator, work room seq 1831): the card fan-out adds a
# DISCOVERED row for a peer frame under its card's display name, with its console address (443, where no client certificate is asked). The
# certificate names its subject by that display name, so the delivery took the discovered row: the POST reached the subject without the regulator's
# certificate, its licence lane answered for it, and Alpha refused (403 not_its_regulator), Beta too (403 'Invalid or revoked federation licence').
# A discovered row is never a delivery address; the frame's own row, on the federation lane, is.
async def _discovered_beside_the_frame(w):
    await peer(w, "sbxbetaop", peer_type="cloud_operator")
    await peer(w, "Sandbox Beta", peer_type="discovered", url="https://sandbox-b.example")     # the card's display name, the console address
    await peer(w, "sbx-beta", url="https://sandbox-b.example:8443")                           # the frame's own row, the federation lane


@pytest.mark.asyncio
async def test_a_discovered_row_carrying_the_subjects_display_name_is_never_the_delivery_address(regulator):
    await _discovered_beside_the_frame(regulator)
    cert = await deliver(regulator, await certificate(regulator, name="Sandbox Beta"))
    assert regulator.sent == [("sbx-beta", rc.FEDERATION_PATH)]
    assert cert.delivered_at is not None and cert.delivery_error is None


@pytest.mark.asyncio
async def test_the_withdrawal_skips_the_discovered_row_too(regulator):
    await _discovered_beside_the_frame(regulator)
    h = await certificate(regulator, name="Sandbox Beta")
    async with regulator.mk() as db:
        await rc.withdraw(db, h, "test")
    assert regulator.sent == [("sbx-beta", rc.WITHDRAWALS_PATH)]


@pytest.mark.asyncio
async def test_a_discovered_row_alone_delivers_nothing(regulator):
    await peer(regulator, "Sandbox Beta", peer_type="discovered", url="https://sandbox-b.example")
    cert = await deliver(regulator, await certificate(regulator, name="Sandbox Beta"))
    assert regulator.sent == [] and cert.delivered_at is None and "no active peer row" in (cert.delivery_error or "")


@pytest.mark.asyncio
async def test_the_certified_frame_reads_its_regulators_frame_row_never_an_operator_sharing_its_trust_domain(regulator):
    """receive() checks the regulator's licence verdict on the regulator's peer row: the frame's, not an operator's (which holds none)."""
    await peer(regulator, "regop", td="regulator.test", peer_type="cloud_operator")
    await peer(regulator, "Sandbox Regulator", td="regulator.test")
    async with regulator.mk() as db:
        row = await rc._subject_peer(db, "regulator.test")
    assert row.name == "Sandbox Regulator"
    await peer(regulator, "sandbox-r", td="regulator.test")
    async with regulator.mk() as db:
        with pytest.raises(rc.CertRefusal) as e:
            await rc._subject_peer(db, "regulator.test")
    assert e.value.status == 409 and "Sandbox Regulator" in e.value.sentence and "sandbox-r" in e.value.sentence
