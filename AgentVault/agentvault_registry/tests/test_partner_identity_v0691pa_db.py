"""V0691 91-PA: the look at a partner's identity and the act that puts it in place. Who may ask, what is refused before
anything is read, what the answer says, what is put in and what is written down. The partner is a real TLS server, our
identity server a stand-in that records what it was asked.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., a name starting test_).
Skipped, never silently passed.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG or not urlparse(PG).path.lstrip("/").startswith("test_"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry.services import partner_identity as pi  # noqa: E402
from tests import _audit_log_table  # noqa: E402
from tests.test_partner_identity_v0691pa import TD, Authority, Partner, Spire, document  # noqa: E402

OURS = document(Authority("ours").entry())
OUR_CODE = pi.trust_check_code(OURS)


class Mgr(Spire):
    local_trust_domain = "here.test"
    takes = True                        # False: the identity server refuses the copy
    keeps = None                        # what it holds after a set, when that is not what was sent

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.put, self.renewals = [], []

    async def read_own_bundle(self, fmt="spiffe"):
        return OURS, ""

    async def add_peer_bundle(self, trust_domain, body, format_hint="spiffe"):
        self.put.append((trust_domain, body, format_hint))
        if not self.takes:
            return SimpleNamespace(ok=False, message="the runner refused")
        self.bundles[f"spiffe://{trust_domain}"] = body if self.keeps is None else self.keeps
        return SimpleNamespace(ok=True, message="taken")

    async def ensure_federation_relationship(self, trust_domain, url):
        self.renewals.append((trust_domain, url))
        return True, {"decision": "already"}


def listing(url, td=TD):
    return f"Trust domain              : {td}\nBundle endpoint URL       : {url}\n"


@pytest.fixture()
async def maker():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from agentvault_registry import models

    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(c)
    make = async_sessionmaker(engine, expire_on_commit=False)
    async with make() as s:
        s.add(models.Developer(id=1, name="Admin", email="admin@example.com", hashed_password="x", is_admin=True, is_verified=True))
        s.add(models.Developer(id=2, name="Member", email="member@example.com", hashed_password="x", is_verified=True))
        await s.commit()
    yield make
    await engine.dispose()


async def _peer(make, pid=1, **over):
    from agentvault_registry import models

    fields = dict(id=pid, owner_developer_id=1, name=f"partner-{pid}", base_url=f"https://partner-{pid}.test", status="ACTIVE",
                  admin_contact_email="a@partner.test", discovery_auth_info={}, peer_type="frame", trust_domain=TD,
                  spiffe_bundle_endpoint_url="https://the-rows-address.invalid:1")
    fields.update(over)
    async with make() as s:
        s.add(models.PeerRegistry(**fields))
        await s.commit()


async def _look(make, mgr, monkeypatch, *, who=1, pid=1, by_key=False):
    return await _post(make, mgr, monkeypatch, "look", None, who=who, pid=pid, by_key=by_key)


async def _use(make, mgr, monkeypatch, code, *, who=1, pid=1, by_key=False):
    return await _post(make, mgr, monkeypatch, "use", {"check_code": code}, who=who, pid=pid, by_key=by_key)


async def _post(make, mgr, monkeypatch, act, body, *, who=1, pid=1, by_key=False):
    """The route as the app serves it: the real flag check, the real limiter, a session of developer `who`."""
    from agentvault_registry import models, security
    from agentvault_registry.database import get_db
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import federation_peers
    from agentvault_registry.services import frame_trust_manager as ftm

    async def db():
        async with make() as s:
            yield s

    async def session_of():
        async with make() as s:
            return await s.get(models.Developer, who)

    app = FastAPI()
    app.state.limiter = shared_limiter
    app.include_router(federation_peers.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[security.get_current_developer] = session_of
    monkeypatch.setattr(ftm, "get_frame_trust_manager", lambda: mgr)
    monkeypatch.setattr(security, "came_by_api_key", lambda: by_key)
    monkeypatch.setattr(shared_limiter, "enabled", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://here.test") as client:
        r = await client.post(f"/api/v1/federation/peers/{pid}/identity/{act}", json=body)
    return r.status_code, r.json()


async def test_only_a_signed_in_federation_administrator_may_look(maker, monkeypatch):
    await _peer(maker)
    mgr = Mgr()
    status, _ = await _look(maker, mgr, monkeypatch, who=2)
    assert status == 403
    status, body = await _look(maker, mgr, monkeypatch, by_key=True)
    assert status == 403 and "API key" in body["detail"]
    assert mgr.asked == []


@pytest.mark.parametrize("over,words", [
    (dict(status="INACTIVE"), "not active"),
    (dict(trust_domain=None), "no identity"),
    (dict(trust_domain="here.test"), "own network"),
    (dict(licence_state="revoked"), "licence is revoked"),
    (dict(licence_state="suspended"), "licence is suspended"),
    (dict(peer_type="partner", partner_root="root.test"), "treaty"),
])
async def test_a_partner_that_may_not_come_back_is_refused_before_anything_is_read(maker, monkeypatch, over, words):
    await _peer(maker, **over)
    mgr = Mgr()
    status, body = await _look(maker, mgr, monkeypatch)
    assert status == 409 and words in body["detail"], body
    assert mgr.asked == []


async def test_quarantine_a_withdrawn_licence_row_and_a_withdrawn_treaty_refuse_too(maker, monkeypatch):
    from agentvault_registry import models

    now = dt.datetime.now(dt.timezone.utc)
    await _peer(maker, pid=1, trust_domain="quarantined.test")     # a network of its own: its quarantine is nobody else's
    await _peer(maker, pid=2, operator_did="did:theprotocol:partner-two")
    await _peer(maker, pid=3, peer_type="partner", partner_root="root.test")
    async with maker() as s:
        s.add(models.FederatedRegistryCompliance(peer_registry_id=1, policy_json={}, policy_hash="0" * 64,
                                                 federation_status="quarantined"))
        s.add(models.FederationLicense(operator_name="someone", operator_did="did:theprotocol:partner-two",
                                       license_key_hash="h", license_key_prefix="p", status="revoked"))
        s.add(models.FederationPartnerOptIn(partner_trust_domain="root.test", partner_genesis_hash="0" * 64, withdrawn_at=now))
        await s.commit()
    mgr = Mgr()
    for pid, words in ((1, "quarantine"), (2, "licence is revoked"), (3, "treaty")):
        status, body = await _look(maker, mgr, monkeypatch, pid=pid)
        assert status == 409 and words in body["detail"], (pid, body)
    assert mgr.asked == []
    # a treaty that stands lets the look go on to the identity server
    async with maker() as s:
        s.add(models.FederationPartnerOptIn(partner_trust_domain="root.test", partner_genesis_hash="0" * 64))
        await s.commit()
    status, body = await _look(maker, mgr, monkeypatch, pid=3)
    assert body["detail"] == pi.NOT_RENEWED and mgr.asked


async def test_a_tie_that_renews_itself_is_refused_and_our_code_is_still_given(maker, monkeypatch):
    await _peer(maker)
    ca = Authority()
    held = document(ca.entry())
    with Partner(ca, held) as partner:
        status, body = await _look(maker, Mgr(listing(partner.url), {f"spiffe://{TD}": held}), monkeypatch)
    assert status == 409 and body == {"detail": pi.HEALTHY, "our_code": OUR_CODE, "reason": "healthy"}


async def test_an_identity_never_seen_is_said_with_every_code(maker, monkeypatch):
    await _peer(maker)
    old, new = Authority("old"), Authority("new")
    held, now_body = document(old.entry()), document(new.entry())
    with Partner(new, now_body) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        status, body = await _look(maker, mgr, monkeypatch)
    assert status == 200, body
    assert body["never_seen"] is True and body["same"] is False
    assert body["held"]["code"] == pi.trust_check_code(held)
    assert body["partner"]["code"] == pi.trust_check_code(now_body) and body["partner"]["read_at"]
    assert body["ours"] == {"code": OUR_CODE} and body["trust_domain"] == TD
    # nothing was asked of the identity server but to read
    assert [a[:2] for a in mgr.asked] == [["federation", "list"], ["bundle", "list"]]


async def test_a_copy_that_no_longer_opens_the_door_but_shares_an_authority(maker, monkeypatch):
    await _peer(maker)
    first, second = Authority("first"), Authority("second")
    held, now_body = document(first.entry()), document(first.entry(), second.entry())
    with Partner(second, now_body) as partner:
        status, body = await _look(maker, Mgr(listing(partner.url), {f"spiffe://{TD}": held}), monkeypatch)
    assert status == 200 and body["never_seen"] is False and body["same"] is False, body


async def test_no_held_copy_at_all(maker, monkeypatch):
    await _peer(maker)
    ca = Authority()
    with Partner(ca, document(ca.entry())) as partner:
        status, body = await _look(maker, Mgr(listing(partner.url)), monkeypatch)
    assert status == 200 and body["held"] is None and body["same"] is False and body["never_seen"] is False, body


async def test_no_entry_no_answer_and_an_ended_identity(maker, monkeypatch):
    await _peer(maker)
    status, body = await _look(maker, Mgr(listing("https://10.9.9.9", td="other.test")), monkeypatch)
    assert status == 409 and body == {"detail": pi.NOT_RENEWED, "our_code": OUR_CODE, "reason": "not_renewed"}
    status, body = await _look(maker, Mgr(listing("https://127.0.0.1:1")), monkeypatch)
    assert status == 502 and body == {"detail": pi.NO_ANSWER, "our_code": OUR_CODE, "reason": "no_answer"}
    ca = Authority("ended", ends_in=-dt.timedelta(hours=1))
    with Partner(ca, document(ca.entry())) as partner:
        status, body = await _look(maker, Mgr(listing(partner.url)), monkeypatch)
    assert status == 409 and body["detail"] == pi.ENDED


# -- the second act: use ----------------------------------------------------------------------------------------------
@pytest.fixture()
def told(monkeypatch):
    """The notices, and two more administrators beside the one who acts."""
    from agentvault_registry.background_tasks import push_notify

    said = []

    async def audience(name):
        return [1, 5, 6] if name == "admin" else []

    async def notify(type_key, people, **words):
        said.append((type_key, list(people), words))
        return len(said)

    monkeypatch.setattr(push_notify, "resolve_audience_developer_ids", audience)
    monkeypatch.setattr(push_notify, "notify", notify)
    return said


async def _record(make):
    async with make() as s:
        rows = (await s.execute(text("SELECT action, actor_id, target_id, details FROM security_audit_logs"))).all()
    return [(r[0], r[1], r[2], r[3] if isinstance(r[3], dict) else json.loads(r[3])) for r in rows]


def _apart():
    """We hold the old identity; the partner answers a new one, with an entry and a hint that are no authority."""
    old, new = Authority("old"), Authority("new")
    return document(old.entry()), document(new.entry(), {"use": "other-use", "kty": "EC"}, spiffe_refresh_hint=9999999), new


async def test_the_whole_code_puts_the_partners_identity_in_place_and_says_it(maker, monkeypatch, told):
    await _peer(maker)
    held, answered, signer = _apart()
    code = pi.trust_check_code(answered)
    with Partner(signer, answered) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        # typed as somebody reads it out: lower case, no spaces
        status, body = await _use(maker, mgr, monkeypatch, code.replace(" ", "").lower())
        url = partner.url
    assert status == 200, body
    assert body["held"]["code"] == code and body["as_compared"] is True and body["renewal_set_up"] is True
    assert body["ours"] == {"code": OUR_CODE} and body["trust_domain"] == TD and body["peer_id"] == 1
    # only what the code covers is put in: no other entry, no renewal hint from the address
    [(td, copy, fmt)] = mgr.put
    assert td == TD and fmt == "spiffe" and set(json.loads(copy)) == {"keys"}
    assert [k["use"] for k in json.loads(copy)["keys"]] == ["x509-svid"]
    assert mgr.renewals == [(TD, url)]
    [(action, actor, target, details)] = await _record(maker)
    assert (action, actor, target) == ("admin.peer_registry.identity.replaced", "1", "1")
    assert details["code_before"] == pi.trust_check_code(held) and details["code_now"] == code
    [(kind, people, words)] = told
    assert kind == "federation.identity_replaced" and people == [5, 6]      # not the one who did it
    assert code in words["message"] and "partner-1" in words["message"]


@pytest.mark.parametrize("typed", ["another", "half", "nothing-like-it", "ours"])
async def test_a_code_that_is_not_the_whole_code_of_the_address_changes_nothing(maker, monkeypatch, told, typed):
    await _peer(maker)
    held, answered, signer = _apart()
    code = pi.trust_check_code(answered)
    words = {"another": pi.trust_check_code(held), "half": code[:len(code) // 2], "nothing-like-it": " ".join(["0000"] * 16),
             "ours": OUR_CODE}[typed]
    with Partner(signer, answered) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        status, body = await _use(maker, mgr, monkeypatch, words)
    assert status == 409 and body == {"detail": pi.MISMATCH, "our_code": OUR_CODE, "reason": "mismatch"}, body
    assert mgr.put == [] and mgr.renewals == [] and told == [] and await _record(maker) == []


async def test_an_identity_that_changed_between_the_two_acts_is_not_put_in(maker, monkeypatch, told):
    await _peer(maker)
    held, first, signer = _apart()
    with Partner(signer, first) as partner:
        status, looked = await _look(maker, Mgr(listing(partner.url), {f"spiffe://{TD}": held}), monkeypatch)
    assert status == 200, looked
    other = Authority("third")
    with Partner(other, document(other.entry())) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        status, body = await _use(maker, mgr, monkeypatch, looked["partner"]["code"])
    assert status == 409 and body["detail"] == pi.MISMATCH and mgr.put == [], body


async def test_what_may_not_be_done_is_refused_and_nothing_changes(maker, monkeypatch, told):
    await _peer(maker, pid=1)
    await _peer(maker, pid=2, status="INACTIVE")
    ca = Authority()
    good = document(ca.entry())
    code = pi.trust_check_code(good)
    with Partner(ca, good) as partner:
        healthy = Mgr(listing(partner.url), {f"spiffe://{TD}": good})
        status, body = await _use(maker, healthy, monkeypatch, code)
        assert status == 409 and body["detail"] == pi.HEALTHY and healthy.put == [], body
        for kwargs, expected in ((dict(who=2), 403), (dict(by_key=True), 403), (dict(pid=2), 409), (dict(pid=99), 404)):
            mgr = Mgr(listing(partner.url))
            status, body = await _use(maker, mgr, monkeypatch, code, **kwargs)
            assert status == expected and mgr.put == [] and mgr.asked == [], (kwargs, status, body)
    assert told == [] and await _record(maker) == []


async def test_a_copy_the_identity_server_does_not_take_is_said_and_not_recorded(maker, monkeypatch, told):
    await _peer(maker)
    held, answered, signer = _apart()
    with Partner(signer, answered) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        mgr.takes = False
        status, body = await _use(maker, mgr, monkeypatch, pi.trust_check_code(answered))
    assert status == 502 and body["detail"] == pi.NOT_TAKEN, body
    assert mgr.renewals == [] and told == [] and await _record(maker) == []


async def test_the_answer_says_what_is_held_not_what_was_sent(maker, monkeypatch, told):
    await _peer(maker)
    held, answered, signer = _apart()
    with Partner(signer, answered) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        mgr.keeps = document(Authority("something-else").entry())
        status, body = await _use(maker, mgr, monkeypatch, pi.trust_check_code(answered))
    assert status == 200 and body["as_compared"] is False and body["held"]["code"] == pi.trust_check_code(mgr.keeps), body


# -- who may be read at all, and what there is to say when there is nothing to put in ------------------------------------
async def test_the_newest_licence_counts_not_any_older_one(maker, monkeypatch):
    from agentvault_registry import models

    then = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)
    later = then + dt.timedelta(days=20)
    await _peer(maker, pid=1, name="withdrawn-since")
    await _peer(maker, pid=2, name="granted-again")
    async with maker() as s:
        for who, old, new in (("withdrawn-since", "active", "revoked"), ("granted-again", "revoked", "active")):
            for n, (status, when) in enumerate(((old, then), (new, later))):
                s.add(models.FederationLicense(operator_name=who, operator_did=f"did:theprotocol:{who}-{n}", license_key_hash=f"{who}-{n}",
                                               license_key_prefix="p", status=status, issued_at=when))
        await s.commit()
    mgr = Mgr()
    status, body = await _look(maker, mgr, monkeypatch, pid=1)
    assert status == 409 and "licence is revoked" in body["detail"] and mgr.asked == [], body
    status, body = await _look(maker, mgr, monkeypatch, pid=2)
    assert body["detail"] == pi.NOT_RENEWED and mgr.asked, body     # it went on to the identity server


async def test_a_quarantine_on_another_row_of_the_same_network_counts_an_operators_does_not(maker, monkeypatch):
    from agentvault_registry import models

    await _peer(maker, pid=1, name="net")
    await _peer(maker, pid=2, name="NET", status="INACTIVE")
    await _peer(maker, pid=3, name="an-operator", peer_type="cloud_operator", status="ACTIVE")
    async with maker() as s:
        s.add(models.FederatedRegistryCompliance(peer_registry_id=3, policy_json={}, policy_hash="0" * 64,
                                                 federation_status="quarantined"))
        await s.commit()
    mgr = Mgr()
    status, body = await _look(maker, mgr, monkeypatch, pid=1)
    assert body["detail"] == pi.NOT_RENEWED, body                   # only the operator is in quarantine
    async with maker() as s:
        s.add(models.FederatedRegistryCompliance(peer_registry_id=2, policy_json={}, policy_hash="0" * 64,
                                                 federation_status="blacklisted"))
        await s.commit()
    mgr = Mgr()
    status, body = await _look(maker, mgr, monkeypatch, pid=1)
    assert status == 409 and "quarantine" in body["detail"] and mgr.asked == [], body


async def test_an_operator_is_told_that_it_has_no_identity_of_its_own(maker, monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:an-operator")
    await _peer(maker)
    mgr = Mgr()
    for act in (_look(maker, mgr, monkeypatch), _use(maker, mgr, monkeypatch, "0000")):
        status, body = await act
        assert status == 409 and body["detail"] == pi.OPERATOR, body
    assert mgr.asked == [] and mgr.put == []


async def test_a_copy_that_is_already_the_right_one_is_not_put_in_again(maker, monkeypatch, told):
    await _peer(maker)
    ours_of_theirs, other = Authority("theirs"), Authority("signs-the-address")
    held = document(ours_of_theirs.entry())
    # the address answers the identity we hold, under a certificate our copy does not open
    with Partner(other, held) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        status, body = await _look(maker, mgr, monkeypatch)
        assert status == 200 and body["same"] is True and body["note"] == pi.ALREADY_RIGHT, body
        status, body = await _use(maker, mgr, monkeypatch, pi.trust_check_code(held))
    assert status == 409 and body == {"detail": pi.ALREADY_RIGHT, "our_code": OUR_CODE, "reason": "already_right"}, body
    assert mgr.put == [] and told == [] and await _record(maker) == []


async def test_with_no_copy_at_all_the_look_says_so(maker, monkeypatch):
    await _peer(maker)
    ca = Authority()
    with Partner(ca, document(ca.entry())) as partner:
        status, body = await _look(maker, Mgr(listing(partner.url)), monkeypatch)
    assert status == 200 and body["note"] == pi.NO_COPY and body["held"] is None, body


async def test_the_act_has_one_place_per_network(maker, monkeypatch):
    await _peer(maker, pid=1, name="net")
    await _peer(maker, pid=2, name="its-operator", peer_type="cloud_operator")
    await _peer(maker, pid=3, name="seen-twice", peer_type="discovered")
    await _peer(maker, pid=4, name="only-heard-of", peer_type="discovered", trust_domain="other-net.test")
    mgr = Mgr()
    for pid in (2, 3):
        status, body = await _look(maker, mgr, monkeypatch, pid=pid)
        assert status == 409 and body["detail"] == pi.NOT_THE_NETWORKS_ROW and mgr.asked == [], (pid, body)
    # a network with no row of its own: its one row is the place
    status, body = await _look(maker, mgr, monkeypatch, pid=4)
    assert body["detail"] == pi.NOT_RENEWED and mgr.asked, body


async def test_the_row_itself_counts_whatever_its_kind(maker, monkeypatch):
    from agentvault_registry import models

    await _peer(maker, pid=1, name="only-heard-of", peer_type="discovered")
    async with maker() as s:
        s.add(models.FederatedRegistryCompliance(peer_registry_id=1, policy_json={}, policy_hash="0" * 64,
                                                 federation_status="quarantined"))
        await s.commit()
    mgr = Mgr()
    status, body = await _look(maker, mgr, monkeypatch)
    assert status == 409 and "quarantine" in body["detail"] and mgr.asked == [], body


async def test_the_log_says_it_even_when_the_record_fails(maker, monkeypatch, caplog):
    await _peer(maker)
    held, answered, signer = _apart()
    code = pi.trust_check_code(answered)

    async def fails(*args, **kwargs):
        raise RuntimeError("the record could not be written")

    monkeypatch.setattr(pi, "_record", fails)
    with Partner(signer, answered) as partner:
        mgr = Mgr(listing(partner.url), {f"spiffe://{TD}": held})
        with caplog.at_level("WARNING", logger="agentvault_registry.services.partner_identity"), pytest.raises(RuntimeError):
            await _use(maker, mgr, monkeypatch, code)
    assert mgr.put and any("a new copy was taken" in m and code in m and pi.trust_check_code(held) in m and "partner-1" in m
                           for m in caplog.messages), caplog.messages


# -- the licence is the network's, under whatever name it was filed ------------------------------------------------------
def _licence(operator_name, operator_did, status, n=0):
    from agentvault_registry import models

    return models.FederationLicense(operator_name=operator_name, operator_did=operator_did, license_key_hash=f"{operator_name}-{n}",
                                    license_key_prefix="p", status=status,
                                    issued_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30 - n))


async def _withdrawn(maker, pid):
    from agentvault_registry import models
    from agentvault_registry.services.federation_license_gate import licence_withdrawn

    async with maker() as s:
        return await licence_withdrawn(s, await s.get(models.PeerRegistry, pid))


async def test_a_networks_licence_is_found_under_another_spelling_and_stands_when_granted_again(maker):
    from agentvault_registry import models

    await _peer(maker, pid=1, name="asia")
    async with maker() as s:
        s.add(_licence("ASIA", f"spiffe://{TD}", "revoked"))
        await s.commit()
    assert await _withdrawn(maker, 1) == "revoked"
    # granted again under the same identity: the one row is taken up again, as a new frame invitation does it
    async with maker() as s:
        row = (await s.execute(select(models.FederationLicense))).scalar_one()
        row.status = "active"
        await s.commit()
    assert await _withdrawn(maker, 1) is None


async def test_an_operator_is_not_judged_by_its_parents_licence(maker):
    await _peer(maker, pid=1, name="parent")
    await _peer(maker, pid=2, name="hosted", peer_type="cloud_operator")
    await _peer(maker, pid=3, name="seen-there", peer_type="discovered")
    async with maker() as s:
        s.add(_licence("Parent Network", f"spiffe://{TD}", "revoked"))
        await s.commit()
    assert await _withdrawn(maker, 1) == "revoked"
    assert await _withdrawn(maker, 2) is None and await _withdrawn(maker, 3) is None


async def test_a_network_known_only_by_discovery_is_judged_by_its_licence_too(maker):
    await _peer(maker, pid=1, name="only-heard-of", peer_type="discovered")
    async with maker() as s:
        s.add(_licence("Another Spelling", f"spiffe://{TD}", "suspended"))
        await s.commit()
    assert await _withdrawn(maker, 1) == "suspended"


async def test_the_state_on_another_active_own_row_of_the_network_counts(maker):
    from agentvault_registry import models

    await _peer(maker, pid=1, name="net")
    await _peer(maker, pid=2, name="NET", status="INACTIVE", licence_state="revoked")
    await _peer(maker, pid=3, name="hosted", peer_type="cloud_operator", licence_state="revoked")
    assert await _withdrawn(maker, 1) is None                       # neither an inactive row nor an operator's counts
    async with maker() as s:
        (await s.get(models.PeerRegistry, 2)).status = "ACTIVE"
        await s.commit()
    assert await _withdrawn(maker, 1) == "revoked"
    mgr_reason = await _reason(maker, 1)
    assert mgr_reason == "This partner's licence is revoked."


async def _reason(maker, pid):
    from agentvault_registry import models

    async with maker() as s:
        return await pi.never_back_in(s, await s.get(models.PeerRegistry, pid), "here.test")


async def test_the_keeper_is_told_the_same(maker):
    from agentvault_registry import models
    from agentvault_registry.background_tasks.teg_partner_keeper import may_be_told

    await _peer(maker, pid=1, name="asia")
    async with maker() as s:
        assert await may_be_told(s, await s.get(models.PeerRegistry, 1))
        s.add(_licence("ASIA", f"spiffe://{TD}", "revoked"))
        await s.commit()
    async with maker() as s:
        assert not await may_be_told(s, await s.get(models.PeerRegistry, 1))


async def test_an_operator_is_no_network_even_where_its_parent_has_no_row(maker):
    await _peer(maker, pid=1, name="hosted", peer_type="cloud_operator")
    async with maker() as s:
        s.add(_licence("Parent Network", f"spiffe://{TD}", "revoked"))
        await s.commit()
    assert await _withdrawn(maker, 1) is None
    assert await _reason(maker, 1) == pi.NOT_THE_NETWORKS_ROW

