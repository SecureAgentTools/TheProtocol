"""V0691 90-SM numbers 20 and 21: a network decides about a partner for itself and its own operators, an operator for
itself alone. The three removal handlers, with the peer rows on a real database; the ledger is replaced by a list. And the
same for two other copied words: an operator's end is its own network's (M8), an agent is stopped and freed by its own (M9)."""
from __future__ import annotations

import asyncio
import json
import os
import types
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.background_tasks import reactor_agent_reinstated as rar  # noqa: E402
from agentvault_registry.background_tasks import reactor_agent_suspended as ras  # noqa: E402
from agentvault_registry.background_tasks import reactor_base  # noqa: E402
from agentvault_registry.background_tasks import reactor_federation_license_suspended as rls  # noqa: E402
from agentvault_registry.background_tasks import reactor_operator_application_revoked as roar  # noqa: E402
from agentvault_registry.background_tasks import reactor_peer_deactivated as rpd  # noqa: E402
from agentvault_registry.background_tasks import reactor_registry_quarantined as rrq  # noqa: E402
from agentvault_registry.services import partner_removal  # noqa: E402

OURS, OTHER, THIRD = "example.org", "b.example", "c.example"
OP, OP2 = "did:theprotocol:operator-1111111111111111", "did:theprotocol:operator-2222222222222222"
# name, kind, trust domain: our operator, the other network with its operator, a third network
ROWS = [("our-op", "cloud_operator", OURS), ("Net B", "frame", OTHER), ("b-op", "discovered", OTHER), ("net-c", "frame", THIRD)]
REACTORS = [(rrq.RegistryQuarantinedReactor, rrq, "remove_partner_on_teg"),
            (rpd.PeerRegistryDeactivatedReactor, rpd, "_remove_partner_on_teg"),
            (rls.FederationLicenseSuspendedReactor, rls, "remove_partner_on_teg")]


@pytest.fixture
async def rows(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OURS)
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(models.Developer(id=1, name="a", email="a@example.org", hashed_password="x", handle="a", is_verified=True))
        await db.flush()
        for name, kind, domain in ROWS:
            db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{name.lower().replace(' ', '-')}.example.net",
                                       peer_type=kind, trust_domain=domain, status="ACTIVE", discovery_auth_info={},
                                       admin_contact_email="admin@example.org"))
        await db.commit()
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    reactor_base._registered_leader_keys.clear()
    yield sessions
    reactor_base._registered_leader_keys.clear()
    await engine.dispose()


async def _removed(monkeypatch, data) -> list:
    """Which of the three handlers asked the ledger to take `data`'s partner off."""
    asked = []
    for cls, module, name in REACTORS:
        async def remove(teg_id, *, source_label="?", _cls=cls, **_):
            asked.append(_cls.__name__)
            return {"status": "removed", "total_partners": 1}
        monkeypatch.setattr(module, name, remove)
        reactor_base._registered_leader_keys.clear()
        await cls().handle_event(dict(data))
    return asked


ALL = [cls.__name__ for cls, _, _ in REACTORS]


def _copy(teg_id, decided_by="network", sender=OTHER):
    data = {"teg_id": teg_id, "_foreign_frame_id": sender}
    return {**data, "decided_by": decided_by} if decided_by else data


@pytest.mark.parametrize("data", [_copy("teg-b-op"), _copy("teg-b-op", None), _copy("teg-b-op", sender="spiffe://B.example")],
                         ids=["network", "older-release", "spelled-otherwise"])
async def test_a_networks_word_about_its_own_operator_counts_here(rows, monkeypatch, data):
    assert await _removed(monkeypatch, data) == ALL


@pytest.mark.parametrize("data", [_copy("teg-netc"), _copy("teg-netb"), _copy("teg-our-op"), _copy("teg-nobody"),
                                  _copy("teg-b-op", sender=THIRD), _copy("teg-b-op", OP)],
                         ids=["a-third-network", "the-sender-itself", "our-own-operator", "no-row", "not-the-senders-operator",
                              "the-senders-operator-decided"])
async def test_a_peers_other_words_change_nothing_here(rows, monkeypatch, data, caplog):
    caplog.set_level("INFO", logger=partner_removal.logger.name)
    assert await _removed(monkeypatch, data) == []
    assert caplog.text.count("changes nothing here") == len(ALL)
    async with rows() as db:
        assert (await db.execute(text("SELECT count(*) FROM teg_partners_removed"))).scalar_one() == 0


@pytest.mark.parametrize("me,decided_by,counts", [
    ("", "network", True), ("", None, True), ("", OP, False),
    (OP, "network", True), (OP, OP, True), (OP, OP2, False), (OP, None, True),
], ids=["own", "older-release", "an-operator-of-ours", "the-parents", "its-own", "a-siblings", "older-release-on-an-operator"])
async def test_an_event_of_this_store(rows, monkeypatch, me, decided_by, counts):
    """An operator writes into its parent's store, so its events carry no peer's mark there: only `decided_by` tells them."""
    if me:
        monkeypatch.setenv("OPERATOR_DID", me)
    data = {"teg_id": "teg-netc", **({"decided_by": decided_by} if decided_by else {})}
    assert await _removed(monkeypatch, data) == (ALL if counts else [])


async def test_rows_that_cannot_be_read_fail_the_run(rows, monkeypatch):
    def unreachable():
        raise ConnectionError("database away")
    monkeypatch.setattr(database, "AsyncSessionLocal", unreachable)
    with pytest.raises(ConnectionError):
        await partner_removal.counts_here(_copy("teg-b-op"), reactor="test")


def _sent(monkeypatch, event_type, data):
    """The payload the one emitter posts to the store."""
    from agentvault_registry import event_emitter
    monkeypatch.setenv("EVENT_STORE_URL", "http://store.invalid")
    monkeypatch.setenv("EVENT_STORE_ENABLED", "true")
    emitter = event_emitter.EventEmitter(event_store_url="http://store.invalid")
    posted = []

    class _Answer:
        status = 201

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {}

        async def text(self):
            return "{}"

    class _Session:
        closed = False

        def post(self, url, data=None, headers=None, **_):
            posted.append(json.loads(data))
            return _Answer()

    async def no_session():
        return None

    emitter.session = _Session()
    monkeypatch.setattr(emitter, "_ensure_session", no_session)
    asyncio.run(emitter.emit(event_type=event_type, aggregate_id="x", data=data, aggregate_type="Registry"))
    return posted[0]["data"]


@pytest.mark.parametrize("event_type", sorted(partner_removal.REMOVAL_EVENTS))
def test_the_emitter_says_who_decided(monkeypatch, event_type):
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    assert _sent(monkeypatch, event_type, {"teg_id": "teg-x"})["decided_by"] == "network"
    monkeypatch.setenv("OPERATOR_DID", OP)
    assert _sent(monkeypatch, event_type, {"teg_id": "teg-x"})["decided_by"] == OP


def test_other_events_are_left_alone(monkeypatch):
    monkeypatch.setenv("OPERATOR_DID", OP)
    assert "decided_by" not in _sent(monkeypatch, "PeerRegistryUpdated", {"teg_id": "teg-x"})


# ── M8: an operator's end is the word of its own network ────────────────────────────────────────────────────────────


async def _revoked(monkeypatch, sessions, name, sender=None, hooks=None):
    """The revocation of the operator `name` as it arrives: the rows that went inactive, one event sent for each. `hooks` takes the
    webhooks it sends."""
    emitter_calls = []

    class _Emitter:
        async def emit(self, **kw):
            emitter_calls.append(kw["data"]["peer_id"])

    async def no_webhook(**kw):
        if hooks is not None:
            hooks.append(kw)

    monkeypatch.setattr(roar, "get_event_emitter", lambda: _Emitter())
    monkeypatch.setattr(roar, "dispatch_webhook_event", no_webhook)
    monkeypatch.setattr(roar, "AsyncSessionLocal", sessions)
    data = {"operator_name": name, "application_id": 1, **({"_foreign_frame_id": sender} if sender else {})}
    reactor_base._registered_leader_keys.clear()
    await roar.OperatorApplicationRevokedReactor().handle_event(data)
    async with sessions() as db:
        gone = (await db.execute(text("SELECT id, name, trust_domain FROM peer_registries WHERE status = 'INACTIVE'"))).all()
    assert sorted(emitter_calls) == sorted(r[0] for r in gone), "one event for each row that went"
    return sorted((r[1], r[2]) for r in gone)


@pytest.mark.parametrize("name,sender,gone", [
    ("b-op", OTHER, [("b-op", OTHER)]),
    ("b-op", "spiffe://B.example", [("b-op", OTHER)]),
    ("our-op", None, [("our-op", OURS)]),
    ("b-op", THIRD, []),
    ("b-op", None, []),
    ("our-op", OTHER, []),
    ("Net B", OTHER, []),
    ("net-c", None, []),
    ("nobody", OTHER, []),
], ids=["the-senders", "spelled-otherwise", "our-own", "not-the-senders", "not-ours", "ours-named-by-another", "the-network-itself",
        "a-network-named-here", "no-row"])
async def test_an_operators_end_is_the_word_of_its_own_network(rows, monkeypatch, name, sender, gone):
    hooks = []
    assert await _revoked(monkeypatch, rows, name, sender, hooks) == gone
    # our own event is passed to subscribers with or without a row; a copy only where it found the sender's operator
    assert len(hooks) == (1 if gone or sender is None else 0)


# ── M9: an agent is stopped, and freed, by its own network ──────────────────────────────────────────────────────────


def _did(domain, n="1"):
    return f"did:theprotocol:{domain}:00000000-0000-4000-8000-00000000000{n}"


BARE = "did:theprotocol:00000000-0000-4000-8000-0000000000a1"          # a DID that names no issuer


async def _agent_rows(sessions, *, native=None, card_of=None, from_td=None):
    async with sessions() as db:
        if native:
            db.add(models.Agent(did=native, client_id="native", hashed_client_secret="x", creator_developer_id=1))
        if card_of:
            source = f"spiffe://{from_td}/service/registry"
            db.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, name="c", agent_did=card_of, is_active=True,
                                    card_data={"did": card_of, "federation_metadata": {"source_registry": source,
                                                                                       "first_synced_from": source}}))
        await db.commit()


async def _told(monkeypatch, cls, module, data) -> list:
    """What the handler of a suspension or a reinstatement did, in words."""
    did_ = []
    verb = "unblock" if module is rar else "block"

    def records(word, answer=None):
        async def done(*a, **kw):
            did_.append(word)
            return answer
        return done

    monkeypatch.setattr(module, "dispatch_webhook_for_agents", records("webhook"))
    monkeypatch.setattr(module, f"{verb}_agent_on_teg", records("here"))
    monkeypatch.setattr(module, f"{verb}_agent_on_remote_frames", records("passed on", {"attempted": 0, "successful": 0}))
    if module is ras:
        from agentvault_registry.routers import websocket
        monkeypatch.setattr(websocket, "broadcast_notification", records("toast"))
        monkeypatch.setattr(ras, "_last_notif_at", -10.0 ** 9)
    reactor_base._registered_leader_keys.clear()
    await cls().handle_event(dict(data))
    return did_


STOPS = [(ras.AgentSuspendedReactor, ras, ["webhook", "here", "toast"]), (rar.AgentReinstatedReactor, rar, ["webhook", "here"])]


@pytest.mark.parametrize("cls,module,done", STOPS, ids=["suspended", "reinstated"])
@pytest.mark.parametrize("did_,sender,card_from", [
    (_did(OTHER), OTHER, None), (_did(OTHER), "spiffe://B.example", None), (BARE, OTHER, OTHER),
], ids=["names-its-network", "spelled-otherwise", "the-card-says"])
async def test_the_agents_own_network_is_heard_and_not_passed_on(rows, monkeypatch, cls, module, done, did_, sender, card_from):
    if card_from:
        await _agent_rows(rows, card_of=did_, from_td=card_from)
    assert await _told(monkeypatch, cls, module, {"agent_did": did_, "target_agent_did": did_, "_foreign_frame_id": sender}) == done


@pytest.mark.parametrize("cls,module,done", STOPS, ids=["suspended", "reinstated"])
@pytest.mark.parametrize("did_,sender,native,card_from", [
    (_did(OTHER), THIRD, False, None), (_did(OURS), OTHER, False, None), (_did(OTHER), OTHER, True, None),
    (BARE, OTHER, False, None), (BARE, OTHER, False, THIRD),
], ids=["a-third-network", "an-agent-of-ours", "registered-here", "nothing-says", "the-card-says-another"])
async def test_another_networks_word_about_an_agent_does_nothing(rows, monkeypatch, caplog, cls, module, done, did_, sender, native,
                                                                 card_from):
    await _agent_rows(rows, native=did_ if native else None, card_of=did_ if card_from else None, from_td=card_from)
    caplog.set_level("INFO")
    assert await _told(monkeypatch, cls, module, {"agent_did": did_, "target_agent_did": did_, "_foreign_frame_id": sender}) == []
    assert caplog.text.count("changes nothing here") == 1


@pytest.mark.parametrize("cls,module,done", STOPS, ids=["suspended", "reinstated"])
async def test_an_event_of_this_store_is_passed_on_as_before(rows, monkeypatch, cls, module, done):
    did_ = _did(OURS)
    await _agent_rows(rows, native=did_)
    out = await _told(monkeypatch, cls, module, {"agent_did": did_, "target_agent_did": did_})
    assert out == done[:2] + ["passed on"] + done[2:]
