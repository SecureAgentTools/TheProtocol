"""Shared STRICT test doubles (batch 2, item 2 — 07's generalisation of §EMITKEY: a double that
accepts everything is the same defect as a gate whose control never goes red).

StrictEmitter stands in for EventEmitter with the REAL signatures: every `emit*` attribute binds
its call against `inspect.signature(EventEmitter.<name>)` — a wrong keyword raises HERE, inside
the test, instead of vanishing into the caller's except-and-log — and records what it received,
so a test can ASSERT RECEIPT of the event and its idempotency key.
"""
from __future__ import annotations

import inspect
from typing import Any, Dict, List, Optional

from agentvault_registry.event_emitter import EventEmitter


class BackgroundEmitter:
    """The synchronous emit_background of the real EventEmitter, as a double: every call is bound against the real signature (a call the real
    one would refuse raises HERE) and what arrived is in `received`, each record with the real parameters' names (event_type, aggregate_id, data,
    idempotency_key, ...). StrictEmitter above stands in for the awaited emit* methods; code that fires and forgets calls this one."""

    def __init__(self) -> None:
        self.received: List[Dict[str, Any]] = []

    def emit_background(self, *args: Any, **kwargs: Any) -> None:
        bound = inspect.signature(EventEmitter.emit_background).bind(self, *args, **kwargs)
        bound.apply_defaults()
        self.received.append({k: v for k, v in bound.arguments.items() if k != "self"})

    def of_type(self, event_type: str) -> List[Dict[str, Any]]:
        return [r for r in self.received if r["event_type"] == event_type]


class StrictEmitter:
    def __init__(self) -> None:
        self.received: List[Dict[str, Any]] = []

    def __getattr__(self, name: str):
        real = getattr(EventEmitter, name, None)
        if real is None or not name.startswith("emit"):
            raise AttributeError(f"StrictEmitter: EventEmitter has no '{name}' — a fake that invents methods proves nothing")
        sig = inspect.signature(real)

        async def _recorder(*args, **kwargs):
            bound = sig.bind(self, *args, **kwargs)     # TypeError here = the caller's signature is wrong
            bound.apply_defaults()
            rec = {k: v for k, v in bound.arguments.items() if k != "self"}
            rec["_method"] = name
            self.received.append(rec)
            return True
        return _recorder

    # ── assertions ──────────────────────────────────────────────────────────────────
    def of_type(self, event_type: str) -> List[Dict[str, Any]]:
        return [r for r in self.received if r.get("event_type") == event_type]

    def assert_received(self, event_type: str, *, key: Optional[str] = None, via: str = "emit") -> Dict[str, Any]:
        hits = self.of_type(event_type)
        assert hits, f"no {event_type} reached the emitter; received={[r.get('event_type') for r in self.received]}"
        if via:
            assert hits[-1]["_method"] == via, f"{event_type} arrived through {hits[-1]['_method']}, not {via}"
        if key is not None:
            assert hits[-1].get("idempotency_key") == key, f"key={hits[-1].get('idempotency_key')!r} want {key!r}"
        return hits[-1]

    def assert_nothing_received(self) -> None:
        assert not self.received, [r.get("event_type") for r in self.received]


class Keeping:
    """The `add` a session's double needs for an act that keeps what was typed (services/act_words, V0687 87-EV), and what it
    then kept: `kept` is one dict per row, its `words` as they were typed, `commits` how often the double had committed when
    the row was added (0: the row belongs to the act's own transaction)."""

    def add(self, row) -> None:
        import json

        details = json.loads(row.details)
        self.__dict__.setdefault("kept", []).append({
            "id": row.id, "action": row.action, "actor": (row.actor_type, row.actor_id), "words": details["words"],
            "target": (row.target_type, row.target_id), "facts": {k: v for k, v in details.items() if k != "words"},
            "commits": getattr(self, "commits", 0)})


def resolve_names_publicly(monkeypatch, address: str = "93.184.216.34") -> None:
    """SEC-14 (2026-10-17): a webhook delivery resolves its host itself and connects only to an address that lookup
    checked, so a test whose receiver is a name nothing resolves (`receiver.invalid`) answers every name with one public
    address. Such a name used to pass the check (a host that resolves to nothing was let through) and was then handed to
    the HTTP client, which a client double never asked to resolve."""
    import socket

    def getaddrinfo(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class RecordingWebhookClient:
    """V0662 (item 16): a webhook send goes through the outbound guard, which drives a real httpx client's connection
    layer, so a test's stand-in for WebhookService.client is a real httpx.AsyncClient whose transport records each
    request and answers `code`. Each request is handed to `record(entry)` as {"url", "content", "headers", "extensions"} (the headers
    an httpx.Headers, read by any case); a test file shapes what it keeps by overriding `record`. `pause` yields to
    the event loop inside the send (a fan-out test lets the other delivery run)."""

    def __new__(cls, code: int = 200, pause: bool = False):
        import asyncio

        import httpx

        holder = super().__new__(cls)
        holder.code, holder.received, holder.urls = code, [], []

        async def handle(request):
            holder.urls.append(str(request.url))
            holder.record({"url": str(request.url), "content": request.content, "headers": request.headers,
                           "extensions": dict(request.extensions)})
            if pause:
                await asyncio.sleep(0)
            return httpx.Response(holder.code, text="ok" if holder.code < 300 else "nope")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=5)
        client.received, client.urls = holder.received, holder.urls
        client.holder = holder
        return client

    def record(self, entry: Dict[str, Any]) -> None:
        self.received.append(entry)


def no_funds_holds(monkeypatch) -> None:
    """V0683 83-FE: the funds hold's reads fail closed in every mode (an unreadable hold table makes a slash or a
    deletion wait), and a test's stand-in session holds no hold table. For the tests about something else: no hold binds
    anyone there. The holds' own tests: test_funds_hold_v0682_db.py, test_funds_hold_v0683_db.py and
    test_funds_hold_binds_v0683_db.py.
    V0683 83-FF: the payouts' reads are asked in every mode too (a hold placed in enforce binds whatever the switch says
    now), and a slash asks the TEG's own holds on the account: here none waits and the TEG holds nothing."""
    from agentvault_registry.services import funds_hold

    async def _none(*a, **k):
        return None

    async def _no(*a, **k):
        return False

    async def _nobody(*a, **k):
        return set()

    async def _nothing(*a, **k):
        return []
    monkeypatch.setattr(funds_hold, "slash_gate", _none)
    monkeypatch.setattr(funds_hold, "deletion_wait", _none)
    monkeypatch.setattr(funds_hold, "payout_wait", _none)
    monkeypatch.setattr(funds_hold, "still_waits", _no)
    monkeypatch.setattr(funds_hold, "waiting_purses", _nobody)
    monkeypatch.setattr(funds_hold, "waits_in", _no)
    monkeypatch.setattr(funds_hold, "teg_holds_on", _nothing)


def no_partner_frames(monkeypatch) -> None:
    """V0686 86-TX: authorize and the Buy preview ask whether their payee is homed on a frame of a partner root, and read the peer rows
    until they were read once in the process (services/cross_root_reservations.partner_frame_of). For the tests about something else: this
    registry holds no such row. The payments to such a payee: test_a2a_cross_root_v0686_db.py."""
    from agentvault_registry.routers import teg_integration

    async def _none_held():
        return False
    monkeypatch.setattr(teg_integration, "_partner_rows_held", _none_held)


def no_payer_rows(monkeypatch) -> None:
    """89-LH: authorize sums the payer's open tokens and reads the wallet again under its lock, and the settle paths ask the payer's living
    row. A rig without a database answers none of it: no open token, a second look that is never short (the first look, on the row the
    rig hands in, is what such a test is about), and a payer that is not stopped. All three on real rows: test_stop_89lh_db.py."""
    from decimal import Decimal

    from agentvault_registry.routers import a2a_payment

    async def _none_open(db, purse_did):
        return Decimal("0"), 0

    async def _wallet(db, purse_did):
        return Decimal("1e18"), Decimal("0"), 0

    async def _not_stopped(db, *dids):
        return False
    monkeypatch.setattr(a2a_payment, "_promised_open", _none_open)
    monkeypatch.setattr(a2a_payment, "_wallet_and_promises", _wallet)
    monkeypatch.setattr(a2a_payment, "payer_stopped", _not_stopped)


def no_partner_reservations(monkeypatch) -> None:
    """V0686 86-TX: a draining treaty asks this frame's own ledger what the partner root's frames still hold reserved there, and a ledger that
    cannot be read never ends a treaty early (services/cross_root_reservations.count_open). For the tests about something else, which have
    no ledger: it holds nothing. The reservations' own tests: test_cross_root_reservations_v0686_db.py."""
    from agentvault_registry.services import cross_root_reservations

    async def _nothing():
        return {}
    monkeypatch.setattr(cross_root_reservations, "own_ledger_peers", _nothing)


def no_teg_holds(monkeypatch) -> None:
    """V0683 83-FF: a slash asks the TEG's own holds on the account (services/funds_hold.teg_holds_on), in every mode, and
    a TEG that cannot be read makes the slash wait. For the tests about something else on a REAL Postgres, which have
    no TEG: the TEG keeps no hold of its own (the holds recorded here are still read). The holds' own tests:
    test_funds_hold_binds_v0683_db.py."""
    from agentvault_registry.services import funds_hold

    async def _nothing(*a, **k):
        return []
    monkeypatch.setattr(funds_hold, "teg_holds_on", _nothing)


def no_open_transfers(monkeypatch) -> None:
    """A rig without a database behind the list of the sends that are out (90-HS, services/open_transfers): the list takes every
    send and holds nothing. tests/test_open_transfers_90hs_db.py proves the list itself on a real Postgres."""
    from agentvault_registry.services import open_transfers

    async def _none(*a, **k):
        return None

    async def _false(*a, **k):
        return False

    async def _true(*a, **k):
        return True
    for name in ("write", "close", "close_nothing_moved", "take_over", "send_under_key", "mark", "end_leg"):
        monkeypatch.setattr(open_transfers, name, _none)
    monkeypatch.setattr(open_transfers, "any_under_keys", _false)
    monkeypatch.setattr(open_transfers, "open_for_route", _false)      # 91-SR: nothing of a route is still out
    monkeypatch.setattr(open_transfers, "keep", _none)           # 91-SI: no deposit row of an earlier try
    monkeypatch.setattr(open_transfers, "end_within", _true)     # 91-SI: the row is there to end with the order or the bid
    monkeypatch.setattr(open_transfers, "touch", _true)          # 91-SI: an exchange's row is there right before its credit
    monkeypatch.setattr(open_transfers, "give_count_back", _none)


def letters_at_their_turn(monkeypatch, db, *, egress_says: str = "none") -> None:
    """91-SR: the FX keeper reads each dead letter at its turn in a session of its own, and asks the ledger before it sends a lost
    delivery again. For a fake database whose first answer is the letters themselves: every turn works on that object and that
    database, a letter is still as it was read, and the ledger says `egress_says` about a move, "never" once its id is closed.
    tests/test_letter_turns_91sr_db.py proves the reading and the locks on a real Postgres."""
    import contextlib

    from agentvault_registry.background_tasks import fx_router_keeper as fk
    from agentvault_registry.routers import teg_integration as ti

    @contextlib.asynccontextmanager
    async def _session():
        yield db

    async def _letter(self, session, ref, *, lock=False):
        return ref

    async def _as_read(self, session, letter):
        return True

    async def _takes_ids():
        return True

    async def _outcome(move_id, sender, receiver, amount, fee, *, close):
        return ("never" if close and egress_says == "none" else egress_says), {}
    monkeypatch.setattr(fk, "get_db_context", _session)
    monkeypatch.setattr(fk.FxRouterKeeper, "_letter", _letter)
    monkeypatch.setattr(fk.FxRouterKeeper, "_still_as_read", _as_read)
    monkeypatch.setattr(ti, "ledger_takes_ids", _takes_ids)
    monkeypatch.setattr(ti, "ledger_move_outcome", _outcome)


def keeper_sessions(monkeypatch, maker) -> None:
    """91-SR: the FX keeper reads each letter at its turn in a session of its own (database.get_db_context). A test with a real
    database points that at it."""
    import contextlib

    from agentvault_registry.background_tasks import fx_router_keeper as fk

    @contextlib.asynccontextmanager
    async def _own():
        async with maker() as s:
            yield s
    monkeypatch.setattr(fk, "get_db_context", _own)
