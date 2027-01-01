"""92-CN point 7: a payee on another registry hears that a payment its agent took up ran out, or ended because the payer is
revoked. One database plays both registries in turn: first the payer's (the payee is no agent here), then the payee's home
(the agent is made, and the notice that was sent is given to the home's route). The call between the two is the double.

A REAL Postgres database it may wipe (FIRMS_TEST_DB); skipped without it."""
from __future__ import annotations

import asyncio
import datetime as dt
import os

import pytest

# the skip stands under this file's own name: the module imported below skips at its import, and CI counts a skip by the file it names
if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import _count, world  # noqa: E402,F401
from tests.test_stop_89lh_db import PROVIDER, _do, _keep, _stop, _token  # noqa: E402

FAR = "did:theprotocol:other.example:11111111-2222-4333-8444-555555555555"
HOME, HERE = "Other Network", "Payer Network"
FROM_HERE = "spiffe://payer.example/service/registry"
UNPAID = "Work went unpaid: its authorization expired"


@pytest.fixture()
async def two(world, monkeypatch):
    """Peer rows for both sides, the sweep on this database, and the lines the owners would hear."""
    from agentvault_registry import models
    from agentvault_registry.background_tasks import a2a_payment_expiry as exp, push_notify
    from agentvault_registry.services import payee_notice
    async with world() as s:
        for name, domain in ((HOME, "other.example"), (HERE, "payer.example")):
            s.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{domain}:8443", status="ACTIVE",
                                      trust_domain=domain, peer_type="frame", admin_contact_email="ops@example.org",
                                      discovery_auth_info={}))
        await s.commit()
    monkeypatch.setattr(exp, "async_session_factory", world)

    said, sent, answers = [], [], []

    async def tell(event, dids, *, title, message, **k):
        # as the real notifier: a line reaches the owners of agents of this registry, and an agent of another has none here
        async with world() as db:
            own = [d for d in dids if (await db.execute(text("SELECT 1 FROM agents WHERE did = :d"), {"d": d})).scalar()]
        if own:
            said.append((own, title, message))

    async def post(db, home, payload):
        sent.append((home, payload))
        answer = answers.pop(0) if answers else 200
        if answer is None:
            raise OSError("no route to host")
        return answer

    monkeypatch.setattr(push_notify, "notify_agent_owners", tell)
    monkeypatch.setattr(payee_notice, "post", post)

    async def sweep():
        await exp._expire_stale_tokens()
        await _quiet()

    async def open_notices():
        return await _count(world, "SELECT count(*) FROM a2a_payee_notices WHERE heard_from = '' AND done_at IS NULL")

    async def later():
        await _do(world, "UPDATE a2a_payee_notices SET tried_at = now() - interval '2 hours' WHERE done_at IS NULL")

    async def lapsed(tok, *, payee=FAR, status="consumed"):
        return await _token(world, tok, status=status, payee=payee, ttl=-60)

    class Two:
        pass
    w = Two()
    w.mk, w.said, w.sent, w.answers, w.sweep, w.open, w.later, w.lapsed = world, said, sent, answers, sweep, open_notices, later, lapsed
    return w


async def _quiet():
    """The notices run in tasks of their own: let them finish."""
    left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    if left:
        await asyncio.wait(left, timeout=10)


async def _at_home(w, payload, *, caller=FROM_HERE):
    from agentvault_registry.routers import a2a_payment as ap
    async with w.mk() as s:
        heard = await ap.receive_payee_notice(ap.PayeeNoticeIn(**payload), db=s, peer_spiffe_id=caller)
    await _quiet()
    return heard


async def _agent_here(w, did):
    from agentvault_registry import models
    then = dt.datetime.now(dt.timezone.utc)
    async with w.mk() as s:
        s.add(models.Agent(did=did, client_id="c-far", hashed_client_secret="x", creator_developer_id=2, status="active",
                           created_at=then, enforcement_status="active", reputation_bond_status="none", mtls_enabled=False,
                           is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.commit()


def _to_far(w):
    return [line for line in w.said if line[0] == [FAR]]


async def test_a_taken_up_payment_that_lapses_is_told_to_the_payees_home_once(two):
    w = two
    tid = await w.lapsed("apt_far_0001")
    await w.sweep()
    assert [(home, p["payee_did"], p["reason"], [t["token_id"] for t in p["payments"]]) for home, p in w.sent] == [
        (HOME, FAR, "expired", [tid])]
    assert w.sent[0][1]["payments"][0]["amount"] == "2.000000"
    assert await w.open() == 0
    await w.sweep()
    assert len(w.sent) == 1, "said once"


async def test_the_home_tells_its_owner_the_sentence_a_payee_here_hears_once_per_payment(two):
    w = two
    await w.lapsed("apt_far_0001")
    await w.lapsed("apt_far_0002")
    await w.sweep()
    assert len(w.sent) == 1, "one call for a burst of lapses"
    payload = w.sent[0][1]
    await _agent_here(w, FAR)
    assert (await _at_home(w, payload))["heard"] == 2
    assert [(t, m) for _, t, m in _to_far(w)] == [(UNPAID,
                                                   f"2 payments your agent {FAR} took up expired before they were settled, "
                                                   "so the work was not paid.")]
    assert (await _at_home(w, payload))["heard"] == 0
    assert len(_to_far(w)) == 1, "a notice sent twice rings once"


async def test_a_first_try_that_found_nobody_is_tried_again(two):
    w = two
    w.answers.extend([None, 421])
    await w.lapsed("apt_far_0001")
    await w.sweep()
    assert await w.open() == 1
    await w.sweep()
    assert len(w.sent) == 1, "not at once: it waits"
    await w.later()
    await w.sweep()                                    # the home says the payee is no agent of it (its card is not there yet)
    assert await w.open() == 1
    await w.later()
    await w.sweep()
    assert len(w.sent) == 3 and await w.open() == 0


async def test_an_older_release_refuses_the_notice_and_that_ends_it(two):
    w = two
    w.answers.append(404)
    await w.lapsed("apt_far_0001")
    await w.sweep()
    await w.later()
    await w.sweep()
    assert len(w.sent) == 1 and await w.open() == 0


async def test_a_payment_that_ends_because_its_payer_is_revoked_is_told_too(two):
    w = two
    tid = await _token(w.mk, "apt_far_0009", status="consumed", payee=FAR, ttl=60)
    await _stop(w.mk, value="revoked")
    await _keep(w.mk)
    await _quiet()
    await w.sweep()
    assert [(p["reason"], [t["token_id"] for t in p["payments"]]) for _, p in w.sent] == [("payer_revoked", [tid])]
    await _agent_here(w, FAR)
    await _at_home(w, w.sent[0][1])
    assert [t for _, t, _ in _to_far(w)] == ["Work went unpaid: the payer was revoked"]


async def test_a_payee_here_and_a_payment_nobody_took_up_send_nothing(two):
    w = two
    await w.lapsed("apt_near_001", payee=PROVIDER)
    await w.lapsed("apt_far_0003", status="authorized")
    await w.sweep()
    assert w.sent == [] and await _count(w.mk, "SELECT count(*) FROM a2a_payee_notices") == 0
    assert [t for d, t, _ in w.said if d == [PROVIDER]] == [UNPAID]


async def test_the_home_refuses_a_stranger_and_an_agent_that_is_not_its_own(two):
    w = two
    payload = {"payee_did": FAR, "reason": "expired", "payments": [{"token_id": "t-1", "amount": "2", "currency": "ECU"}]}
    with pytest.raises(HTTPException) as not_mine:
        await _at_home(w, payload)
    assert not_mine.value.status_code == 421
    await _agent_here(w, FAR)
    with pytest.raises(HTTPException) as stranger:
        await _at_home(w, payload, caller="spiffe://nobody.example/service/registry")
    assert stranger.value.status_code == 403
    assert w.said == []


def test_a_partner_network_reaches_the_route_only_while_the_a2a_act_is_on(monkeypatch):
    from agentvault_registry.services import payee_notice, treaty_acts
    monkeypatch.delenv("TREATY_A2A_MODE", raising=False)
    assert treaty_acts.route_act(*payee_notice.ROUTE) is None
    for mode in ("on", "closing"):
        monkeypatch.setenv("TREATY_A2A_MODE", mode)
        assert treaty_acts.route_act(*payee_notice.ROUTE) == treaty_acts.A2A
