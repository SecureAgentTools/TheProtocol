"""90-NF: the registry tells its ledger its partners again, on a REAL PostgreSQL.

The ledger keeps them in its cache, which has no disk. Who may be told is read from the registry's own rows; the ledger is a
stand-in that keeps what add-partner and remove-partner are sent.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.background_tasks import reactor_base, reactor_helpers, teg_partner_keeper as keeper  # noqa: E402
from agentvault_registry.background_tasks.reactor_peer_deactivated import PeerRegistryDeactivatedReactor  # noqa: E402
from agentvault_registry.background_tasks.reactor_registry_quarantined import RegistryQuarantinedReactor  # noqa: E402
from agentvault_registry.crud.crud_peer_registry import _partner_key  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OWN = "teg-this-registry"


def ledger_key(teg_id):
    """As the ledger names a peer: one prefix off, letters and digits."""
    value = teg_id.lower()
    for prefix in ("teg-layer-", "teg-", "registry-"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return re.sub(r"[^a-z0-9]", "", value)


class Ledger:
    """The partner list of the ledger, as far as the registry speaks to it."""

    def __init__(self):
        self.held, self.calls, self.away, self.deaf = {}, [], False, False

    async def post(self, path, body, *, source_label, op_name):
        if self.deaf:                                            # it is restarting: the call is lost, the list is as it was
            return None
        self.calls.append((path.rsplit("/", 1)[-1], body))
        if path.endswith("add-partner"):                        # an entry is added under its exact id
            self.held[body["teg_id"]] = body
        else:                                                    # a removal drops every entry of that peer
            for held in [t for t in self.held if ledger_key(t) == ledger_key(body["teg_id"])]:
                self.held.pop(held)
        return {"status": "added"}

    async def listed(self):
        return None if self.away else (OWN, set(self.held))

    def restart(self):
        self.held.clear()
        self.calls.clear()


class World:
    def __init__(self, sessions):
        self.sessions = sessions

    async def add(self, row):
        async with self.sessions() as s:
            s.add(row)
            await s.commit()
        return row

    async def peer(self, name, *, peer_type="cloud_operator", **cols):
        return await self.add(models.PeerRegistry(**{
            "name": name, "base_url": f"https://{name}.example", "status": "ACTIVE", "peer_type": peer_type,
            "owner_developer_id": self.owner.id, "admin_contact_email": f"ops@{name}.example", "discovery_auth_info": {}, **cols}))

    async def licence(self, operator, *, status="active", did=None, issued=0):
        key = uuid.uuid4().hex
        return await self.add(models.FederationLicense(
            operator_name=operator, operator_did=did or f"did:theprotocol:cloud:{operator}", status=status,
            license_key_hash=hashlib.sha256(key.encode()).hexdigest(), license_key_prefix=key[:12],
            issued_at=dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc) + dt.timedelta(days=issued)))

    async def held_in_quarantine(self, peer, state="quarantined"):
        await self.add(models.FederatedRegistryCompliance(
            peer_registry_id=peer.id, policy_json={}, policy_hash="1" * 64, policy_version=1, federation_status=state))


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    built = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL": URL}, timeout=300)
    assert built.returncode == 0, built.stderr[-2000:]
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    monkeypatch.delenv("FEDERATION_LICENCE_MODE", raising=False)
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    ledger = Ledger()
    monkeypatch.setattr(reactor_helpers, "_post_teg_admin", ledger.post)
    monkeypatch.setattr(keeper, "ledger_partners", ledger.listed)
    world = World(sessions)
    world.ledger = ledger
    world.owner = await world.add(models.Developer(name="admin", email="admin@example.org", hashed_password="x",
                                                   is_verified=True, is_admin=True))
    yield world
    await engine.dispose()


async def a_federation(w):
    """One of each: who may be on the list and who may not."""
    await w.peer("op-one")
    await w.licence("op-one")
    await w.peer("the-parent", peer_type="frame", licence_state="licensed")
    await w.peer("a-neighbour", peer_type="direct_peer")
    await w.peer("only-discovered", peer_type="discovered")
    await w.peer("switched-off", status="INACTIVE")
    await w.peer("card-suspended", peer_type="frame", licence_state="suspended")
    await w.peer("card-revoked", peer_type="frame", licence_state="revoked")
    await w.peer("op-suspended")
    await w.licence("op-suspended", status="suspended")
    await w.peer("op-revoked")
    await w.licence("op-revoked", status="revoked")
    await w.peer("op-licensed-again")
    await w.licence("op-licensed-again", status="revoked", did="did:theprotocol:cloud:op-licensed-again-old", issued=0)
    await w.licence("op-licensed-again", issued=5)
    await w.held_in_quarantine(await w.peer("held"), "quarantined")
    await w.held_in_quarantine(await w.peer("barred"), "blacklisted")


MAY = {"teg-op-one", "teg-the-parent", "teg-a-neighbour", "teg-op-licensed-again"}


async def test_an_emptied_list_is_told_who_may_move_units_and_nobody_else(w):
    await a_federation(w)
    w.ledger.restart()
    assert await keeper.tell(w.sessions, everyone=False) == len(MAY)
    assert set(w.ledger.held) == MAY
    assert w.ledger.held["teg-op-one"] == {"teg_id": "teg-op-one", "registry_id": "op-one", "url": "https://op-one.example"}
    assert [act for act, _body in w.ledger.calls] == ["add-partner"] * len(MAY)


async def test_where_licences_are_enforced_an_unlicensed_network_is_not_told(w, monkeypatch):
    await w.peer("no-licence", peer_type="frame", licence_state="unlicensed")
    assert await keeper.tell(w.sessions, everyone=True) == 1
    w.ledger.restart()
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    assert await keeper.tell(w.sessions, everyone=True) == 0 and w.ledger.calls == []


async def test_at_the_start_everybody_later_only_who_is_missing(w):
    await a_federation(w)
    assert await keeper.tell(w.sessions, everyone=True) == len(MAY)
    w.ledger.calls.clear()
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.calls == []
    del w.ledger.held["teg-op-one"]                              # one leg has put the others back, this one is still gone
    assert await keeper.tell(w.sessions, everyone=False) == 1
    assert [body["teg_id"] for _act, body in w.ledger.calls] == ["teg-op-one"]
    w.ledger.calls.clear()
    assert await keeper.tell(w.sessions, everyone=True) == len(MAY), "at a start the addresses are renewed"


async def test_the_ledgers_own_name_is_never_a_partner(w):
    await w.peer("this-registry", peer_type="frame")
    assert await keeper.tell(w.sessions, everyone=True) == 0 and w.ledger.calls == []


async def test_who_leaves_while_being_told_is_taken_off_again(w, monkeypatch):
    await w.peer("op-one")
    await w.licence("op-one")
    await w.peer("op-two")
    add = w.ledger.post

    async def suspended_meanwhile(path, body, **kwargs):
        if body["teg_id"] == "teg-op-one" and path.endswith("add-partner"):
            async with w.sessions() as s:            # the suspension commits, and its own removal ran before our add
                row = (await s.execute(select(models.FederationLicense))).scalars().one()
                row.status = "suspended"
                await s.commit()
        return await add(path, body, **kwargs)
    monkeypatch.setattr(reactor_helpers, "_post_teg_admin", suspended_meanwhile)
    assert await keeper.tell(w.sessions, everyone=True) == 2
    assert set(w.ledger.held) == {"teg-op-two"}
    assert [(act, body["teg_id"]) for act, body in w.ledger.calls][-1] == ("remove-partner", "teg-op-one")


async def test_a_ledger_that_cannot_be_asked_is_told_nothing_yet(w):
    await w.peer("op-one")
    w.ledger.away = True
    assert await keeper.tell(w.sessions, everyone=True) is None and w.ledger.calls == []


async def of_the_senders_network(name):
    """`name` is an operator of the sending network's own: only then does its word about it count (90-SM). A network's own row
    another network's word never takes off (test_partner_removal_90sm_db)."""
    async with database.AsyncSessionLocal() as db:
        for row in (await db.execute(select(models.PeerRegistry))).scalars().all():
            if _partner_key(row.name) == _partner_key(name):
                row.peer_type, row.trust_domain = "cloud_operator", "other"
        await db.commit()


async def quarantined_elsewhere(name, *, ready=False):
    """Its own network's quarantine of `name` reaching this registry: the real handler, on a peer's event."""
    if not ready:
        await of_the_senders_network(name)
    reactor_base.EventStoreReactor.reset_registry()
    await RegistryQuarantinedReactor().handle_event({"teg_id": f"teg-{name}", "peer_name": name, "_foreign_frame_id": "other"})


async def test_what_another_registrys_event_took_off_stays_off_until_an_act_here(w):
    await w.peer("asia", peer_type="frame", licence_state="licensed")        # this registry's own row reads fine
    await w.peer("lisbon")
    assert await keeper.tell(w.sessions, everyone=True) == 2
    await quarantined_elsewhere("asia")
    assert set(w.ledger.held) == {"teg-lisbon"}
    for _round in range(3):
        assert await keeper.tell(w.sessions, everyone=False) == 0
    assert await keeper.tell(w.sessions, everyone=True) == 1, "a new start"
    w.ledger.restart()
    assert await keeper.tell(w.sessions, everyone=False) == 1 and set(w.ledger.held) == {"teg-lisbon"}, "an emptied list"
    async with w.sessions() as db:                                            # a lift, a reactivation: an act here
        await reactor_helpers.register_peer_partner_on_teg(db, "asia", source_label="peer-reactivation")
    assert set(w.ledger.held) == {"teg-lisbon", "teg-asia"}
    w.ledger.restart()
    assert await keeper.tell(w.sessions, everyone=False) == 2


async def test_a_removal_the_ledger_did_not_hear_is_made_again(w):
    await w.peer("asia", peer_type="frame")
    assert await keeper.tell(w.sessions, everyone=True) == 1
    w.ledger.deaf = True
    await quarantined_elsewhere("asia")
    assert set(w.ledger.held) == {"teg-asia"}, "the call was lost"
    assert await keeper.tell(w.sessions, everyone=False) == 0 and set(w.ledger.held) == {"teg-asia"}
    w.ledger.deaf = False
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.held == {}
    w.ledger.held["teg-asia"] = {"teg_id": "teg-asia"}          # a payment from here adds it again, as before this order
    assert await keeper.tell(w.sessions, everyone=False) == 0 and set(w.ledger.held) == {"teg-asia"}


async def test_an_operator_tells_its_ledger_its_own_trust_domain_only(w, monkeypatch):
    await w.peer("eu", peer_type="frame", trust_domain="eu.example")                 # the parent
    await w.peer("lisbon", trust_domain="eu.example")                                # a sibling operator
    await w.peer("asia", peer_type="frame", trust_domain="asia.example")             # out of the parent's list
    await w.peer("no-domain", peer_type="frame")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "eu.example")
    assert await keeper.tell(w.sessions, everyone=True) == 4, "a network tells its own federated networks"
    w.ledger.restart()
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:cloud:amsterdam")
    assert await keeper.tell(w.sessions, everyone=True) == 2
    assert set(w.ledger.held) == {"teg-eu", "teg-lisbon"}


async def deactivated(name, *, elsewhere):
    """A deactivation of `name` reaching this registry: the real handler, on its own event or its network's."""
    if elsewhere:
        await of_the_senders_network(name)
    reactor_base.EventStoreReactor.reset_registry()
    data = {"teg_id": f"teg-{name}", "peer_name": name, **({"_foreign_frame_id": "other"} if elsewhere else {})}
    await PeerRegistryDeactivatedReactor().handle_event(data)


async def set_status(w, status):
    async with w.sessions() as s:
        row = (await s.execute(select(models.PeerRegistry))).scalars().one()
        row.status = status
        await s.commit()


async def test_a_lost_removal_is_asked_again_under_whatever_id_the_list_holds(w):
    await w.peer("asia", peer_type="frame")
    w.ledger.held["teg-layer-asia"] = {"teg_id": "teg-layer-asia"}          # as a payment writes it
    w.ledger.deaf = True
    await quarantined_elsewhere("asia")
    w.ledger.deaf = False
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.held == {}


async def test_another_spelling_of_the_name_is_the_same_partner(w):
    await w.peer("sandbox-b", peer_type="frame")
    assert await keeper.tell(w.sessions, everyone=True) == 1
    await quarantined_elsewhere("sandboxb")                                  # "Sandbox B" at the registry that did it
    assert w.ledger.held == {}
    assert await keeper.tell(w.sessions, everyone=True) == 0 and w.ledger.held == {}
    async with w.sessions() as db:
        await reactor_helpers.register_peer_partner_on_teg(db, "sandbox-b", source_label="peer-reactivation")
    w.ledger.restart()
    assert await keeper.tell(w.sessions, everyone=False) == 1


async def test_a_deactivation_is_noted_only_until_the_ledger_answered(w):
    await w.peer("nila-regulator", peer_type="frame")
    assert await keeper.tell(w.sessions, everyone=True) == 1
    await deactivated("nila-regulator", elsewhere=True)                      # a double of that name, somewhere else
    assert w.ledger.held == {}
    assert await keeper.tell(w.sessions, everyone=False) == 1, "our own row is fine: back within one round"
    await set_status(w, "INACTIVE")
    w.ledger.deaf = True
    await deactivated("nila-regulator", elsewhere=False)
    w.ledger.deaf = False
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.held == {}, "a lost call is made again"
    assert await keeper.tell(w.sessions, everyone=True) == 0, "off while the row says INACTIVE"
    await set_status(w, "ACTIVE")
    assert await keeper.tell(w.sessions, everyone=False) == 1


async def test_a_deactivation_does_not_end_the_note_of_a_quarantine(w):
    await w.peer("asia", peer_type="frame")
    await quarantined_elsewhere("asia")
    await deactivated("asia", elsewhere=True)
    assert await keeper.tell(w.sessions, everyone=True) == 0 and w.ledger.held == {}


async def test_who_is_taken_off_while_being_told_is_asked_again_if_that_call_is_lost(w, monkeypatch):
    await w.peer("asia", peer_type="frame")
    add, seen = w.ledger.post, []

    async def quarantined_meanwhile(path, body, **kwargs):
        if path.endswith("add-partner") and not seen:
            seen.append(1)
            await quarantined_elsewhere("asia")          # noted and answered before our add lands
            answer = await add(path, body, **kwargs)
            w.ledger.deaf = True                         # and the keeper's own second removal is lost
            return answer
        return await add(path, body, **kwargs)
    monkeypatch.setattr(reactor_helpers, "_post_teg_admin", quarantined_meanwhile)
    assert await keeper.tell(w.sessions, everyone=True) == 1
    assert set(w.ledger.held) == {"teg-asia"}
    w.ledger.deaf = False
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.held == {}


async def test_a_note_that_cannot_be_written_raises_and_is_written_later(w, monkeypatch):
    await w.peer("asia", peer_type="frame")
    assert await keeper.tell(w.sessions, everyone=True) == 1
    await of_the_senders_network("asia")
    real, opened = database.AsyncSessionLocal, []

    def unreachable_for_the_note():
        opened.append(1)
        if len(opened) == 2:                        # the first reads whose row it is (90-SM), the second writes the note
            raise OSError("the database is away")
        return real()
    monkeypatch.setattr(database, "AsyncSessionLocal", unreachable_for_the_note)
    with pytest.raises(RuntimeError):
        await quarantined_elsewhere("asia", ready=True)
    assert w.ledger.held == {}, "the ledger was asked all the same"
    await asyncio.gather(*reactor_helpers._late_notes)
    assert await keeper.tell(w.sessions, everyone=False) == 0 and w.ledger.held == {}


async def test_at_its_start_it_names_whom_it_passes_over_and_since_when(w, caplog):
    await w.peer("asia", peer_type="frame")
    await quarantined_elsewhere("asia")
    with caplog.at_level("INFO", logger=keeper.__name__):
        await keeper.tell(w.sessions, everyone=True)
    assert re.search(r"passed over until an act here adds them: teg-asia \(taken off \d{4}-\d\d-\d\dT\d\d:\d\dZ\)", caplog.text)


# ── V0692 92-CN point 4: the ledger's list of blocked agents ─────────────────
class Blocked:
    """The blocked list of the ledger: what is on it, and the block and unblock calls that reach it."""

    def __init__(self, *held):
        self.held, self.calls, self.away = set(held), [], False

    async def post(self, path, body, *, source_label, op_name):
        did, action = path.rsplit("/", 2)[-2:]
        self.calls.append((action, did))
        (self.held.add if action == "block" else self.held.discard)(did)
        return {"status": action}

    async def listed(self):
        return None if self.away else set(self.held)


def blocked_list(monkeypatch, *held):
    fake = Blocked(*held)
    monkeypatch.setattr(reactor_helpers, "_post_teg_admin", fake.post)
    monkeypatch.setattr(keeper, "ledger_blocked", fake.listed)
    monkeypatch.setattr(keeper, "_listed_while_active", set())
    return fake


async def agent(w, name, *, status="active", enforced="active"):
    did = f"did:theprotocol:home.example:{name}"
    await w.add(models.Agent(did=did, client_id=f"c-{name}", hashed_client_secret="x", creator_developer_id=w.owner.id,
                             status=status, enforcement_status=enforced))
    return did


ABROAD = "did:theprotocol:abroad.example:someone"


async def test_an_emptied_blocked_list_gets_this_registrys_suspended_agents_back(w, monkeypatch):
    out = await agent(w, "suspended", status="suspended", enforced="suspended")
    enforced = await agent(w, "enforced", enforced="suspended")
    await agent(w, "fine")
    await agent(w, "revoked", status="revoked")
    fake = blocked_list(monkeypatch, ABROAD)
    assert await keeper.keep_blocked(w.sessions) == (2, 0)
    assert fake.held == {out, enforced, ABROAD}
    assert await keeper.keep_blocked(w.sessions) == (0, 0)


async def test_one_of_its_own_that_is_active_on_two_looks_is_taken_off(w, monkeypatch):
    back = await agent(w, "back")
    gone = await agent(w, "gone", status="revoked")
    fake = blocked_list(monkeypatch, back, gone, ABROAD)
    assert await keeper.keep_blocked(w.sessions) == (0, 0)           # the first look only notes it
    assert fake.held == {back, gone, ABROAD}
    assert await keeper.keep_blocked(w.sessions) == (0, 1)
    assert fake.held == {gone, ABROAD}                                # a revoked one stays, and nobody else's


async def test_a_block_that_stood_for_one_look_only_is_left_alone(w, monkeypatch):
    one = await agent(w, "tried")
    fake = blocked_list(monkeypatch)
    fake.held.add(one)
    await keeper.keep_blocked(w.sessions)
    fake.held.discard(one)
    await keeper.keep_blocked(w.sessions)
    fake.held.add(one)
    assert await keeper.keep_blocked(w.sessions) == (0, 0) and one in fake.held


async def test_a_blocked_list_that_cannot_be_read_changes_nothing(w, monkeypatch):
    await agent(w, "suspended", status="suspended")
    fake = blocked_list(monkeypatch)
    fake.away = True
    assert await keeper.keep_blocked(w.sessions) is None and fake.calls == []


# ── V0692 92-CN point 6: the administrators read the ledger's partners ─────────
async def test_the_administrators_read_what_the_ledger_holds_lacks_and_lost(w, monkeypatch):
    from agentvault_registry.routers.admin_federation import ledger_partner_list
    await a_federation(w)
    w.ledger.held.update({"teg-op-one": {}, "teg-the-parent": {}})
    await reactor_helpers.remove_partner_on_teg("teg-a-neighbour", source_label="RegistryQuarantined")
    async with w.sessions() as db:
        out = await ledger_partner_list(db=db, current_admin=w.owner)
    assert out["ledger"] == OWN and out["holds"] == ["teg-op-one", "teg-the-parent"]
    assert [m["name"] for m in out["missing"]] == ["a-neighbour", "op-licensed-again"]
    (gone,) = out["taken_off"]
    assert (gone["teg_id"], gone["name"], gone["by"], gone["put_back"], gone["heard"]) == (
        "teg-a-neighbour", "a-neighbour", "RegistryQuarantined", "lift_quarantine", True)
    async with w.sessions() as db:
        neighbour = (await db.execute(select(models.PeerRegistry.id).where(models.PeerRegistry.name == "a-neighbour"))).scalar_one()
    assert gone["peer_id"] == neighbour                               # what the page's reactivate act needs
    assert dt.datetime.fromisoformat(gone["at"]).tzinfo is not None
    before = list(w.ledger.calls)
    w.ledger.away = True
    async with w.sessions() as db:
        out = await ledger_partner_list(db=db, current_admin=w.owner)
    assert (out["ledger"], out["holds"], out["missing"]) == (None, None, None) and len(out["taken_off"]) == 1
    assert w.ledger.calls == before                                   # read only


async def test_the_first_removal_keeps_its_name_beside_its_time(w):
    await reactor_helpers.remove_partner_on_teg("teg-x", source_label="FederationLicenseSuspended")
    await reactor_helpers.remove_partner_on_teg("teg-x", source_label="RegistryQuarantined")
    assert (await reactor_helpers.removed_partners())["x"].by == "FederationLicenseSuspended"
