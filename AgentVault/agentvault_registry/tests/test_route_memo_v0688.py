"""F8: the deposit reference rides to a route's last leg.

A passport buy from another registry is funded by its buyer's own send, whose message is `agdep:<order id>`. Between registries that send
travels as an FX route (`fxroute:<route>:<leg>` memos, one per leg), and the route's last leg used to carry its own name only, so the venue
that holds the order could not find the payment by its reference. Now the egress legs name the reference after their own name
(`fxroute:<route>:egress agdep:<order>`), and only for that exact form (`agdep:` and a 36 character id): any other message leaves every leg
exactly as it was.

  helpers      deposit_reference and route_leg_memo: the strict form, the legs' texts with and without it, the longest text against every column
  hop engine   the local egress (the body's message, the key unchanged) and the two-phase egress carry it; a hop whose outcome is not known
               parks the reference with the route; any other memo changes nothing
  keeper       the egress the keeper asks again, a recovery the far keeper delivers and the parked listing send the same text under the same key
  readers      every reader of an `fxroute:` memo, each still right with the suffix (the list is in the hand-in)

The migration and the recorder's SQL on a real Postgres: tests/test_route_memo_v0688_db.py.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from tests._doubles import letters_at_their_turn
from tests._doubles import no_open_transfers
from agentvault_registry.services import forensic_outflow, forensic_verdict, transfer_records
from tests.test_fx_remote_recovery import FakeDb, FakeRedis, ROW, _wire
from tests.test_fx_unknown_outcomes import ROUTER, RID, _drive, _row

SRC = pathlib.Path(ti.__file__).resolve().parents[1]
ORDER = "3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f01"
REF = f"agdep:{ORDER}"
RECEIVER = "did:theprotocol:trader-1"
OTHER_MEMOS = ["", "hello", "agdep:", f"agdep:{ORDER[:-1]}", f"agdep:{ORDER}0", f"agdep:{ORDER} and more", f"x agdep:{ORDER}", f"AGDEP:{ORDER}",
               "agdep:" + "z" * 36, f"fxroute:{RID}:ingress", f"agdep:{ORDER}\n", "AGORA repatriation (refund) ref r1"]


# ── the helpers ─────────────────────────────────────────────────────────────────────────────────

def test_only_the_exact_form_is_a_reference():
    assert ti.deposit_reference(REF) == REF
    assert ti.deposit_reference(f"  {REF}  ") == "" and ti.deposit_reference(f"{REF}\n") == ""     # exactly the form: a blank around it is another text
    assert ti.deposit_reference(f"agdep:{ORDER.upper()}") == f"agdep:{ORDER.upper()}"
    for memo in OTHER_MEMOS:
        assert ti.deposit_reference(memo) == "", memo
    assert ti.deposit_reference(None) == ""


def test_a_leg_names_the_reference_after_its_own_name_and_any_other_memo_leaves_it_as_it_was():
    assert ti.route_leg_memo(RID, "egress", REF) == f"fxroute:{RID}:egress {REF}"
    assert ti.route_leg_memo(RID, "egress-local", REF) == f"fxroute:{RID}:egress-local {REF}"
    assert ti.route_leg_memo(RID, "recovery", REF) == f"fxroute:{RID}:recovery {REF}"
    for memo in OTHER_MEMOS:
        for leg in ("egress", "egress-local", "recovery"):
            assert ti.route_leg_memo(RID, leg, memo) == f"fxroute:{RID}:{leg}", (leg, memo)
    assert ti.route_leg_memo(RID, "egress") == f"fxroute:{RID}:egress"


def test_the_longest_text_fits_every_column_it_is_written_to():
    from agentvault_registry import models
    longest_route = "r" * 64                                                 # the widest route id any table holds (fx_route_hop_claims.route_id)
    for rid in (RID, longest_route):
        for leg in ("egress", "egress-local", "recovery"):
            text = ti.route_leg_memo(rid, leg, "agdep:" + "f" * 36)
            assert text.endswith("agdep:" + "f" * 36), "the reference is never cut"
            assert len(text) <= 128
            assert len(text) <= 256, "the TEG's attached message"
            assert len(text) <= 500, "the cross transfer's memo (coordination_store cuts at 500)"
    assert len("agdep:" + "f" * 36) <= models.FxRouteDeadLetter.__table__.c.memo.type.length, "the dead letter keeps the whole reference"
    assert len(ti.route_leg_memo(RID, "egress-local", "agdep:" + "f" * 36)) == 100


# ── the hop engine ──────────────────────────────────────────────────────────────────────────────

class _HopDB:
    def __init__(self, router_did, local_receiver=None):
        self.router_did, self.local_receiver = router_did, local_receiver

    async def execute(self, stmt, params=None):
        did = next(iter(stmt.compile().params.values()), None)
        if did == self.router_did:
            return SimpleNamespace(scalar_one_or_none=lambda: SimpleNamespace(id=9, did=did))
        if self.local_receiver and did == self.local_receiver:
            return SimpleNamespace(scalar_one_or_none=lambda: SimpleNamespace(id=10, did=did))
        return SimpleNamespace(scalar_one_or_none=lambda: None)


class _Resp:
    def __init__(self, status_code, body=None):
        self.status_code, self._body, self.text = status_code, body, ""
        self.headers = {}

    def json(self):
        return self._body


def _hop(monkeypatch, memo, *, local=True, egress=200, rtid=None):
    """The real hop's terminal branch on a reserve frame, the memo the route was asked to carry being `memo`. The receiver lives here
    (`local`) or at a frame `rtid`. Returns what it wrote: the TEG posts (key, body), the two-phase legs, the held rows."""
    no_open_transfers(monkeypatch)      # 91-SR: the legs' rows (tests/test_route_rows_91sr_db.py proves them)
    router = ROUTER
    monkeypatch.setenv("FX_ROUTER_DID", router)
    monkeypatch.setenv("FRAME_CURRENCY", "SBXA")
    monkeypatch.setenv("FX_LEG_RESOLVE_DELAYS", "0,0,0")
    run = SimpleNamespace(posts=[], legs=[], held=[], answer=None)

    async def _resolve(db, did):
        return (rtid, "sbx-beta") if rtid else (None, None)

    async def _peer(db, rid):
        return SimpleNamespace(base_url="https://sbx-beta.example", trust_domain="sbxbeta")

    async def _ccy(*a, **k):
        return "SBXA"

    async def _token(*a, **k):
        return "Bearer t"

    async def _none(*a, **k):
        return None

    async def _refund(*a, **k):
        return True

    async def _dl(db, **kw):
        run.held.append(kw)

    async def _two_pc(db, **kw):
        run.legs.append(kw)
        return True, None, kw["amount"], "tx-2pc"

    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_partner_route_refusal", _none)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_fx_route_refund_to_origin", _refund)
    monkeypatch.setattr(ti, "_record_fx_delivery", _none)
    monkeypatch.setattr(ti, "_record_fx_dead_letter", _dl)
    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _two_pc)

    class _C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            run.posts.append(((headers or {}).get("Idempotency-Key"), dict(json or {})))
            if isinstance(egress, BaseException):
                raise egress
            return _Resp(egress, {"transaction_id": "tx-egress"} if egress == 200 else {"detail": f"TEG {egress}"})
    monkeypatch.setattr(ti.httpx, "AsyncClient", _C)
    db = _HopDB(router, RECEIVER if local else None)
    try:
        run.answer = asyncio.run(ti._fx_route_hop_execute_inner(
            db, route_id=RID, final_receiver_did=RECEIVER, amount="1.99", hop_budget=4,
            origin_did="did:theprotocol:agora-gateway-sbxalphaop-sbxa", origin_frame="sbxalphaop", memo=memo, post_conversion=False))
    except HTTPException as e:
        run.answer = e
    return run


def test_the_local_egress_carries_the_reference_under_the_same_key(monkeypatch):
    run = _hop(monkeypatch, REF)
    assert run.answer["status"] == "settled", run.answer
    [(key, body)] = run.posts
    assert key == f"fxroute:{RID}:egress-local"                              # the key is the route's own, never the reference
    assert body["message"] == f"fxroute:{RID}:egress-local {REF}"
    assert body["receiver_agent_id"] == RECEIVER and body["amount"] == "1.99"


@pytest.mark.parametrize("memo", OTHER_MEMOS)
def test_any_other_memo_leaves_the_local_egress_as_it_was(monkeypatch, memo):
    run = _hop(monkeypatch, memo)
    [(key, body)] = run.posts
    assert key == f"fxroute:{RID}:egress-local" and body["message"] == f"fxroute:{RID}:egress-local", memo


def test_the_two_phase_egress_carries_the_reference(monkeypatch):
    run = _hop(monkeypatch, REF, local=False, rtid="teg-sbx-beta")
    assert run.answer["status"] == "settled", run.answer
    [leg] = run.legs
    assert leg["memo"] == f"fxroute:{RID}:egress {REF}"
    assert leg["receiver_did"] == RECEIVER and leg["target_teg_id"] == "teg-sbx-beta"


@pytest.mark.parametrize("memo", OTHER_MEMOS)
def test_any_other_memo_leaves_the_two_phase_egress_as_it_was(monkeypatch, memo):
    [leg] = _hop(monkeypatch, memo, local=False, rtid="teg-sbx-beta").legs
    assert leg["memo"] == f"fxroute:{RID}:egress", memo


def test_a_local_egress_whose_outcome_is_not_known_parks_the_reference_with_the_route(monkeypatch):
    run = _hop(monkeypatch, REF, egress=httpx.ReadTimeout("15 s"))
    [held] = run.held
    assert held["phase"] == "egress_unknown" and held["route_id"] == RID and held["memo"] == REF


@pytest.mark.parametrize("memo", OTHER_MEMOS)
def test_a_route_that_carried_no_reference_parks_none(monkeypatch, memo):
    [held] = _hop(monkeypatch, memo, egress=httpx.ReadTimeout("15 s")).held
    assert not held["memo"], memo


def test_every_parking_a_keeper_delivers_later_keeps_the_reference():
    """The two kinds of row a keeper pays from, `egress_unknown` (this frame's keeper) and `post_conversion_remote` (the far frame's), are
    written with the route's reference wherever the route engine writes them."""
    tree = ast.parse((SRC / "routers" / "teg_integration.py").read_text())
    seen = {"egress_unknown": 0, "post_conversion_remote": 0}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_record_fx_dead_letter":
            kw = {k.arg: k.value for k in node.keywords}
            phase = kw.get("phase")
            if isinstance(phase, ast.Constant) and phase.value in seen:
                assert "memo" in kw, f"line {node.lineno}: a {phase.value} row is written without the route's reference"
                seen[phase.value] += 1
    assert seen["egress_unknown"] >= 1 and seen["post_conversion_remote"] >= 2, seen


# ── the keeper ──────────────────────────────────────────────────────────────────────────────────

def _the_body_of_an_egress_the_keeper_asks_again(monkeypatch, row_memo):
    """The keeper's second ask for an egress the hop could not learn the outcome of, with the REAL local egress under it: the TEG post."""
    from agentvault_registry.background_tasks import fx_router_keeper as fk
    posts = []

    async def _token(*a, **k):
        return "Bearer t"

    async def _none(*a, **k):
        return None

    class _C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            posts.append(((headers or {}).get("Idempotency-Key"), dict(json or {})))
            return _Resp(200, {"transaction_id": "tx-egress"})
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "_record_fx_delivery", _none)
    monkeypatch.setattr(ti.httpx, "AsyncClient", _C)
    letters_at_their_turn(monkeypatch, None)      # 91-SR: the ledger holds nothing under the move, so it is sent again
    dl = _row()
    dl.memo = row_memo
    asyncio.run(fk.FxRouterKeeper()._finish_unknown_egress(SimpleNamespace(), dl, SimpleNamespace(id=9), ROUTER, 8))
    return posts, dl


def test_the_keeper_asks_the_egress_again_with_the_very_body_the_hop_sent(monkeypatch):
    """The TEG hashes the body with the key: a second ask under the same key must be the same request, or it is refused as a different one."""
    hop = _hop(monkeypatch, REF, egress=httpx.ReadTimeout("15 s"))
    first = hop.posts[0]
    [held] = hop.held
    again, dl = _the_body_of_an_egress_the_keeper_asks_again(monkeypatch, held["memo"])
    assert dl.status == "delivered"
    assert again[0][0] == first[0] == f"fxroute:{RID}:egress-local"
    assert again[0][1]["message"] == first[1]["message"] == f"fxroute:{RID}:egress-local {REF}"
    assert again[0][1]["receiver_agent_id"] == first[1]["receiver_agent_id"]


def test_a_row_written_before_this_has_no_reference_and_is_asked_as_it_always_was(monkeypatch):
    posts, dl = _the_body_of_an_egress_the_keeper_asks_again(monkeypatch, None)
    assert dl.status == "delivered" and posts[0][1]["message"] == f"fxroute:{RID}:egress-local"


def test_a_stored_text_that_is_not_a_reference_is_not_sent_as_one(monkeypatch):
    posts, _dl = _the_body_of_an_egress_the_keeper_asks_again(monkeypatch, "anything but a reference")
    assert posts[0][1]["message"] == f"fxroute:{RID}:egress-local"


def _deliver(monkeypatch, *, local, memo):
    """The keeper's re-delivery of a route the far frame parked here, to a receiver living here (`local`) or at another frame."""
    from agentvault_registry.background_tasks import fx_router_keeper as fk
    seen = SimpleNamespace(egress=[], legs=[])

    async def _egress(db, router_agent, router_did, receiver_did, amount, route_id, memo="", listed=None):
        seen.egress.append((receiver_did, amount, route_id, memo))
        return True, None, amount, "tx-local"

    async def _two_pc(db, **kw):
        seen.legs.append(kw)
        return True, None, kw["amount"], "tx-2pc"

    async def _resolve(db, did):
        return (None, None) if local else ("teg-sbx-beta", "sbx-beta")

    async def _peer(db, rid):
        return SimpleNamespace(trust_domain="sbxbeta")
    monkeypatch.setattr(ti, "_fx_route_local_egress", _egress)
    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _two_pc)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    out = asyncio.run(fk.FxRouterKeeper()._deliver_one(
        _DeliverDB(local), SimpleNamespace(id=9), ROUTER, RID, RECEIVER, "1.990000", memo))
    return out, seen


class _DeliverDB:
    def __init__(self, local):
        self.local = local

    async def execute(self, stmt, params=None):
        return SimpleNamespace(scalar_one_or_none=lambda: SimpleNamespace(id=10, did=RECEIVER) if self.local else None)


def test_the_far_keepers_recovery_carries_the_reference_it_was_handed(monkeypatch):
    _out, seen = _deliver(monkeypatch, local=False, memo=REF)
    [leg] = seen.legs
    assert leg["memo"] == f"fxroute:{RID}:recovery {REF}"


def test_the_far_keepers_recovery_without_one_is_the_stable_memo_it_always_was(monkeypatch):
    for memo in ("", None, "free text", f"agdep:{ORDER[:-1]}"):
        _out, seen = _deliver(monkeypatch, local=False, memo=memo or "")
        assert seen.legs[0]["memo"] == f"fxroute:{RID}:recovery", memo


def test_a_re_delivery_here_hands_the_reference_to_the_local_egress(monkeypatch):
    _out, seen = _deliver(monkeypatch, local=True, memo=REF)
    assert seen.egress == [(RECEIVER, "1.990000", RID, REF)]


@pytest.fixture
def keeper(monkeypatch):
    monkeypatch.setenv("FX_REMOTE_RECOVERY_MODE", "keeper")
    monkeypatch.setenv("FX_ROUTER_DID", "did:theprotocol:router-local")
    monkeypatch.setenv("FX_ENABLED", "true")
    from agentvault_registry.background_tasks import fx_router_keeper as krp
    return krp.FxRouterKeeper()


@pytest.mark.asyncio
@pytest.mark.parametrize("peers_memo,handed", [(REF, REF), (None, ""), ("", ""), ("free text", ""), (f"agdep:{ORDER[:-1]}", ""),
                                               (REF + " " + REF, "")])
async def test_the_far_keeper_takes_the_reference_from_the_peers_row_only_in_its_exact_form(monkeypatch, keeper, peers_memo, handed):
    from agentvault_registry.background_tasks import fx_router_keeper as krp
    row = {**ROW}
    if peers_memo is not None:
        row["memo"] = peers_memo
    _wire(monkeypatch, keeper, rows=[row], redis=FakeRedis())
    got = []

    async def _deliver_one(self, db, router_agent, router_did, rid, receiver, amount, memo="", origin=""):
        got.append(memo)
        return True, None, amount, "tx-x"
    monkeypatch.setattr(krp.FxRouterKeeper, "_deliver_one", _deliver_one, raising=False)
    stats = await keeper._process_remote_parked(FakeDb(), None)
    assert stats["recovered"] == 1 and got == [handed], (stats, got)


# ── the readers of an `fxroute:` memo, each still right with the suffix ──────────────────────────
#  1 services/forensic_outflow.py   _ROUTE_MEMO.search  (names the route and the leg of a payment's memo)
#  2 services/forensic_verdict.py   refund_memo         (the refund leg's exact memo: refund legs never carry a reference)
#  3 services/transfer_records.py   _names              (a route's own note: "does not say what the route carried")
#  4 api_tests/federation_suite     _MEMO_LEG           (the nightly's reading of every route leg)
#  5 routers/teg_integration.py     _fx_hop_ingress_credit (the ingress leg's exact memo: the ingress never carries a reference)
#  6 background_tasks/fx_router_keeper.py                (the egress key, the fees and refund legs: built, never parsed)
#  7 the console (grammar.ts correlationKeyFor)          (builds `fxroute:<route>` from the envelope's route_id: never reads a memo)

@pytest.mark.parametrize("leg", ["egress", "egress-local"])
def test_reader_1_the_outflow_still_finds_the_route_and_its_leg(leg):
    m = forensic_outflow._ROUTE_MEMO.search(f"fxroute:{RID}:{leg} {REF}")
    assert m and m.group(1) == RID and m.group(2) == "egress"
    assert forensic_outflow._ROUTE_MEMO.search(f"fxroute:{RID}:ingress").group(2) == "ingress"


def test_reader_2_the_refund_leg_is_exactly_what_the_verdict_reads(monkeypatch):
    assert forensic_verdict.refund_memo(RID) == f"fxroute:{RID}:refund"
    row = _row("pre_conversion")
    row.memo = REF                                                           # a row that carries a reference is refunded as any other
    _out, seen, _db = _drive(monkeypatch, row, (True, None, "1.990000", "tx-egress"))
    assert [kw["memo"] for kw in seen.refunds] == [f"fxroute:{RID}:dead-letter-refund"], "a refund leg carries no reference"


def test_reader_3_a_routes_own_note_still_says_nothing_of_what_it_carried():
    note = f"AGORA passport deposit; memo fxroute:{RID}:egress {REF}"
    assert transfer_records._names(note, REF) is None
    assert transfer_records._names(note, None) is None
    assert transfer_records._names("sent; memo hello", "hello") is True and transfer_records._names("sent; memo hello", "other") is False


def test_reader_4_the_federation_suite_reads_the_leg_not_the_reference():
    from agentvault_registry.api_tests.federation_suite.tests.test_fx_route_refund_truthfulness import _MEMO_LEG
    for leg in ("egress", "egress-local", "recovery"):
        m = _MEMO_LEG.search(f"fxroute:{RID}:{leg} {REF}")
        assert m and m.group(1) == RID and m.group(2) == leg, leg
    assert _MEMO_LEG.search(f"fxroute:{RID}:refund").group(2) == "refund"


def test_reader_5_the_ingress_leg_is_never_given_a_reference(monkeypatch):
    """The origin sends the ingress under `fxroute:<route>:ingress` whatever the payment's message was, and the hop's gate reads that exact text."""
    seen = SimpleNamespace(legs=[], bodies=[])

    async def _peer(db, rid):
        return SimpleNamespace(base_url="https://sbx-alpha.example")

    async def _two_pc(db, **kw):
        seen.legs.append(kw)
        return (True, None, "1.990000", "tx-ingress")

    async def _delegate(url, body):
        seen.bodies.append(body)
        return {"status": "settled", "credited_amount": "1.99"}

    async def _resolve(db, did):
        return ("teg-sbx-beta", "sbx-beta")

    async def _ccy(db, target_peer=None, trust_domain=None):
        return "SBXB"

    async def _fee_back(*a, **k):
        return "tx-fee-back"
    monkeypatch.setenv("FX_ROUTE_GATEWAY_REGISTRY_ID", "sbx-alpha")
    monkeypatch.setenv("FX_ROUTE_GATEWAY_ROUTER_DID", "did:theprotocol:fx-router-sbxa")
    monkeypatch.setenv("FRAME_CURRENCY", "SBXA")
    monkeypatch.setattr(ti, "_fx_route_fee_back", _fee_back)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _two_pc)
    monkeypatch.setattr(ti, "_fx_route_delegate", _delegate)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _ccy)
    monkeypatch.setattr(ti, "_emit_fx_route_event", lambda *a, **k: None)
    agent = SimpleNamespace(did="did:theprotocol:agora-gateway-sbxalphaop-sbxa", spiffe_id="", mtls_enabled=False)
    req = ti.CrossRegistryTransferRequest(receiver_did="did:theprotocol:sandbox-b.theprotocol.cloud:2c4395ad-4def-45fa-b379-cee1548af6db",
                                          amount="2.0", message=REF)
    try:
        asyncio.run(ti._fx_route_origin(None, agent, req))
    except HTTPException:
        pass
    [leg] = seen.legs
    assert re.fullmatch(r"fxroute:[0-9a-f-]{36}:ingress", leg["memo"]), leg["memo"]
    assert seen.bodies and seen.bodies[0]["memo"] == REF, "the hop is told what the route carries in its body, and the legs name it"


def test_reader_6_the_keepers_other_legs_are_built_never_parsed():
    """The keeper reads no memo: it builds `fxroute:<route>:<leg>` for the fees and refund legs and the egress key. None of the three is
    given the helper, so none gains a suffix."""
    tree = ast.parse((SRC / "background_tasks" / "fx_router_keeper.py").read_text())
    used = [n.args[1].value for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "route_leg_memo" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant)]
    assert used == ["recovery"], used
    src = (SRC / "routers" / "teg_integration.py").read_text()
    assert sorted(re.findall(r'route_leg_memo\(route_id, "([a-z-]+)"', src)) == ["egress", "egress-local"], "only the two egress legs name it"


def test_reader_7_the_console_reads_the_route_from_the_envelope_not_the_memo():
    grammar = next((p for p in SRC.glob("static/new_registry_frontend/src/services/bridge/grammar.ts")), None)
    assert grammar is not None
    text = grammar.read_text()
    assert "route_id" in text and not re.search(r"memo\s*\.\s*(match|split|startsWith|includes)", text)
