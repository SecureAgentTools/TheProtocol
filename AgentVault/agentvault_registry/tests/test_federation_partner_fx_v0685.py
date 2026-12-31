"""V0685 85-B2: currency exchange with a frame of a partner root, one hop, from the sender's own frame.

- A receiver whose DID names a frame of a partner root (a frame this registry holds a row of, typed partner or with the
  partner verdict) is paid by the FX swap alone, decided before the receiver's home is resolved: never the 1:1 rail, an
  FX route or a gateway. The swap runs only while that frame is held active (verdict `partner`, checked recently), its
  unit name differs from this frame's, its registry is not quarantined and the treaty can be named; every refusal comes
  before the first leg and says that nothing moved.
- The swap reads and moves the partner frame's reserve over mTLS alone: no shared TEG key is sent there (no
  Authorization header at all). Its TEG is found by the partner's trust domain alone (FX_PARTNER_TEGS), never by a row's
  name, and the server there must present exactly one SPIFFE ID, of that trust domain, before anything is read from it
  or sent to it; a destination without an https address is refused.
- A partner row that shares its name with a frame of this network's own root does not make that frame a partner's: the
  receiver's DID picks the row, and a DID that cannot tell the two apart is refused. The partner frame itself is paid no
  swap under a registry name a row of another trust domain carries, and its quarantine is read by its trust domain too.
- With no partner row held (as the peer rows were last read), the send path and the FX route steps ask no partner
  question and read nothing more than before; never read here, they ask, and an unreadable answer is not let through.
- A held swap into a partner frame carries its stamp on its dead letter, and the close decides by that row alone.
- The swap's ledger event and its receipt carry the cross-root stamp {home_root, host_root, treaty, governing_policy};
  the treaty is named the way the licence verdict names it (the hash of this network's partner certificate).
- A receiver that resolves to a partner frame without naming it, a quote, a pool read, the public rates, the admin pool,
  the reserve keeper, every FX route step (plan, hop, leg, origin, reserve origin) and the held-swap close stay off a
  partner frame.

Doubles only: the database session answers peer rows from a list, the TEG answers are scripted (one test serves a real
TLS handshake on the loopback). RED on 1ab4754e6: the partner branch, the stamp and the refusals do not exist there. RED on
0d919f283: the partner TEG is resolved by name and its identity never read, a partner sharing a frame's name makes that
frame a partner's and is paid under it, the send reads the partner rows with none held, and the close decides by the peer
rows."""
from __future__ import annotations

import asyncio
import datetime as dt
import time
from decimal import Decimal
from types import SimpleNamespace as NS

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import federation_license_gate as flg
from agentvault_registry.services import fx_held_close as fhc
from tests._doubles import no_open_transfers


@pytest.fixture(autouse=True)
def _no_list_of_sends(monkeypatch):
    """91-SI: an exchange writes its row before its first leg. This rig has no database behind that list; the list and what ends a row are
    proven on a real one in tests/test_exchange_row_91si_db.py."""
    no_open_transfers(monkeypatch)


OWN_TD = "eu.example.org"
PARTNER_TD = "pframe.example.net"
PEER_TD = "asia.example.org"
RX = f"did:theprotocol:{PARTNER_TD}:0b8f4a52-7d0c-4bb1-9a43-6f1d2e3c4b5a"   # homed on the partner frame
RX_PEER = f"did:theprotocol:{PEER_TD}:6c1d2e3f-4a5b-4c6d-8e7f-a0b1c2d3e4f5"
RX_LEGACY = "did:theprotocol:legacy-receiver"
SENDER = NS(id=7, did=f"did:theprotocol:{OWN_TD}:sender", status="active", mtls_enabled=False, spiffe_id=None)
STAMP = {"home_root": "genesis.example.org", "host_root": "partner.example.net", "treaty": "ab" * 32,
         "governing_policy": "host_frame"}
ADMIN_KEY = "test-admin-key-not-a-secret"
LOCAL_TEG = "http://local-teg:8080"
PARTNER_TEG = "https://pframe-teg.example.net:8443"
UTC = dt.timezone.utc
REAL_PARTNER_ROWS_HELD = getattr(ti, "_partner_rows_held", None)


@pytest.fixture(autouse=True)
def held(monkeypatch):
    """What the peer rows, as last read, say about partner rows: None (never read here) unless a test sets it; the
    real answer is read by its own test."""
    state = NS(value=None)

    async def _held():
        return state.value
    monkeypatch.setattr(ti, "_partner_rows_held", _held, raising=False)
    return state


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _route(fn):
    return getattr(fn, "__wrapped__", fn)


def _partner(name="pframe", *, status="ACTIVE", peer_type="partner", verdict="partner", checked=None, ccy="BCU"):
    return NS(name=name, peer_type=peer_type, status=status, trust_domain=PARTNER_TD, licence_state=verdict,
              licence_checked_at=(checked if checked is not None else dt.datetime.now(UTC) - dt.timedelta(seconds=30)),
              cached_registry_card={"card": "partner"}, base_url="https://pframe.example.net", ccy=ccy)


def _frame(name="asia", td=PEER_TD, ccy="ACU", status="ACTIVE"):
    return NS(name=name, peer_type="frame", status=status, trust_domain=td, licence_state="licensed",
              licence_checked_at=dt.datetime.now(UTC), cached_registry_card={"card": name}, base_url=f"https://{td}",
              ccy=ccy)


class _Res:
    def __init__(self, items=(), one=None):
        self._items, self._one = list(items), one

    def scalars(self):
        return NS(all=lambda: list(self._items), first=lambda: (self._items[0] if self._items else None))

    def scalar_one_or_none(self):
        return self._one

    def first(self):
        return None

    def all(self):
        return []

    def scalar(self):
        return None


class _Db:
    """Peer rows from a list: the trust-domain read (any status), the ACTIVE read and the read of every row; the agent
    read answers `agent`; anything else answers nothing."""

    def __init__(self, rows=(), *, agent=None, fail=False):
        self.rows, self.agent, self.fail, self.asked = list(rows), agent, fail, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.asked.append(sql)
        if self.fail:
            raise RuntimeError("database unreachable")
        if "peer_registries" in sql:
            values = {str(v).lower() for v in stmt.compile().params.values()} if hasattr(stmt, "compile") else set()
            where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""   # the column list names every column
            rows = self.rows
            if "lower(peer_registries.trust_domain)" in where:
                rows = [r for r in rows if str(r.trust_domain or "").lower() in values]
            if "peer_registries.status" in where:
                rows = [r for r in rows if str(r.status or "").upper() == "ACTIVE"]
            return _Res(rows)
        if "FROM agents" in sql and self.agent is not None:
            return _Res([self.agent], one=self.agent)
        return _Res()

    async def commit(self):
        return None

    async def rollback(self):
        return None


@pytest.fixture
def own(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.delenv("FEDERATION_PARTNER_VERDICT_MAX_AGE_SECONDS", raising=False)
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "600")


# ── which receivers are a partner frame's ─────────────────────────────────────────────────────────────────────────

def test_a_receiver_is_a_partner_frames_when_its_did_names_a_frame_this_registry_holds_as_one(own):
    db = _Db([_partner(status="INACTIVE", peer_type="frame"), _frame()])
    assert _run(ti._partner_target(db, RX)) == PARTNER_TD, "any row of the domain, typed partner or with the verdict"
    assert _run(ti._partner_target(db, RX_PEER)) is None, "a frame of this network's own root"
    assert _run(ti._partner_target(db, RX_LEGACY)) is None, "a DID that names no issuer"
    assert _run(ti._partner_target(db, f"did:theprotocol:{OWN_TD}:x")) is None, "this frame's own"
    own_row = NS(**{**vars(_partner()), "trust_domain": OWN_TD})
    assert _run(ti._partner_target(_Db([own_row]), f"did:theprotocol:{OWN_TD}:x")) is None, \
        "this frame's own trust domain, whatever a row of it says"
    assert _run(ti._partner_target(_Db([_frame(td=PARTNER_TD)]), RX)) is None, "a plain frame row of that domain"


def test_the_registry_check_reads_every_row_of_the_registry():
    db = _Db([_partner(name="Pframe", status="INACTIVE"), _frame()])
    assert _run(ti._registry_is_partner(db, "registry-pframe"))
    assert _run(ti._registry_is_partner(db, "pframe"))
    assert not _run(ti._registry_is_partner(db, "registry-asia"))
    assert not _run(ti._registry_is_partner(db, ""))
    assert ti._is_partner_row(_partner(peer_type="frame")) and ti._is_partner_row(_partner(verdict="licensed"))
    assert not ti._is_partner_row(_frame()) and not ti._is_partner_row(None)


# ── the send path ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def send(monkeypatch, own):
    """The real _cross_registry_transfer_run; the spend gate and the purse pass; what it reached is recorded."""
    from agentvault_registry.services import spawn_anchor
    seen = NS(resolver=[], partner=[], swaps=[])

    async def _none(*_a, **_k):
        return None

    async def _purse(db, agent, request):
        return agent, agent.did

    async def _resolve(db, did):
        seen.resolver.append(did)
        return seen.home

    async def _partner_send(**kw):
        seen.partner.append(kw)
        raise HTTPException(status_code=418, detail="sentinel: the partner swap was reached")

    async def _held():
        return seen.held
    seen.held = None   # the peer rows never read in this worker: the send reads them itself
    monkeypatch.setattr(ti, "_partner_rows_held", _held, raising=False)
    monkeypatch.setattr(ti, "enforce_agent_spend", _none)
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    seen.home = (None, None)
    seen.patch_partner_send = lambda: monkeypatch.setattr(ti, "_partner_fx_send", _partner_send)

    def run(db, receiver=RX):
        attempt = NS(dispatched=False)
        attempt.mark_dispatched = lambda: setattr(attempt, "dispatched", True)
        req = ti.CrossRegistryTransferRequest(receiver_did=receiver, amount="10")
        try:
            return _run(ti._cross_registry_transfer_run(req, None, None, SENDER, db, attempt)), attempt
        except HTTPException as e:
            return e, attempt
    seen.run = run
    return seen


def test_a_partner_receiver_goes_to_the_partner_swap_before_the_resolver(send):
    send.patch_partner_send()
    out, _ = send.run(_Db([_partner()]))
    assert isinstance(out, HTTPException) and out.status_code == 418, out
    assert send.resolver == [], "no other branch saw the receiver"
    (kw,), = [send.partner]
    assert kw["partner_td"] == PARTNER_TD and kw["sender_did"] == SENDER.did and kw["current_agent"] is SENDER


def test_an_unreadable_partner_read_refuses_and_says_nothing_moved(send):
    out, attempt = send.run(_Db(fail=True))
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert "(no funds moved)" in out.detail and send.resolver == [] and not attempt.dispatched


def test_a_receiver_that_resolves_to_a_partner_frame_without_naming_it_is_refused(send, monkeypatch):
    from agentvault_registry.routers import agent_locations

    async def _ok(*_a, **_k):
        return None

    async def _topology(db):     # the multi-hop topology lists the frame, so reachability passes without a peer row
        return [{"name": "pframe"}]
    monkeypatch.setattr(flg, "assert_registry_not_quarantined", _ok)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _topology)
    send.home = ("teg-layer-pframe", "registry-pframe")
    for rows in ([_partner()], [_partner(status="INACTIVE")]):   # the row found as a peer, or only in another status
        out, attempt = send.run(_Db(rows), receiver=RX_LEGACY)
        assert isinstance(out, HTTPException) and out.status_code == 403, (rows, out)
        assert "a frame of a partner root, but its DID does not name that frame" in out.detail
        assert "(no funds moved)" in out.detail and not attempt.dispatched


def test_an_unreadable_partner_check_after_the_resolver_refuses(send, monkeypatch):
    from agentvault_registry.routers import agent_locations

    async def _ok(*_a, **_k):
        return None

    async def _topology(db):
        return [{"name": "pframe"}]

    async def _unreadable(db, registry_id, receiver_did=""):
        raise RuntimeError("database unreachable")
    monkeypatch.setattr(flg, "assert_registry_not_quarantined", _ok)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _topology)
    monkeypatch.setattr(ti, "_registry_is_partner", _unreadable)
    send.home = ("teg-layer-pframe", "registry-pframe")
    out, attempt = send.run(_Db([]), receiver=RX_LEGACY)
    assert isinstance(out, HTTPException) and out.status_code == 503 and "could not be read" in out.detail, out
    assert "(no funds moved)" in out.detail and not attempt.dispatched


def _sender_rows(**kw):
    return [_partner(**kw)]


@pytest.fixture
def partner_send(monkeypatch, own):
    """_partner_fx_send with its checks real and the swap recorded."""
    from agentvault_registry.services import regulated_transfers
    seen = NS(swaps=[], quarantine=[], dispatch=[], stamps=[])

    async def _quarantine(db, registry_id, *, context, actor_agent_did=None):
        seen.quarantine.append(registry_id)
        if getattr(seen, "quarantined", False):
            raise HTTPException(status_code=403, detail=f"{registry_id} is quarantined (no funds moved)")

    async def _dispatch(db, request, *, actor=""):
        seen.dispatch.append(actor)

    async def _ccy(db, target_peer=None, trust_domain=None):
        return getattr(target_peer, "ccy", None)

    async def _stamp(db, peer, partner_td):
        seen.stamps.append((peer.name, partner_td))
        if getattr(seen, "stamp_refused", False):
            raise HTTPException(status_code=403, detail="the treaty cannot be named here (no funds moved)")
        return dict(STAMP)

    async def _swap(**kw):
        seen.swaps.append(kw)
        return "swapped"

    async def _quarantined_td(db, trust_domain):
        seen.quarantine.append(("td", trust_domain))
        if isinstance(getattr(seen, "td_state", None), Exception):
            raise seen.td_state
        return getattr(seen, "td_state", None)
    monkeypatch.setattr(flg, "assert_registry_not_quarantined", _quarantine)
    monkeypatch.setattr(flg, "quarantined_trust_domain", _quarantined_td, raising=False)
    monkeypatch.setattr(regulated_transfers, "check_fx_dispatch", _dispatch)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_local_frame_currency", lambda: "ECU")
    monkeypatch.setattr(ti, "_cross_root_stamp", _stamp, raising=False)
    monkeypatch.setattr(ti, "_fx_cross_currency_swap", _swap)

    def run(rows):
        attempt = NS(dispatched=False)
        attempt.mark_dispatched = lambda: setattr(attempt, "dispatched", True)
        req = ti.CrossRegistryTransferRequest(receiver_did=RX, amount="10")
        try:
            out = _run(ti._partner_fx_send(db=_Db(rows), request=None, attempt=attempt, xfer_req=req,
                                           current_agent=SENDER, sender_did=SENDER.did, partner_td=PARTNER_TD))
        except HTTPException as e:
            out = e
        return out, attempt
    seen.run = run
    return seen


def test_the_partner_swap_runs_on_the_partner_rows_own_registry_with_the_stamp(partner_send):
    rows = [_partner(name="a-pframe", peer_type="frame"), _partner(name="pframe"), _frame()]   # a-pframe sorts first
    out, attempt = partner_send.run(rows)
    assert out == "swapped" and attempt.dispatched
    (kw,), = [partner_send.swaps]
    assert kw["target_registry_id"] == "registry-pframe" and kw["target_teg_id"] == "teg-layer-pframe", kw
    assert kw["target_peer"].name == "pframe", "the row typed partner is preferred"
    assert kw["partner_leg"] == STAMP and kw["source_currency"] == "ECU" and kw["dest_currency"] == "BCU"
    assert partner_send.quarantine == ["registry-pframe", ("td", PARTNER_TD)] and partner_send.dispatch == [SENDER.did]


@pytest.mark.parametrize("rows, why", [
    (_sender_rows(checked=dt.datetime.now(UTC) - dt.timedelta(hours=2)), "verdict partner, or not checked recently"),
    (_sender_rows(verdict="suspended"), "verdict suspended"),
    (_sender_rows(verdict=None), "verdict none"),
    ([_partner(status="INACTIVE")], "verdict none"),
    (_sender_rows(verdict="draining"), "verdict draining"),   # V0685 85-B3: a treaty that drains starts no swap
])
def test_a_partner_frame_not_held_active_now_is_refused_before_any_leg(partner_send, rows, why):
    out, attempt = partner_send.run(rows)
    assert isinstance(out, HTTPException) and out.status_code == 403, out
    assert "does not hold active now" in out.detail and why in out.detail and "(no funds moved)" in out.detail
    assert partner_send.swaps == [] and partner_send.stamps == [] and not attempt.dispatched


def test_a_partner_frame_with_this_frames_unit_name_is_refused(partner_send):
    out, attempt = partner_send.run(_sender_rows(ccy="ECU"))
    assert isinstance(out, HTTPException) and out.status_code == 409 and "names its unit ECU" in out.detail, out
    assert partner_send.swaps == [] and not attempt.dispatched


def test_a_partner_frame_whose_unit_is_unknown_is_refused(partner_send):
    out, attempt = partner_send.run(_sender_rows(ccy=None))
    assert isinstance(out, HTTPException) and out.status_code == 409 and "settlement currency" in out.detail, out
    assert partner_send.swaps == [] and not attempt.dispatched


def test_a_quarantined_partner_registry_and_an_unnamed_treaty_are_refused(partner_send):
    partner_send.quarantined = True
    out, attempt = partner_send.run(_sender_rows())
    assert isinstance(out, HTTPException) and out.status_code == 403 and partner_send.stamps == [], out
    partner_send.quarantined, partner_send.stamp_refused = False, True
    out, attempt = partner_send.run(_sender_rows())
    assert isinstance(out, HTTPException) and out.status_code == 403 and "treaty" in out.detail, out
    assert partner_send.swaps == [] and partner_send.dispatch == [] and not attempt.dispatched


def test_a_partner_row_that_names_no_registry_is_refused(partner_send):
    out, attempt = partner_send.run(_sender_rows(name=""))
    assert isinstance(out, HTTPException) and out.status_code == 409 and "names no registry" in out.detail, out
    assert partner_send.swaps == [] and not attempt.dispatched


# ── the swap into a partner frame ─────────────────────────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, body):
        self._b, self.status_code = body, 200

    def json(self):
        return self._b


@pytest.fixture
def booth(monkeypatch, own):
    """The real booth with its TEG answers scripted; every call records (what, base, key)."""
    seen = NS(calls=[], events=[], dead=[], dest=[], paired=[], asked=[])
    seen.dest_base = PARTNER_TEG
    seen.partner_base = PARTNER_TEG                                  # FX_PARTNER_TEGS names it under the partner's domain
    seen.identity = [f"spiffe://{PARTNER_TD}/service/pframe-nginx-teg"]   # what the server at that address presents

    async def _nobody(db, registry_id):
        return None

    async def _base(teg_id, registry_id, **_):
        seen.dest.append((teg_id, registry_id))
        return seen.dest_base

    async def _pct(*_a, **_k):
        return None

    async def _dl(db, **kw):
        seen.dead.append(kw)

    def _event(event_type, **kw):
        seen.events.append((event_type, kw))

    async def _fee(teg_base, admin_key, **move):
        seen.calls.append((move["reason"], teg_base, admin_key))
        return NS(status_code=200)

    async def _read(base, key):
        seen.calls.append(("reserve", base, key))
        return Decimal("1000") if base == LOCAL_TEG else Decimal("500")

    async def _nothing(*_a, **_k):
        return None

    real_paired = ti._fx_peer_teg_ids

    def _paired(ccy, teg_id, reg_id):
        seen.paired.append((ccy, teg_id, reg_id))
        return real_paired(ccy, teg_id, reg_id)
    monkeypatch.setattr(flg, "quarantined_registry", _nobody, raising=False)
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("TEG_ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setenv("TEG_API_BASE_URL", LOCAL_TEG)
    monkeypatch.delenv("FX_ROUTE_PEERS", raising=False)
    monkeypatch.setattr(ti, "_fx_rate", lambda a, b: Decimal("0.5"))
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _pct)
    monkeypatch.setattr(ti, "_record_fx_dead_letter", _dl)
    monkeypatch.setattr(ti, "_emit_fx_event", _event)
    monkeypatch.setattr(ti, "_fx_teg_move", _fee)
    monkeypatch.setattr(ti, "_fx_read_reserve", _read)
    monkeypatch.setattr(ti, "_fx_breaker_check_and_update", _nothing)
    monkeypatch.setattr(ti, "_fx_enforce_caps", lambda *a, **k: None)
    monkeypatch.setattr(ti, "_fx_peer_teg_ids", _paired)

    def _identity(base, timeout=5.0):
        seen.asked.append(base)
        if isinstance(seen.identity, Exception):
            raise seen.identity
        return list(seen.identity)
    monkeypatch.setattr(ti, "_teg_server_identity", _identity, raising=False)

    def run(script, *, peer, leg=None, mode="pool", fee_pool_pct=None):
        monkeypatch.setenv("FX_RATE_MODE", mode)
        if seen.partner_base:
            monkeypatch.setenv("FX_PARTNER_TEGS", f"other.example.org=https://other-teg:8443,{PARTNER_TD}={seen.partner_base}")
        else:
            monkeypatch.delenv("FX_PARTNER_TEGS", raising=False)
        if fee_pool_pct is None:
            monkeypatch.delenv("FX_FEE_POOL_PCT", raising=False)
        else:                     # 0: the whole fee leaves the destination's reserve, so a fee leg is sent there
            monkeypatch.setenv("FX_FEE_POOL_PCT", fee_pool_pct)

        async def _leg(teg_base, admin_key, **move):
            seen.calls.append((move["reason"], teg_base, admin_key))
            st, why = script[move["reason"]]
            return st, (_Resp({"transaction_id": f"tx-{move['reason']}"}) if st == "moved" else None), why
        monkeypatch.setattr(ti, "_fx_move_until_known", _leg)
        req = ti.CrossRegistryTransferRequest(receiver_did=RX, amount="20")
        try:
            return _run(ti._fx_cross_currency_swap(
                xfer_req=req, current_agent=SENDER, sender_did=SENDER.did, target_teg_id="teg-layer-pframe",
                target_registry_id="registry-pframe", target_peer=peer, source_currency="ECU", dest_currency="BCU",
                db=None, partner_leg=leg))
        except HTTPException as e:
            return e
    seen.run = run
    return seen


MOVED = {"fx_swap_lock": ("moved", ""), "fx_swap_credit": ("moved", "")}


def test_the_partner_swap_sends_no_shared_key_to_the_partner_teg(booth):
    out = booth.run(MOVED, peer=_partner(), leg=dict(STAMP), fee_pool_pct="0")
    assert getattr(out, "status", None) == "completed", out
    local = [c for c in booth.calls if c[1] == LOCAL_TEG]
    dest = [c for c in booth.calls if c[1] == PARTNER_TEG]
    assert [c[0] for c in local] == ["reserve", "fx_swap_lock"] and all(c[2] == ADMIN_KEY for c in local), local
    assert [c[0] for c in dest] == ["reserve", "fx_swap_credit", "fx_swap_fee"], dest
    assert all(c[2] == "" for c in dest), f"a key went to the partner frame's TEG: {dest}"
    assert booth.dest == [] and booth.paired == [], \
        "the partner frame's TEG by its trust domain, never a name and never an FX entry that shares the unit name"
    assert booth.asked == [PARTNER_TEG], "its identity read before anything was read from it"


def test_the_partner_swap_carries_the_stamp_on_its_event_and_its_receipt(booth):
    out = booth.run(MOVED, peer=_partner(), leg=dict(STAMP))
    assert out.cross_root == STAMP
    (etype, kw), = booth.events
    assert etype == "FxSwapSettled" and kw["cross_root"] == STAMP


def test_control_a_same_root_swap_keeps_its_key_and_carries_no_stamp(booth):
    out = booth.run(MOVED, peer=_frame(name="pframe", td=PARTNER_TD, ccy="BCU"), fee_pool_pct="0")
    assert getattr(out, "status", None) == "completed" and out.cross_root is None, out
    assert all(c[2] == ADMIN_KEY for c in booth.calls), booth.calls
    assert [c[0] for c in booth.calls if c[1] == PARTNER_TEG] == ["reserve", "fx_swap_credit", "fx_swap_fee"]
    assert booth.paired == [("BCU", "teg-layer-pframe", "registry-pframe")] and booth.asked == []
    (etype, kw), = booth.events
    assert kw.get("cross_root") is None


def test_a_partner_frame_without_the_stamp_is_refused_before_the_first_leg(booth):
    for peer in (_partner(), _partner(peer_type="frame"), _partner(verdict=None)):
        out = booth.run(MOVED, peer=peer)
        assert isinstance(out, HTTPException) and out.status_code == 403, out
        assert "is a frame of a partner root" in out.detail and "(no funds moved)" in out.detail
    assert booth.calls == [] and booth.dest == []


def test_a_partner_teg_without_an_https_address_is_refused_before_any_read(booth):
    for base in ("http://pframe-teg:8080", ""):   # an address without TLS, or none under the partner's domain
        booth.partner_base = base
        out = booth.run(MOVED, peer=_partner(), leg=dict(STAMP))
        assert isinstance(out, HTTPException) and out.status_code == 503 and "no mTLS address" in out.detail, out
        assert "(no funds moved)" in out.detail and booth.calls == [] and booth.asked == []


def test_a_refused_partner_credit_refunds_locally_and_stamps_the_refund(booth):
    script = {"fx_swap_lock": ("moved", ""), "fx_swap_credit": ("refused", "TEG 403: refused"),
              "fx_swap_refund": ("moved", "")}
    out = booth.run(script, peer=_partner(), leg=dict(STAMP), mode="fixed")
    assert isinstance(out, HTTPException) and out.status_code == 409, out
    refund = [c for c in booth.calls if c[0] == "fx_swap_refund"]
    assert refund == [("fx_swap_refund", LOCAL_TEG, ADMIN_KEY)], booth.calls
    (etype, kw), = booth.events
    assert etype == "FxSwapRefunded" and kw["cross_root"] == STAMP


class _Client:
    def __init__(self):
        self.calls = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("post", url, dict(headers or {})))
        return httpx.Response(200, json={"status": "moved"}, request=httpx.Request("POST", url))

    async def get(self, url, headers=None, timeout=None):
        self.calls.append(("get", url, dict(headers or {})))
        return httpx.Response(200, json={"balance": "12.5"}, request=httpx.Request("GET", url))


def test_an_empty_key_sends_no_authorization_header(monkeypatch):
    monkeypatch.setenv("TEG_API_BASE_URL", LOCAL_TEG)
    client = _Client()
    monkeypatch.setattr(ti, "_get_teg_client", lambda: client)
    move = dict(from_did="@fx_reserve", to_did=RX, amount="1", reason="fx_swap_credit", idem_key="k-1")
    _run(ti._fx_teg_move(PARTNER_TEG, "", **move))
    assert _run(ti._fx_read_reserve(PARTNER_TEG, "")) == Decimal("12.5")
    _run(ti._fx_teg_move(LOCAL_TEG, ADMIN_KEY, **move))
    _run(ti._fx_read_reserve(LOCAL_TEG, ADMIN_KEY))
    headers = [c[2] for c in client.calls]
    assert headers[:2] == [{}, {}], headers
    assert headers[2:] == [{"Authorization": f"Bearer {ADMIN_KEY}"}] * 2, headers


@pytest.mark.parametrize("address", [PARTNER_TEG, "https://teg-b.example.net:8443", LOCAL_TEG + "0", "http://local-teg.example.net:8080"],
                         ids=["a-partners", "another-of-our-root", "longer-port", "longer-host"])
def test_another_ledger_is_asked_without_this_ledgers_key(monkeypatch, address):
    """V0691 90-SM: this ledger's admin key goes to this registry's own ledger alone, and a call without it has an end."""
    monkeypatch.setenv("TEG_API_BASE_URL", LOCAL_TEG + "/")
    client, limits, real = _Client(), [], ti._answered_whole

    async def limited(call, whole):
        limits.append(whole)
        return await real(call, whole)

    monkeypatch.setattr(ti, "_get_teg_client", lambda: client)
    monkeypatch.setattr(ti, "_answered_whole", limited)
    move = dict(from_did="@fx_reserve", to_did=RX, amount="1", reason="fx_swap_credit", idem_key="k-1")
    _run(ti._fx_teg_move(address, ADMIN_KEY, **move))
    _run(ti._fx_read_reserve(address, ADMIN_KEY))
    assert [c[2] for c in client.calls] == [{}, {}], client.calls
    assert limits == [25.0, 15.0]
    client.calls, limits[:] = [], []
    _run(ti._fx_teg_move(LOCAL_TEG, ADMIN_KEY, **move))
    _run(ti._fx_read_reserve(LOCAL_TEG, ADMIN_KEY))
    assert [c[2] for c in client.calls] == [{"Authorization": f"Bearer {ADMIN_KEY}"}] * 2, client.calls
    assert limits == [None, None]


def test_the_fx_event_carries_the_stamp_only_when_given(monkeypatch):
    received = []

    class _Em:
        def emit_background(self, **kw):
            received.append(kw)
    from agentvault_registry import event_emitter as ee
    monkeypatch.setattr(ee, "get_event_emitter", lambda: _Em())
    common = dict(swap_id="s-1", sender_did="did:a", receiver_did=RX, amount_in=Decimal("20"), source_currency="ECU",
                  amount_out_net=Decimal("9.95"), fee=Decimal("0.05"), dest_currency="BCU", rate=Decimal("0.5"),
                  source_frame=OWN_TD, dest_frame=PARTNER_TD, source_teg="teg-layer", dest_teg="teg-layer-pframe")
    ti._emit_fx_event("FxSwapSettled", **common)
    ti._emit_fx_event("FxSwapSettled", **common, cross_root=dict(STAMP))
    old, new = received[0]["data"], received[1]["data"]
    assert "cross_root" not in old and new["cross_root"] == STAMP
    assert {k: v for k, v in new.items() if k != "cross_root"} == old


# ── the stamp names the treaty the way the verdict does ───────────────────────────────────────────────────────────

GTD, BTD = "genesis.example.org", "partner.example.net"


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(priv, jwk, kid, td, now):
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": td, "url": f"https://{td}"},
                         iss={"trust_domain": td, "name": td, "kid": kid, "licence": None}, plan="genesis",
                         network=td, key=jwk, now=dt.datetime.fromtimestamp(now - 1000, UTC))
    return fl.sign_jws(p, priv, kid=kid)


def _partner_cert(ipriv, ikid, iroot_jws, sub_root_jws, *, vf, vu, now):
    iroot, sub = fl.load_cert(iroot_jws), fl.load_cert(sub_root_jws)
    terms = {"roots": [{"trust_domain": iroot.sub_td, "genesis_hash": iroot.hash, "unit": "ECU", "fx_cap_per_24h": 1000},
                       {"trust_domain": sub.sub_td, "genesis_hash": sub.hash, "unit": "BCU", "fx_cap_per_24h": 500}],
             "valid_from": vf, "valid_until": vu}
    p = fl.build_partner_payload(partner_genesis=sub, terms=terms,
                                 iss={"trust_domain": iroot.sub_td, "name": iroot.sub_name, "kid": ikid,
                                      "licence": iroot.hash},
                                 network=iroot.sub_td, now=dt.datetime.fromtimestamp(now - 100, UTC))
    return fl.sign_jws(p, ipriv, kid=ikid)


@pytest.fixture
def treaty(monkeypatch):
    now = int(time.time())
    apriv, ajwk, akid = _key()
    aroot = _genesis(apriv, ajwk, akid, GTD, now)
    bpriv, bjwk, bkid = _key()
    broot = _genesis(bpriv, bjwk, bkid, BTD, now)
    w = NS(aroot=aroot, broot=broot, apriv=apriv, akid=akid, bpriv=bpriv, bkid=bkid, now=now,
           state="active", root_row=NS(jws=aroot), host=BTD)
    w.partner = _partner_cert(apriv, akid, aroot, broot, vf=now - 3600, vu=now + 86400, now=now)

    async def _domains(db):
        return frozenset({BTD})

    async def _get_cert(db, role):
        return w.root_row if role == "root" else None

    async def _roots(db, *, root, now_ts, carried=None):
        return {BTD: fl.PartnerRoot(trust_domain=BTD, certificate=w.partner, state=w.state)} if w.partner else {}
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    monkeypatch.setattr(fl, "partner_root_domains", _domains)
    monkeypatch.setattr(fl, "partner_root_of_card", lambda card, tds: w.host if card and w.host in tds else None)
    monkeypatch.setattr(fl, "get_cert", _get_cert)
    monkeypatch.setattr(fl, "partner_roots", _roots)
    return w


def test_the_stamp_names_both_roots_and_the_treaty_by_its_certificate_hash(treaty):
    stamp = _run(ti._cross_root_stamp(None, _partner(), PARTNER_TD))
    assert stamp == {"home_root": GTD, "host_root": BTD, "treaty": fl.licence_hash(treaty.partner),
                     "governing_policy": "host_frame"}


def _refused(peer=None):
    with pytest.raises(HTTPException) as e:
        _run(ti._cross_root_stamp(None, peer or _partner(), PARTNER_TD))
    assert e.value.status_code == 403 and "(no funds moved)" in e.value.detail
    return e.value.detail


def test_the_stamp_is_refused_when_the_treaty_cannot_be_named(treaty, monkeypatch):
    assert "names no partner root" in _refused(NS(**{**vars(_partner()), "cached_registry_card": None}))
    treaty.state = "revoked"
    assert "says revoked" in _refused()
    treaty.state = "active"
    treaty.partner = _partner_cert(treaty.bpriv, treaty.bkid, treaty.broot, treaty.aroot, vf=treaty.now - 3600,
                                   vu=treaty.now + 86400, now=treaty.now)     # signed by the other root, for this one
    assert "does not verify" in _refused()
    treaty.partner = _partner_cert(treaty.apriv, treaty.akid, treaty.aroot, treaty.broot, vf=treaty.now - 7200,
                                   vu=treaty.now - 60, now=treaty.now)
    assert "is expired" in _refused()
    treaty.partner = None
    assert "holds no partner certificate" in _refused()
    treaty.root_row = None
    assert "root does not verify" in _refused()
    monkeypatch.delenv("FEDERATION_GENESIS_TRUST_DOMAIN")
    assert "no network is configured" in _refused()


# ── a quote and a pool read stay off a partner frame ──────────────────────────────────────────────────────────────

@pytest.fixture
def priced(monkeypatch, own):
    import agentvault_registry.services.jurisdiction as juris
    seen = NS(ccy=[], reserves=[])

    async def _no_jurisdiction(*_a, **_k):
        return None

    async def _home(db, did):
        return "teg-layer-pframe", "registry-pframe"

    async def _ccy(db, target_peer=None, trust_domain=None):
        seen.ccy.append(getattr(target_peer, "name", None))
        raise HTTPException(status_code=418, detail="sentinel: the currency read was reached")

    async def _reserve(base, key):
        seen.reserves.append(base)
        return Decimal("1000")
    monkeypatch.setattr(juris, "check_jurisdiction", _no_jurisdiction)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _home)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_fx_read_reserve", _reserve)
    return seen


def _quote(db):
    try:
        return _run(_route(ti.fx_quote)(req=ti.FxQuoteRequest(receiver_did=RX_LEGACY, amount="1"), request=None,
                                        current_agent=NS(did=SENDER.did), db=db))
    except HTTPException as e:
        return e


def _pool(db):
    try:
        return _run(_route(ti.fx_pool)(request=None, receiver_did=RX_LEGACY, current_agent=NS(did=SENDER.did), db=db))
    except HTTPException as e:
        return e


@pytest.mark.parametrize("call", [_quote, _pool])
def test_no_quote_and_no_pool_read_for_a_partner_frame(priced, call):
    out = call(_Db([_partner(peer_type="frame")]))
    assert isinstance(out, HTTPException) and out.status_code == 409 and "partner root" in out.detail, out
    assert priced.ccy == [] and priced.reserves == []
    out = call(_Db([_frame(name="pframe", td=PARTNER_TD)]))
    assert isinstance(out, HTTPException) and out.status_code == 418, "control: a frame row reaches the currency read"


# ── the public rates, the admin pool and the reserve keeper skip a partner frame ──────────────────────────────────

@pytest.fixture
def rates(monkeypatch, own):
    seen = NS(asked=[])
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("FX_RATE_MODE", "pool")
    monkeypatch.delenv("FX_ROUTE_PEERS", raising=False)
    monkeypatch.delenv("FX_ROUTE_ENABLED", raising=False)
    monkeypatch.setitem(ti._FX_RATE_CACHE, "data", None)
    monkeypatch.setitem(ti._FX_RATES_CACHE, "data", None)
    monkeypatch.setattr(ti, "_local_frame_currency", lambda: "ECU")

    async def _base(teg_id, registry_id, **_):
        seen.asked.append((teg_id, registry_id))
        return f"https://{teg_id}.example:8443"

    async def _read(base, key):
        return Decimal("100000")

    async def _ccy(db, target_peer=None, trust_domain=None):
        return getattr(target_peer, "ccy", None)
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(ti, "_fx_read_reserve", _read)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    return seen


PARTNER_AS_FRAME = dict(name="pframe", peer_type="frame")


def test_the_public_rate_never_prices_against_a_partner_frame(rates):
    out = _run(_route(ti.fx_rate_public)(request=None, db=_Db([_partner(**PARTNER_AS_FRAME)])))
    assert out == {"available": False, "reason": "no_cross_currency_peer", "local_currency": "ECU"}, out
    assert rates.asked == []
    ti._FX_RATE_CACHE["data"] = None
    out = _run(_route(ti.fx_rate_public)(request=None, db=_Db([_frame(name="pframe", td=PARTNER_TD, ccy="BCU")])))
    assert out.get("available") is True and rates.asked, f"control: a frame row is priced: {out}"


def test_the_public_rates_read_no_partner_reserve(rates):
    out = _run(_route(ti.fx_rates_public)(request=None, db=_Db([_partner(**PARTNER_AS_FRAME)])))
    assert out.get("available") is False and out.get("reason") == "insufficient_reserves", out
    assert rates.asked == []
    ti._FX_RATES_CACHE["data"] = None
    out = _run(_route(ti.fx_rates_public)(request=None, db=_Db([_frame(name="pframe", td=PARTNER_TD, ccy="BCU")])))
    assert out.get("available") is True and rates.asked, f"control: a frame row's reserve is read: {out}"


def test_the_admin_pool_never_resolves_a_partner_frame(rates):
    out = _run(_route(ti.fx_pool_admin)(request=None, db=_Db([_partner(**PARTNER_AS_FRAME)]), _admin=None))
    assert out.get("available") is False and rates.asked == [], out
    out = _run(_route(ti.fx_pool_admin)(request=None, db=_Db([_frame(name="pframe", td=PARTNER_TD, ccy="BCU")]),
                                        _admin=None))
    assert rates.asked, f"control: a frame row's pool is read: {out}"


def test_the_reserve_keeper_never_anchors_on_a_partner_frame(rates):
    from agentvault_registry.background_tasks.fx_reserve_keeper import FxReserveKeeper
    assert _run(FxReserveKeeper()._anchor_reserve(_Db([_partner(**PARTNER_AS_FRAME)]), "BCU", "k")) is None
    assert rates.asked == []
    got = _run(FxReserveKeeper()._anchor_reserve(_Db([_frame(name="pframe", td=PARTNER_TD, ccy="BCU")]), "BCU", "k"))
    assert got == Decimal("100000") and rates.asked == [("teg-layer-pframe", "registry-pframe")]


# ── no FX route step reaches a partner frame ──────────────────────────────────────────────────────────────────────

GD_PARTNER = {"currency": "BCU", "registry_id": "registry-pframe", "teg_id": "teg-layer-pframe",
              "router_did": "did:theprotocol:fx-router-pframe", "url": "https://pframe.example.net:8443"}
GD_PEER = {"currency": "BCU", "registry_id": "registry-bframe", "teg_id": "teg-layer-bframe",
           "router_did": "did:theprotocol:fx-router-bframe", "url": "https://bframe.example.org:8443"}


@pytest.fixture
def route(monkeypatch, own):
    """The route engine on; the receiver's home, the ACTIVE rows by registry and the gateway are set per test."""
    seen = NS(home=(None, None), rows={}, gd=None, ccy=[], refunds=[], tokens=[], gw_dry=[], ingress=[], breaker=[],
              real_1to1=ti._fx_route_1to1_2pc)                 # the real leg, before the origin tests stub it
    router = NS(id=1, did="did:theprotocol:fx-router-eu")

    async def _home(db, did):
        return seen.home

    async def _find(db, registry_id):
        return seen.rows.get(registry_id)

    async def _ccy(db, target_peer=None, trust_domain=None):
        seen.ccy.append(getattr(target_peer, "name", None))
        return getattr(target_peer, "ccy", None)

    async def _refund(db, router_agent, router_did, origin_did, amount, route_id, **kw):
        seen.refunds.append((origin_did, amount))
        return True

    async def _token(agent_id, did):
        seen.tokens.append(did)
        raise RuntimeError("sentinel: a TEG token was minted")

    async def _gw_dry(*a, **k):
        seen.gw_dry.append(a[1]["registry_id"])
        return HTTPException(status_code=418, detail="sentinel: the gateway's dry run was asked")

    async def _ingress(*a, **k):
        seen.ingress.append(k.get("target_registry_id"))
        raise AssertionError("an ingress leg was sent")

    async def _breaker(reg):
        seen.breaker.append(reg)
        raise HTTPException(status_code=418, detail="sentinel: the egress breaker was read")

    async def _nobody(db, registry_id):
        return None
    monkeypatch.setattr(ti, "_fx_route_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_enabled", lambda: True)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: router.did)
    monkeypatch.setattr(ti, "_local_frame_currency", lambda: "ECU")
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _home)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _find)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_fx_route_gateway_for_currency", lambda ccy: seen.gd)
    monkeypatch.setattr(ti, "_fx_route_refund_to_origin", _refund)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_fx_route_gateway_refusal", _gw_dry)
    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _ingress)
    monkeypatch.setattr(ti, "_fx_egress_breaker_state", _breaker)
    monkeypatch.setattr(flg, "quarantined_registry", _nobody, raising=False)
    seen.db = lambda rows=(): _Db(rows, agent=router)
    return seen


def test_the_route_plan_refuses_a_partner_receiver_and_a_partner_gateway(route):
    route.home, route.rows = ("teg-layer-pframe", "registry-pframe"), {"registry-pframe": _partner()}
    out = _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_LEGACY))
    assert out["routable"] is False and out["refusal"] == "partner", out
    assert route.ccy == [], "refused before the receiver's currency is read"
    route.home, route.rows = (None, None), {}
    out = _run(ti._fx_route_hop_plan(route.db([_partner()]), final_receiver_did=RX))
    assert out["refusal"] == "partner" and PARTNER_TD in out["detail"], "a receiver whose DID names the partner frame"
    route.home, route.rows = ("teg-layer-bframe-op", "registry-bframe-op"), {
        "registry-bframe-op": _frame(name="bframe-op", ccy="BCU"), "registry-pframe": _partner()}
    route.gd = dict(GD_PARTNER)
    out = _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_PEER))
    assert out["refusal"] == "partner" and "the gateway registry-pframe" in out["detail"], out
    route.gd, route.rows["registry-bframe"] = dict(GD_PEER), _frame(name="bframe", ccy="BCU")
    out = _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_PEER))
    assert out["routable"] is True, f"control: a same-root gateway routes: {out}"


def _hop(route, receiver, *, post_conversion=False):
    try:
        return _run(ti._fx_route_hop_execute_inner(
            route.db(), route_id="r-1", final_receiver_did=receiver, amount="5", hop_budget=3,
            origin_did="did:theprotocol:origin", origin_frame=PEER_TD, memo="m", post_conversion=post_conversion))
    except HTTPException as e:
        return e


def test_the_hop_returns_the_ingress_when_the_receiver_is_a_partner_frame(route):
    route.home, route.rows = ("teg-layer-pframe", "registry-pframe"), {"registry-pframe": _partner()}
    out = _hop(route, RX_LEGACY)
    assert isinstance(out, HTTPException) and out.status_code == 403, out
    assert "FX route refused" in out.detail and "partner root" in out.detail and ti._FX_COMPENSATED_MARK in out.detail
    assert route.refunds == [("did:theprotocol:origin", "5")] and route.ccy == []
    route.refunds.clear()
    out = _hop(route, RX_LEGACY, post_conversion=True)
    assert out.status_code == 403 and route.refunds == [] and "stay parked here" in out.detail, out


def test_the_hop_returns_the_ingress_when_its_gateway_is_a_partner_frame(route):
    route.home = ("teg-layer-bframe-op", "registry-bframe-op")
    route.rows = {"registry-bframe-op": _frame(name="bframe-op", ccy="BCU"), "registry-pframe": _partner()}
    route.gd = dict(GD_PARTNER)
    out = _hop(route, RX_PEER)
    assert isinstance(out, HTTPException) and out.status_code == 403, out
    assert "the gateway registry-pframe is a frame of a partner root" in out.detail
    assert route.refunds == [("did:theprotocol:origin", "5")]


def test_a_route_leg_to_a_partner_frame_is_refused_before_any_token(route):
    leg = route.real_1to1
    ok, err, credited, _tid = _run(leg(route.db(), sender_agent=SENDER, sender_did=SENDER.did, receiver_did=RX,
                                       amount="5", target_teg_id="teg-layer-pframe",
                                       target_registry_id="registry-pframe", target_peer=_partner(), memo="m"))
    assert ok is False and credited == "0" and err.nothing_moved and "partner root" in str(err), err
    assert route.tokens == []
    _run(leg(route.db(), sender_agent=SENDER, sender_did=SENDER.did, receiver_did=RX_PEER, amount="5",
             target_teg_id="teg-layer-asia", target_registry_id="registry-asia", target_peer=_frame(), memo="m"))
    assert route.tokens == [SENDER.did], "control: a same-root leg goes on to its token"


def test_the_route_origin_never_dials_a_partner_gateway(route, monkeypatch):
    monkeypatch.setattr(ti, "_fx_route_my_gateway", lambda: dict(GD_PARTNER))
    route.rows = {"registry-pframe": _partner()}
    req = ti.CrossRegistryTransferRequest(receiver_did=RX_PEER, amount="5")
    with pytest.raises(HTTPException) as e:
        _run(ti._fx_route_origin(route.db(), SENDER, req))
    assert e.value.status_code == 403 and "(no funds moved)" in e.value.detail, e.value.detail
    assert route.gw_dry == [] and route.ingress == []
    route.rows = {"registry-pframe": _frame(name="pframe", td=PARTNER_TD)}
    with pytest.raises(HTTPException) as e:
        _run(ti._fx_route_origin(route.db(), SENDER, req))
    assert e.value.status_code == 418 and route.gw_dry == ["registry-pframe"], "control: a frame gateway is asked"


def test_the_reserve_origin_never_reads_a_partner_gateway(route):
    route.gd, route.rows = dict(GD_PARTNER), {"registry-pframe": _partner()}
    req = ti.CrossRegistryTransferRequest(receiver_did=RX_PEER, amount="5")
    with pytest.raises(HTTPException) as e:
        _run(ti._fx_route_origin_reserve(route.db(), SENDER, req, dest_ccy="BCU"))
    assert e.value.status_code == 403 and "(no funds moved)" in e.value.detail and route.breaker == []
    route.rows = {"registry-pframe": _frame(name="pframe", td=PARTNER_TD)}
    with pytest.raises(HTTPException) as e:
        _run(ti._fx_route_origin_reserve(route.db(), SENDER, req, dest_ccy="BCU"))
    assert e.value.status_code == 418 and route.breaker == ["registry-pframe"]


# ── a held partner swap is never closed from here ─────────────────────────────────────────────────────────────────

SWAP = "3f2b8c1d-6e4a-4b7f-9c2d-1a0e5f7b9c3d"


def test_a_partner_destination_is_known_from_the_held_row_alone():
    assert fhc.dest_is_partner(NS(cross_root=dict(STAMP))), "the stamp the swap's park site wrote"
    for row in (NS(cross_root=None), NS(cross_root={}), NS()):
        assert not fhc.dest_is_partner(row), row


@pytest.fixture
def legs(monkeypatch):
    seen = NS(teg=[], dest=[])

    async def _teg(base, key):
        seen.teg.append(base)
        return {"answer": "moved" if key.endswith("lock") or "lock" in key else "not_run", "executions": []}

    async def _store(key, around):
        return {"answer": "recorded", "events": ["e1"]}

    async def _base(teg_id, registry_id, **_):
        seen.dest.append(teg_id)
        return PARTNER_TEG
    monkeypatch.setenv("TEG_API_BASE_URL", LOCAL_TEG)
    monkeypatch.setattr(fhc, "read_teg_leg", _teg)
    monkeypatch.setattr(fhc, "read_store_leg", _store)
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    return seen


def _held_row(cross_root=None):
    return NS(route_id=SWAP, phase=fhc.HELD_PHASE, status="pending", claimed_by=None, closed_at=None, closed_by=None,
              swap_stage="credit", dest_teg_id="teg-layer-pframe", dest_registry_id="registry-pframe", last_error="",
              created_at=dt.datetime.now(UTC), cross_root=cross_root)


def test_a_partner_credit_is_never_read_from_here(legs):
    placed = {"stage": "credit", "dest_teg_id": "teg-layer-pframe", "dest_registry_id": "registry-pframe",
              "placed_by": "recorded", "dest_partner": True}
    got = _run(fhc.read_legs(_held_row(), placed))
    assert got["credit"]["teg"]["answer"] == "unreadable" and "partner root" in got["credit"]["teg"]["why"], got
    assert legs.dest == [] and legs.teg == [LOCAL_TEG, LOCAL_TEG], (legs.dest, legs.teg)
    outcome, sentence, leg = fhc.decide("credit", got)
    assert outcome == "unknown" and leg == "credit" and "partner root" in sentence


def test_the_close_act_refuses_a_held_partner_swap_without_dialling_its_teg(legs, monkeypatch):
    held = {}

    async def _load(db, row_id):
        return held["row"]
    monkeypatch.setattr(fhc, "_load", _load)
    # the partner frame's rows renamed to another frame's name, or deleted, or unreadable: the stamp on the row decides
    for db in (_Db([_frame(name="pframe", td=PARTNER_TD)]), _Db([]), _Db(fail=True)):
        held["row"] = _held_row(cross_root=dict(STAMP))
        legs.teg.clear()
        with pytest.raises(fhc.CloseRefused) as e:
            _run(fhc.close_held(db, "dl-1", actor="admin", reason="closing a held swap"))
        assert e.value.code == "unknown" and e.value.status == 503, e.value.sentence
        assert legs.dest == [] and PARTNER_TEG not in legs.teg
        assert not [q for q in db.asked if "peer_registries" in q], "no peer row read decides it"
    # the control: a same-root swap whose destination shares its name with a partner frame is read there, as before
    held["row"] = _held_row()
    legs.teg.clear()
    db = _Db([_partner(name="pframe")])
    with pytest.raises(fhc.CloseRefused):
        _run(fhc.close_held(db, "dl-1", actor="admin", reason="closing a held swap"))
    assert legs.dest == ["teg-layer-pframe"] and PARTNER_TEG in legs.teg, "control: a frame's credit is read there"
    assert not [q for q in db.asked if "peer_registries" in q]


# ── the partner frame's TEG is found by its trust domain, and must present its identity ───────────────────────────

def test_the_partner_teg_address_is_read_by_trust_domain(monkeypatch):
    monkeypatch.setenv("FX_PARTNER_TEGS", f" other.example.org=https://other-teg:8443 , PFRAME.Example.NET=https://teg.pframe:8443/ ")
    assert ti._partner_teg_base(PARTNER_TD) == "https://teg.pframe:8443"
    assert ti._partner_teg_base(f"spiffe://{PARTNER_TD}/") == "https://teg.pframe:8443"
    for td in (PEER_TD, "", None, "pframe"):
        assert ti._partner_teg_base(td) == "", td
    monkeypatch.delenv("FX_PARTNER_TEGS")
    assert ti._partner_teg_base(PARTNER_TD) == ""


def test_a_partner_row_carrying_another_frames_name_is_dialled_by_its_trust_domain(booth):
    # a partner row named like a frame of this network (asia): its TEG is the address of the partner's trust domain
    out = booth.run(MOVED, peer=_partner(name="asia"), leg=dict(STAMP), fee_pool_pct="0")
    assert getattr(out, "status", None) == "completed", out
    assert booth.dest == [], "no name resolution for a partner frame"
    assert {c[1] for c in booth.calls} == {LOCAL_TEG, PARTNER_TEG} and booth.asked == [PARTNER_TEG], booth.calls


def test_a_partner_teg_that_presents_another_identity_is_refused_before_anything_is_read_or_sent(booth):
    for identity, says in (
            ([f"spiffe://{PEER_TD}/service/asia-nginx-teg"], f"of the trust domain {PEER_TD}"),   # this network's ASIA
            ([f"spiffe://{OWN_TD}/service/teg-layer"], f"of the trust domain {OWN_TD}"),          # this frame's own
            ([], "carries 0 SPIFFE IDs"),
            ([f"spiffe://{PARTNER_TD}/a", f"spiffe://{PEER_TD}/b"], "carries 2 SPIFFE IDs"),
            (OSError("connection refused"), "could not be read (OSError)"),
    ):
        booth.identity, booth.calls[:] = identity, []
        out = booth.run(MOVED, peer=_partner(), leg=dict(STAMP))
        assert isinstance(out, HTTPException) and out.status_code == 503, (identity, out)
        assert "is not the partner frame" in out.detail and says in out.detail and "(no funds moved)" in out.detail, out.detail
        assert booth.calls == [] and booth.dead == [] and booth.events == [], (identity, booth.calls)
    booth.identity = [f"spiffe://{PARTNER_TD.upper()}/service/pframe-nginx-teg"]   # the control: its own, in any case
    assert getattr(booth.run(MOVED, peer=_partner(), leg=dict(STAMP)), "status", None) == "completed"


def _tls_pair(tmp_path, uri, dns="localhost"):
    """A CA and a server leaf naming `uri` and `dns`, written as PEM files; returns (ca_path, cert_path, key_path)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = dt.datetime.now(UTC)

    def _name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(_name("test ca")).issuer_name(_name("test ca"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(hours=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder().subject_name(_name("teg")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri), x509.DNSName(dns)]),
                           critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = []
    for name, blob in (("ca.pem", ca.public_bytes(serialization.Encoding.PEM)),
                       ("leaf.pem", leaf.public_bytes(serialization.Encoding.PEM)),
                       ("leaf.key", key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))):
        (tmp_path / name).write_bytes(blob)
        paths.append(str(tmp_path / name))
    return tuple(paths)


def _serve_tls(cert, key, count):
    """A TLS server on 127.0.0.1 that completes `count` handshakes and sends nothing; returns its port."""
    import socket
    import ssl
    import threading
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    srv.settimeout(10)

    def _loop():
        try:
            for _ in range(count):
                conn, _addr = srv.accept()
                try:
                    with ctx.wrap_socket(conn, server_side=True) as tls:
                        tls.recv(1)
                except (ssl.SSLError, OSError):
                    pass
        except OSError:
            pass
        finally:
            srv.close()
    threading.Thread(target=_loop, daemon=True).start()
    return srv.getsockname()[1]


def test_the_identity_is_read_from_the_certificate_the_server_presents(tmp_path, monkeypatch):
    import ssl
    uri = f"spiffe://{PARTNER_TD}/service/pframe-nginx-teg"
    ca, cert, key = _tls_pair(tmp_path, uri)
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other_ca, _c, _k = _tls_pair(other_dir, uri)
    port = _serve_tls(cert, key, 4)   # three reads, then the handshake the other trust refuses
    monkeypatch.setattr(ti, "get_httpx_verify", lambda: ssl.create_default_context(cafile=ca))
    assert ti._teg_server_identity(f"https://localhost:{port}") == [uri]
    assert _run(ti._partner_teg_identity_refusal(f"https://localhost:{port}", PARTNER_TD)) is None
    assert f"of the trust domain {PARTNER_TD}" in _run(ti._partner_teg_identity_refusal(f"https://localhost:{port}", PEER_TD))
    # a server this frame's trust does not verify: no identity is read from it
    monkeypatch.setattr(ti, "get_httpx_verify", lambda: ssl.create_default_context(cafile=other_ca))
    with pytest.raises(ssl.SSLCertVerificationError):
        ti._teg_server_identity(f"https://localhost:{port}")
    with pytest.raises(ValueError):
        ti._teg_server_identity(f"http://localhost:{port}")


# ── a partner frame sharing a name with another frame ─────────────────────────────────────────────────────────────

def test_a_partner_sharing_a_frames_name_does_not_make_that_frame_a_partner():
    rows = [_partner(name="Asia"), _frame(name="ASIA")]
    assert not _run(ti._registry_is_partner(_Db(rows), "registry-asia", RX_PEER)), "the DID names the frame's domain"
    assert _run(ti._registry_is_partner(_Db(rows), "registry-asia", RX)), "the DID names the partner's domain"
    assert _run(ti._registry_is_partner(_Db(rows), "registry-asia", RX_LEGACY)), "a DID that names no issuer: refused"
    assert _run(ti._registry_is_partner(_Db(rows), "registry-asia")), "no DID: refused"
    stray = f"did:theprotocol:third.example.org:{SWAP}"
    assert _run(ti._registry_is_partner(_Db(rows), "registry-asia", stray)), "a third domain: refused"
    assert not _run(ti._registry_is_partner(_Db([_frame(name="ASIA")]), "registry-asia", RX_LEGACY))
    assert _run(ti._registry_is_partner(_Db([_partner(name="Asia")]), "registry-asia", RX_PEER))
    own_domain = [_partner(name="Asia"), _frame(name="asia", td=PARTNER_TD)]   # a plain row of the partner's own domain
    assert _run(ti._registry_is_partner(_Db(own_domain), "registry-asia", RX)), "the partner's domain stays the partner's"


def test_the_receivers_frame_is_picked_by_its_did_when_a_partner_shares_its_name():
    p, f = _partner(name="Asia"), _frame(name="ASIA")
    assert ti._rows_of_the_receivers_frame([p, f], RX_PEER) == [f]
    assert ti._rows_of_the_receivers_frame([p, f], RX) == [p]
    assert ti._rows_of_the_receivers_frame([p, f], RX_LEGACY) == [p, f], "no issuer: unchanged"
    assert ti._rows_of_the_receivers_frame([f, _frame(name="asia", td="asia2.example.org")], RX_PEER)[0] is f, \
        "no partner among them: unchanged"
    assert ti._rows_of_the_receivers_frame([p], RX_PEER) == [p]


@pytest.fixture
def past_checks(send, monkeypatch):
    """The send path run to the currency router, which answers a sentinel naming the row it was handed."""
    from agentvault_registry.routers import agent_locations
    seen = NS(peers=[])

    async def _ok(*_a, **_k):
        return None

    async def _ccy(db, target_peer=None, trust_domain=None):
        seen.peers.append(target_peer)
        raise HTTPException(status_code=418, detail="sentinel: past the partner checks")

    async def _topology(db):
        return [{"name": "asia"}]
    monkeypatch.setattr(flg, "assert_registry_not_quarantined", _ok)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _topology)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    send.home = ("teg-layer-asia", "registry-asia")
    seen.send = send
    return seen


def test_a_send_to_a_frame_whose_name_a_partner_shares_reaches_that_frame(past_checks):
    send = past_checks.send
    for held in (True, None):
        send.held = held
        past_checks.peers.clear()
        out, attempt = send.run(_Db([_partner(name="Asia"), _frame(name="ASIA")]), receiver=RX_PEER)
        assert isinstance(out, HTTPException) and out.status_code == 418, (held, out)
        assert [getattr(p, "trust_domain", None) for p in past_checks.peers] == [PEER_TD], "the receiver's own frame"
    # a DID that names no issuer cannot tell the two apart: refused, nothing moved
    out, attempt = send.run(_Db([_partner(name="Asia"), _frame(name="ASIA")]), receiver=RX_LEGACY)
    assert isinstance(out, HTTPException) and out.status_code == 403 and "(no funds moved)" in out.detail, out
    assert not attempt.dispatched


def test_with_no_partner_held_the_send_reads_and_refuses_nothing_more(past_checks, monkeypatch):
    send = past_checks.send
    asked = []

    async def _unreadable(*a, **k):
        asked.append(a)
        raise RuntimeError("database unreachable")
    monkeypatch.setattr(ti, "_partner_target", _unreadable)
    monkeypatch.setattr(ti, "_registry_is_partner", _unreadable)
    send.held = False
    out, _ = send.run(_Db([_frame(name="ASIA")]), receiver=RX_PEER)
    assert isinstance(out, HTTPException) and out.status_code == 418, out
    assert asked == [], "no partner question asked while no partner row is held"
    for held in (True, None):   # a partner row held, or the rows never read here: asked, and an unreadable read refuses
        send.held = held
        asked.clear()
        out, attempt = send.run(_Db([_frame(name="ASIA")]), receiver=RX_PEER)
        assert isinstance(out, HTTPException) and out.status_code == 503 and "(no funds moved)" in out.detail, (held, out)
        assert asked and not attempt.dispatched


def test_the_held_answer_comes_from_the_last_read_of_the_peer_rows(monkeypatch):
    from agentvault_registry.core import mtls_auth as ma
    for name, value in (("_PEER_TRUST_EVER_READ", False), ("_PEER_TRUST_READ_AT", 0.0), ("_PEER_TRUST_DOMAINS", frozenset()),
                        ("_PARTNER_TRUST_DOMAINS", frozenset()), ("_PARTNER_BINDING_DOMAINS", frozenset()),
                        ("_PEER_TRUST_LAST_ERROR", "")):
        monkeypatch.setattr(ma, name, value)
    monkeypatch.setattr(ma, "_LICENCE_STATE_BY_TD", {})
    monkeypatch.setattr(ma, "_PARTNER_CHECKED_AT", {})
    clock = iter(float(i * 1000) for i in range(1, 50))

    async def _fails():
        raise RuntimeError("database unreachable")

    def _rows(*rows):
        async def _fetch():
            return [tuple(r) for r in rows]
        return _fetch
    frame = ("frame", "ACTIVE", PEER_TD, "licensed", None)
    gone = ("partner", "INACTIVE", PARTNER_TD, "revoked", None)
    assert ma.partner_rows_held() is None, "never read"
    _run(ma.refresh_peer_trust_domains(fetch=_fails, now=lambda: next(clock)))
    assert ma.partner_rows_held() is None, "a read that failed is no answer"
    _run(ma.refresh_peer_trust_domains(fetch=_rows(frame), now=lambda: next(clock)))
    assert ma.partner_rows_held() is False
    _run(ma.refresh_peer_trust_domains(fetch=_rows(frame, gone), now=lambda: next(clock)))
    assert ma.partner_rows_held() is True, "a partner row in any status"
    _run(ma.refresh_peer_trust_domains(fetch=_fails, now=lambda: next(clock)))
    assert ma.partner_rows_held() is True, "a failed read keeps the last answer"

    calls = []

    async def _refresh(**_k):
        calls.append(1)
        raise RuntimeError("never raised by the real one, still not let through")
    monkeypatch.setattr(ma, "refresh_peer_trust_domains", _refresh)
    assert _run(REAL_PARTNER_ROWS_HELD()) is True and calls == [1]


# ── a held swap into a partner frame keeps its stamp ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("script, stage", [
    ({"fx_swap_lock": ("unknown", "TEG timeout")}, "lock"),
    ({"fx_swap_lock": ("moved", ""), "fx_swap_credit": ("unknown", "TEG timeout")}, "credit"),
    ({"fx_swap_lock": ("moved", ""), "fx_swap_credit": ("refused", "TEG 404"), "fx_swap_refund": ("unknown", "x")}, "refund"),
])
def test_a_held_swap_into_a_partner_frame_keeps_its_stamp_and_no_other_does(booth, script, stage):
    out = booth.run(script, peer=_partner(), leg=dict(STAMP), mode="fixed")
    assert isinstance(out, HTTPException), out
    (kw,), = [booth.dead]
    assert kw["swap_stage"] == stage and kw["cross_root"] == STAMP, kw
    booth.dead.clear()
    out = booth.run(script, peer=_frame(name="pframe", td=PARTNER_TD, ccy="BCU"), mode="fixed")
    (kw,), = [booth.dead]
    assert kw["swap_stage"] == stage and kw.get("cross_root") is None, kw


class _SqlDb:
    def __init__(self):
        self.sql, self.params = [], []

    async def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        self.params.append(dict(params or {}))
        return NS(first=lambda: ("id-1",))

    async def commit(self):
        return None

    async def rollback(self):
        return None


def test_the_dead_letter_names_the_stamp_only_when_given():
    import json as _json
    base = dict(route_id=SWAP, origin_did=SENDER.did, amount=Decimal("20"), currency="ECU", parked_at_did="@fx_reserve",
                phase="swap_unknown", swap_stage="credit", dest_teg_id="teg-layer-pframe", dest_registry_id="registry-pframe")
    db = _SqlDb()
    _run(ti._record_fx_dead_letter(db, **base, cross_root=dict(STAMP)))
    (sql,), (params,) = db.sql, db.params
    assert "dest_registry_id, cross_root)" in sql and ":drid, CAST(:cross_root AS JSONB))" in sql, sql
    assert _json.loads(params["cross_root"]) == STAMP
    db = _SqlDb()
    _run(ti._record_fx_dead_letter(db, **base))
    (sql,), (params,) = db.sql, db.params
    assert "cross_root" not in sql and "cross_root" not in params, "without a stamp, the statement as before"


def test_with_no_partner_held_a_route_step_reads_nothing_more(route, held, monkeypatch):
    asked = []

    async def _unreadable(*a, **k):
        asked.append(a)
        raise RuntimeError("database unreachable")
    monkeypatch.setattr(ti, "_partner_target", _unreadable)
    route.home, route.rows = ("teg-layer-asia", "registry-asia"), {"registry-asia": _frame(ccy="ECU")}
    held.value = False
    out = _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_PEER))
    assert out.get("refusal") != "partner" and asked == [], (out, asked)
    route.home, route.rows = ("teg-layer-pframe", "registry-pframe"), {"registry-pframe": _partner()}
    out = _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_LEGACY))
    assert out["refusal"] == "partner" and asked == [], "a partner row the route resolved to is still refused"
    held.value = None   # never read here: the step asks, and an unreadable read is not let through
    route.home, route.rows = ("teg-layer-asia", "registry-asia"), {"registry-asia": _frame(ccy="ECU")}
    with pytest.raises(RuntimeError):
        _run(ti._fx_route_hop_plan(route.db(), final_receiver_did=RX_PEER))
    assert asked


def test_a_partner_frame_whose_registry_name_another_frame_carries_is_paid_no_swap(partner_send):
    for other in (_frame(name="pframe"), _frame(name="Registry-PFrame", status="INACTIVE"), _frame(name="pframe", td=None)):
        out, attempt = partner_send.run(_sender_rows() + [other])
        assert isinstance(out, HTTPException) and out.status_code == 409, (other, out)
        assert "is also a row of" in out.detail and "(no funds moved)" in out.detail, out.detail
        assert partner_send.swaps == [] and partner_send.quarantine == [] and not attempt.dispatched
    out, attempt = partner_send.run(_sender_rows() + [_frame(name="asia")])
    assert out == "swapped" and attempt.dispatched, "control: another frame under its own name"


def test_a_partner_frame_held_in_quarantine_by_its_trust_domain_is_refused(partner_send):
    partner_send.td_state = ("pframe-op", "quarantined")
    out, attempt = partner_send.run(_sender_rows())
    assert isinstance(out, HTTPException) and out.status_code == 403, out
    assert "registry pframe-op is quarantined" in out.detail and "(no funds moved)" in out.detail
    assert ("td", PARTNER_TD) in partner_send.quarantine and partner_send.swaps == [] and not attempt.dispatched
    partner_send.td_state = RuntimeError("database unreachable")
    out, attempt = partner_send.run(_sender_rows())
    assert isinstance(out, HTTPException) and out.status_code == 503 and "(no funds moved)" in out.detail, out
    assert partner_send.swaps == [] and not attempt.dispatched
    partner_send.td_state = None
    assert partner_send.run(_sender_rows())[0] == "swapped"
