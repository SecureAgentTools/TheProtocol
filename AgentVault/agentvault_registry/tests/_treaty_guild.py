"""V0687 87-TG: the world of Guild work for another network, for the tests that need a REAL PostgreSQL.

It is the world of the agent payments (test_a2a_cross_root_v0686_db.world: this registry, its treaty with B, B's frame with its ledger) with the
Guild beside them. Nothing of the registry is stubbed between the edges:

  - a partner's registry comes in through the real federation door (its internal lane, the only one a test can walk), so the trust check, the treaty's
    scope and the identity of the caller are the product's own;
  - this registry's ledger keeps the escrow's rows by their references, as the TEG does, beside the moves of the swaps;
  - what this registry sends to a partner's registry is recorded as it left, with its merged headers, and answered by the test.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest
from fastapi import Request
from sqlalchemy import select, text

from agentvault_registry import models, security, teg_client
from agentvault_registry.background_tasks import guild_order_reaper
from agentvault_registry.config import settings
from agentvault_registry.core import federation_auth, mtls_auth, peer_reader
from agentvault_registry.identity import svid_client
from agentvault_registry.routers import federation_licence as licence_routes, frame_invitations, guild, teg_integration as ti
from agentvault_registry.services import attestation_signer, cross_root_reservations as crr, federation_licence as fl, guild_live_card, partner_treaty
from tests._treaty_ledgers import COLLECTOR, OWN_BASE, RESERVE, OwnLedger
from tests.test_a2a_cross_root_v0686_db import PAYEE, PAYER, R, _idle, _now
from tests.test_cross_root_reservations_v0686_db import _step, _withdraw
from tests.test_federation_partner_roots_v0685_db import BFTD, BTD, FTD, _migration_runner

TREASURY = settings.TEG_SYSTEM_TREASURY_DID
POSTER, WORKER = PAYER, PAYEE
OTHER, FIRM = (f"did:theprotocol:{BFTD}:{name}" for name in ("other", "firm"))          # a second agent there, and the account of its organization
NEIGHBOUR = f"did:theprotocol:{FTD}:neighbour"                                           # an agent of this registry, of another developer than the poster's
SISTER = "sister.example.org"                                                            # another frame of this registry's own network
SECRET = "the-internal-secret-of-this-test"
THEIRS = f"https://{BFTD}:8443"                 # the partner frame's registry, as its peer row names it
ADMIN = 1
PAYOUT = "/api/v1/admin/reward-fund"            # this registry's ledger: a leg out of the escrow
D = Decimal


# what the Guild's routes read and the models do not declare: these migrations make it
BY_MIGRATION = ("0118_guild_travel_credentials", "0119_guild_v2_remote_money", "0130_guild_contract_link", "0287_trust_fold_marks", "0332_guild_remote_work", "0345_step_notices")
STEPS = "CREATE TABLE IF NOT EXISTS agent_workflow_steps (id BIGSERIAL PRIMARY KEY, workflow_id VARCHAR(40), step_key VARCHAR(64), order_id VARCHAR(40))"   # 0220
GATEWAY = "ALTER TABLE exchange_gateway_credits ALTER COLUMN status SET DEFAULT 'pending', ALTER COLUMN attempts SET DEFAULT 0"   # 0091


class EscrowLedger(OwnLedger):
    """This registry's ledger with the escrow's own rows. `readable`: whether it answers about them. `forgets`: the day is over for which it
    remembers a leg's key, so the same leg asked for again is a new one, and only the rows still show the first."""

    booked: List[Dict[str, Any]]
    readable: bool
    forgets = False

    def out_of(self, oid: str) -> Dict[str, Decimal]:
        """Who got what out of the escrow under this order's references (a payment to another network is a swap, not one of these)."""
        got: Dict[str, Decimal] = {}
        for r in self.booked:
            if r["sender"] == TREASURY and f"guildref:{oid}:" in r["attached_message"]:
                got[r["receiver"]] = got.get(r["receiver"], D(0)) + D(r["amount"])
        return got

    def other(self, method, path, body):
        if path.endswith("/admin/forensics/rows"):
            if not self.readable:
                return self.say(503, {"detail": "busy"})
            rows = [r for r in self.booked if r["attached_message"] in body["attached_messages"]]
            return self.say(200, {"rows": rows, "missing_ids": [], "fee_collector": COLLECTOR, "messages_truncated": False})
        if path.endswith("/admin/treasury/receive"):
            return self._leg(f"ref:{body['reference_id']}", f"treasury_{body['reason']}", body["source_agent_id"], TREASURY, body)
        if path.endswith("/admin/reward-fund"):
            return self._leg(f"ref:{body['reference_id']}|via:treasury", f"reward_fund_{body['reason']}", TREASURY, body["target_agent_id"], body)
        return super().other(method, path, body)

    def _leg(self, message, kind, sender, receiver, body):
        before = None if self.forgets else next((r for r in self.booked if r["attached_message"] == message), None)
        if before is None:
            amount = D(body["amount"])
            if self.accounts.get(sender, D(0)) < amount:
                return self.say(400, {"detail": "Insufficient balance"})
            self.accounts[sender] -= amount
            self.accounts[receiver] = self.accounts.get(receiver, D(0)) + amount
            before = {"transaction_id": f"e-{len(self.booked)}", "sender": sender, "receiver": receiver, "amount": str(amount), "fee": "0",
                      "status": "completed", "type": kind, "attached_message": message, "at": _now().isoformat()}
            self.booked.append(before)
        elif D(before["amount"]) != D(body["amount"]):
            return self.say(409, {"detail": "the key was used for another request"})
        return self.say(200, {"status": "completed", "legs": [{"transaction_id": before["transaction_id"]}], "new_target_balance": "0"})


def leg_lost_after(ledger: EscrowLedger) -> Callable[[Any], None]:
    """A leg out of the escrow (PAYOUT) that the ledger carried out and whose answer never arrived."""
    def _run(body):
        ledger.other("POST", PAYOUT, body)
        raise httpx.ReadTimeout("the answer was lost")
    return _run


class TheirRegistry:
    """The partner frame's registry as this one calls it. `says`: what it answers on a path, as a response's JSON, a (status, JSON) pair or a function
    of the request; a path that nobody told it about answers 404."""

    def __init__(self):
        self.asked: List[Dict[str, Any]] = []
        self.says: Dict[str, Any] = {}

    def answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.asked.append({"method": request.method, "path": request.url.path, "headers": dict(request.headers), "body": body})
        said = self.says.get(request.url.path)
        if callable(said):
            said = said(request)
        if isinstance(said, httpx.Response):
            return said
        status, body = said if isinstance(said, tuple) else (404, {"detail": "Not Found"}) if said is None else (200, said)
        return httpx.Response(status, json=body)

    def asked_for(self, path: str) -> List[Dict[str, Any]]:
        return [a for a in self.asked if a["path"] == path]


def _clients(w) -> Callable[..., httpx.AsyncClient]:
    """httpx's client, as every module of the registry makes one: each address is its double, and any other is not there."""
    def route(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(OWN_BASE):
            return w.own.answer(request.method, request.url.path, json.loads(request.content) if request.content else None)
        w.dialled.append(f"{request.method} {url}")
        if url.startswith(f"{THEIRS}/"):
            return w.there.answer(request)
        raise httpx.ConnectError(f"nobody answers at {url} in this test", request=request)

    class Client(httpx.AsyncClient):
        def __init__(self, *args, cert=None, verify=True, transport=None, **kw):
            super().__init__(*args, transport=httpx.MockTransport(route), **kw)
    return Client


@pytest.fixture
async def guild_world(world, monkeypatch, tmp_path):
    """Guild work between the two networks is switched on on both sides. The poster holds 1000 ECU here, and the worker an empty account there."""
    w = world
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "signing.key"))
    attestation_signer._KEY_CACHE.clear()
    for name, value in {"TREATY_GUILD_MODE": "on", "GUILD_ENABLED": "true", "FEDERATION_INTERNAL_SECRET": SECRET, "GUILD_ZK_CREDENTIAL_ENABLED": "true"}.items():
        monkeypatch.setenv(name, value)
    for name in ("GUILD_FEE_BPS", "GUILD_ACCEPTANCE_MODE", "TRUST_FOLD_MODE", "GUILD_MINTS_CONTRACTS", "GUILD_RECEIPT_V2_MODE"):
        monkeypatch.delenv(name, raising=False)
    async with w.mk() as db:
        db_conn = await db.connection()
        for name in BY_MIGRATION:
            await db_conn.run_sync(_migration_runner(name, "upgrade"))
        await db.execute(text("ALTER TABLE guild_remote_work ADD COLUMN IF NOT EXISTS bid_version INTEGER"))   # 0352
        await db.execute(text("ALTER TABLE guild_remote_work ADD COLUMN IF NOT EXISTS for_org BOOLEAN"))   # 0352
        await db.execute(text(STEPS))
        await db.execute(text(GATEWAY))
        db.add(models.Developer(id=2, name="neighbour", email="neighbour@example.org", hashed_password="x", handle="neighbour"))
        await db.flush()
        db.add(models.Agent(did=NEIGHBOUR, client_id="c-neighbour", hashed_client_secret="x", creator_developer_id=2, status="active", liquid_balance=D(0)))
        await db.commit()
    w.own.accounts[NEIGHBOUR] = D("0")
    w.own.__class__, w.own.booked, w.own.readable = EscrowLedger, [], True
    w.own.accounts[TREASURY] = D("1000")
    w.theirs.accounts.update({OTHER: D("0"), FIRM: D("0")})
    w.theirs.acts_on = {"a2a", "guild"}
    w.there, w.hooks, w.dialled = TheirRegistry(), [], []           # w.dialled: every address called, but this registry's own ledger
    monkeypatch.setattr(httpx, "AsyncClient", _clients(w))
    monkeypatch.setattr(peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, total_seconds=None, **kw: httpx.AsyncClient(**kw))
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", OWN_BASE)
    monkeypatch.setattr(teg_client, "get_teg_client", lambda: SimpleNamespace(base_url=OWN_BASE, api_prefix="/api/v1", _client=w.wire))
    monkeypatch.setattr(federation_auth, "FEDERATION_INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(svid_client, "get_client_cert_config", lambda *a, **k: {"cert": "svid", "verify": "bundle"})
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: f"spiffe://{FTD}/service/registry")
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(guild_order_reaper, "AsyncSessionLocal", w.mk)
    from agentvault_registry import database                         # 91-BD: a collateral goes back in a session of its own
    monkeypatch.setattr(database, "AsyncSessionLocal", w.mk)
    monkeypatch.setattr(frame_invitations, "revoke_spire_federation", _revoked)
    monkeypatch.setattr(partner_treaty, "_emit_severed", _severed)
    monkeypatch.setattr("agentvault_registry.services.frame_trust_manager.get_frame_trust_manager", lambda: object())
    monkeypatch.setattr(guild, "_net_cache", {"at": None, "data": None})
    monkeypatch.setattr(guild, "_peer_pubkey_cache", {})
    monkeypatch.setattr(guild, "_emit", lambda event_type, agg, data, idempotency_key=None: w.emitter.received.append(
        {"event_type": event_type, "aggregate_id": agg, "data": data, "idempotency_key": idempotency_key}))
    monkeypatch.setattr(guild, "_guild_webhook", lambda event, dids, data: w.hooks.append((event, [d for d in dids or [] if d], data)))
    monkeypatch.setattr(guild, "_notify_poster_agent", lambda *a, **k: None)
    w.app.include_router(guild.router)
    w.app.include_router(licence_routes.router)

    async def _developer(request: Request):
        async with w.mk() as db:
            return await db.get(models.Developer, int(request.headers.get("X-Test-Developer", ADMIN)))
    w.app.dependency_overrides[security.get_current_developer] = _developer
    await mtls_auth.refresh_peer_trust_domains(force=True)
    yield w
    attestation_signer._KEY_CACHE.clear()
    monkeypatch.setattr(mtls_auth, "_PEER_TRUST_READ_AT", 0.0)


async def _revoked(manager, td):
    done = SimpleNamespace(ok=True, message="ok")
    return done, done


async def _severed(*a, **k):
    return None


# -- the two sides act -----------------------------------------------------------------------------------------------------------------------

async def ask(w, method: str, path: str, body: Any = None, agent: str = POSTER) -> httpx.Response:
    """One request and nothing more: what it left running in the background goes on."""
    return await w.client.request(method, path, json=body, headers={"Authorization": f"Bearer agent {agent}"})


async def here(w, method: str, path: str, body: Any = None, *, agent: str = POSTER, status: Optional[int] = 200) -> Any:
    """An agent of this registry, or its administrator (path /api/v1/admin/...)."""
    out = await ask(w, method, path, body, agent)
    await _idle()
    assert status is None or out.status_code == status, f"{out.status_code}: {out.text}"
    return out.json() if status is not None else out


def meet(monkeypatch, where: Any, step: str, n: int = 2) -> None:
    """The first `n` that come to this step wait there for each other, so that all of them go on from the same state. Later ones pass."""
    real, came, all_here = getattr(where, step), [], asyncio.Event()

    async def _step(*args, **kwargs):
        came.append(1)
        if len(came) >= n:
            all_here.set()
        await asyncio.wait_for(all_here.wait(), 30)
        return await real(*args, **kwargs)
    monkeypatch.setattr(where, step, _step)


async def at_once(w, *requests) -> List[httpx.Response]:
    """These requests of the poster in the same moment: (method, path, body) each. `meet` makes sure that they cross."""
    out = await asyncio.gather(*(ask(w, method, path, body) for method, path, body in requests))
    await _idle()
    return list(out)


async def there(w, method: str, path: str, body: Any = None, *, frame: str = BFTD, status: Optional[int] = 200, identity: Optional[str] = None) -> Any:
    """The registry of the partner's frame (or of another, or whoever presents `identity`), through the federation door."""
    out = await w.client.request(method, path, json=body, headers={"X-Federation-Secret": SECRET,
                                                                    "X-Federation-SPIFFE-ID": identity or f"spiffe://{frame}/service/registry"})
    await _idle()
    assert status is None or out.status_code == status, f"{out.status_code}: {out.text}"
    return out.json() if status is not None else out


async def post(w, bounty: float = 10, **body) -> str:
    return (await here(w, "POST", "/api/v1/guild/orders", {"title": "Translate a page", "spec": "From English to French.", "bounty": bounty, **body}))["order_id"]


# the default bid asks the whole bounty of 10: since V0690 (90-GP) a lower price is what the order is worth
def bid_body(price: float = 10, **body) -> Dict[str, Any]:
    return {"bidder_did": WORKER, "home_registry_url": "https://anywhere.example", "price": price, "eta_seconds": 3600, "reputation": 71, **body}


async def bid(w, oid: str, *, status: Optional[int] = 200, frame: str = BFTD, **body) -> Any:
    out = await there(w, "POST", f"/api/v1/federation/guild/orders/{oid}/bid", bid_body(**body), status=status, frame=frame)
    return out["bid_id"] if status == 200 else out


async def award(w, oid: str, bid_id: int, *, status: Optional[int] = 200, **body) -> Any:
    return await here(w, "POST", f"/api/v1/guild/orders/{oid}/award", {"bid_id": bid_id, **body}, status=status)


async def submit(w, oid: str, *, status: Optional[int] = 200, worker: str = WORKER, **body) -> Any:
    return await there(w, "POST", f"/api/v1/federation/guild/orders/{oid}/submit", {"worker_did": worker, "deliverable": {"text": "Voilà."}, **body}, status=status)


async def reject(w, oid: str) -> None:
    await verify(w, oid, accept=False, feedback="half of it is missing")


async def resolve(w, oid: str, share: Any, *, status: Optional[int] = 200, note: str = "half was done") -> Any:
    """The administrator's split of a disputed order."""
    return await here(w, "POST", f"/api/v1/admin/guild/orders/{oid}/resolve", {"worker_share": share, "note": note}, status=status)


async def end_held(w, oid: str, ending: str, *, status: Optional[int] = 200, reason: str = "the treaty is over", act: str = "guild") -> Any:
    """The administrator's act on delivered work whose treaty ended."""
    return await here(w, "POST", f"/api/v1/admin/treaty/held/{act}/{oid}", {"ending": ending, "reason": reason}, status=status)


async def verify(w, oid: str, *, status: Optional[int] = 200, accept: bool = True, **body) -> Any:
    return await here(w, "POST", f"/api/v1/guild/orders/{oid}/verify", {"accept": accept, "stars": 4, **body}, status=status)


async def awarded(w, bounty: float = 10, **body) -> str:
    oid = await post(w, bounty, **body)
    await award(w, oid, await bid(w, oid))
    return oid


async def delivered(w, bounty: float = 10, **body) -> str:
    oid = await awarded(w, bounty, **body)
    await submit(w, oid)
    return oid


async def disputed(w, bounty: float = 10, **body) -> str:
    oid = await delivered(w, bounty, **body)
    await reject(w, oid)
    return oid


# -- what is read after them -----------------------------------------------------------------------------------------------------------------

async def row(w, table: str, where: str, value: Any) -> Dict[str, Any]:
    async with w.mk() as db:
        return dict((await db.execute(text(f"SELECT * FROM {table} WHERE {where} = :v"), {"v": value})).mappings().one())


async def order(w, oid: str) -> Dict[str, Any]:
    return await row(w, "guild_work_orders", "id", oid)


async def trail(w, oid: str) -> List[tuple]:
    """The order's events: (what, who, what it says)."""
    async with w.mk() as db:
        rows = (await db.execute(text("SELECT event_type, actor_did, payload FROM guild_order_events WHERE order_id = :o ORDER BY seq, id"), {"o": oid})).all()
    return [tuple(r) for r in rows]


async def kinds(w, oid: str) -> List[str]:
    return [kind for kind, _who, _says in await trail(w, oid)]


async def says(w, oid: str, kind: str) -> Dict[str, Any]:
    """What the newest event of this kind says."""
    return [payload for what, _who, payload in await trail(w, oid) if what == kind][-1]


async def sql(w, statement: str, **values) -> None:
    async with w.mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


async def sweep(w) -> Dict[str, int]:
    """One round of the step that brings these orders to where their payment and their treaty are."""
    from agentvault_registry.services import guild_cross_root
    async with w.mk() as db:
        out = await guild_cross_root.reconcile(db)
    await _idle()
    return {k: v for k, v in out.items() if v}


async def later(w, oid: str, seconds: int) -> None:
    """This much time passes for the order's events, and for the swap of its payment."""
    await sql(w, "UPDATE guild_order_events SET created_at = created_at - make_interval(secs => :s) WHERE order_id = :o", s=seconds, o=oid)
    await sql(w, "UPDATE cross_root_reservations SET swap_at = swap_at - make_interval(secs => :s) WHERE reference = :o", s=seconds, o=oid)


def units(w) -> tuple:
    """(the escrow's, the poster's, our reserve's, the worker's, their reserve's, their fee collector's units)."""
    return tuple(w.own.accounts[a] for a in (TREASURY, POSTER, RESERVE)) + tuple(w.theirs.accounts[a] for a in (WORKER, RESERVE, COLLECTOR))


# units() with one order of 10 ECU: posted; accepted and paid (9.75 ECU at 1:2, 0.5 % of it a fee there, 0.25 ECU the Guild's fee here); given back
POSTED = (D("1010"), D("990"), D("5000"), D("0"), D("5000"), D("0"))
PAID = (D("1000.25"), D("990"), D("5009.75"), D("4.850625"), D("4995.125"), D("0.024375"))
GIVEN_BACK = (D("1000"), D("1000"), D("5000"), D("0"), D("5000"), D("0"))


async def winds_down_here(w) -> None:
    """This network withdraws from the treaty: it winds down."""
    await _withdraw(w, reason="as agreed")
    await _step(w)
    await mtls_auth.refresh_peer_trust_domains(force=True)


async def severed_here(w) -> None:
    """This network ends the treaty at once."""
    await _withdraw(w, reason="at once", emergency=True)
    assert (await _step(w))[BTD]["to"] == fl.TREATY_SEVERED
    await mtls_auth.refresh_peer_trust_domains(force=True)


async def a_new_treaty(w) -> None:
    """Both networks run a treaty again, and this registry holds the partner's frame as before."""
    async with w.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(w.f.broot), by=ADMIN)
        await db.execute(text("UPDATE peer_registries SET status = 'ACTIVE', licence_state = :s, licence_checked_at = now() WHERE trust_domain = :t"),
                         {"s": fl.PARTNER, "t": BFTD})
        await db.commit()
    w.theirs.treaty, w.theirs.until, w.theirs.why = "active", None, None
    await mtls_auth.refresh_peer_trust_domains(force=True)
    await asked_again(w)


async def reaper(w) -> None:
    """One whole round of the registry's Guild reaper."""
    await guild_order_reaper._sweep_once()
    await _idle()


async def asked_again(w) -> None:
    """This registry asks that ledger once more how the treaty stands there."""
    await crr.ledger_pass(whole=True)


async def sister(w) -> None:
    """Another registry of this network is known here."""
    async with w.mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name="Sister Frame", base_url=f"https://{SISTER}:8443", status="ACTIVE", trust_domain=SISTER,
                                   peer_type="frame", admin_contact_email="ops@example.org", discovery_auth_info={}))
        await db.commit()
    await mtls_auth.refresh_peer_trust_domains(force=True)


async def reservations(w, oid: str) -> List[Any]:
    async with w.mk() as db:
        return list((await db.execute(select(R).where(R.reference == oid).order_by(R.created_at))).scalars().all())


async def reservation(w, oid: str) -> Any:
    (one,) = await reservations(w, oid)
    return one
