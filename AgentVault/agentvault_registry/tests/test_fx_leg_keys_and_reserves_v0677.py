"""V0677 77-S1 (the seam, part 1): an FX swap's legs are found by their keys, and FxSwapSettled names its reserves.

1. services/fx_leg_keys.leg_key derives a leg's fx/move idempotency key from the swap id exactly as the booth
   (routers/teg_integration._fx_cross_currency_swap) does. The TEG stamps that key as the balance journal's entry_ref, so
   each leg's LedgerBalanceChanged carries it as `ref`, and whoever holds the swap id finds each leg on each frame's own
   ledger. The booth keeps its own derivation (money-path idempotency keys); this test reads the booth's SOURCE and fails
   the day the two differ. Controls inside the test: a doctored copy of the booth's source (another namespace, another
   leg name, a missing leg) is reported as a difference, so the comparison can fail.
2. FxSwapSettled carries source_reserve and dest_reserve when the pool priced the swap (the booth read both reserves);
   a fixed-rate swap read no reserve and carries neither; the two keys are additive and the event's key is unchanged.

RED before the change: services/fx_leg_keys does not exist; FxSwapSettled has no reserves.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import pathlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from tests._doubles import no_open_transfers


@pytest.fixture(autouse=True)
def _no_list_of_sends(monkeypatch):
    """91-SI: an exchange writes its row before its first leg. This rig has no database behind that list; the list and what ends a row are
    proven on a real one in tests/test_exchange_row_91si_db.py."""
    no_open_transfers(monkeypatch)


SWAP = "3f2b8c1d-6e4a-4b7f-9c2d-1a0e5f7b9c3d"
SRC_TD, DST_TD = "eu.theprotocol.cloud", "asia.theprotocol.cloud"
RECEIVER = "did:theprotocol:asia-receiver"


# ── 1. leg_key is the booth's own derivation ────────────────────────────────────────────────────────────────────────

def _booth_derivations(source: str) -> dict:
    """{leg: (namespace attribute, f-string template)} for every `str(uuid.uuid5(uuid.<NS>, f"..."))` the booth function
    assigns. A template is the f-string with each placeholder written {name}."""
    tree = ast.parse(source)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_fx_cross_currency_swap")
    out = {}
    for node in ast.walk(fn):
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)):
            continue
        outer = node.value
        if not (isinstance(outer.func, ast.Name) and outer.func.id == "str" and len(outer.args) == 1
                and isinstance(outer.args[0], ast.Call)):
            continue
        inner = outer.args[0]
        if not (isinstance(inner.func, ast.Attribute) and inner.func.attr == "uuid5" and len(inner.args) == 2):
            continue
        ns, fstr = inner.args
        if not (isinstance(ns, ast.Attribute) and isinstance(fstr, ast.JoinedStr)):
            continue
        template = "".join(p.value if isinstance(p, ast.Constant) else "{" + ast.unparse(p.value) + "}" for p in fstr.values)
        out[template.rsplit(":", 1)[-1]] = (ns.attr, template)
    return out


def _differences(source: str) -> list:
    """Every way leg_key and the booth's derivation in `source` disagree ([] when they are the same rule)."""
    from agentvault_registry.services import fx_leg_keys as flk
    found = _booth_derivations(source)
    bad = []
    if set(found) != set(flk.LEGS):
        bad.append(f"the booth derives legs {sorted(found)}, leg_key documents {sorted(flk.LEGS)}")
    for leg, (ns, template) in found.items():
        if template != "fx:{swap_id}:" + leg:
            bad.append(f"{leg}: the booth's template is {template!r}")
            continue
        theirs = str(uuid.uuid5(getattr(uuid, ns), template.replace("{swap_id}", SWAP)))
        if theirs != flk.leg_key(SWAP, leg):
            bad.append(f"{leg}: the booth's key ({ns}) is not leg_key's")
    return bad


BOOTH_SOURCE = pathlib.Path(inspect.getsourcefile(ti)).read_text(encoding="utf-8")


def test_leg_key_is_the_booth_s_own_derivation_for_every_leg():
    found = _booth_derivations(BOOTH_SOURCE)
    assert len(found) == 4, f"the walk read {found}: not the booth as it is"
    assert _differences(BOOTH_SOURCE) == []


@pytest.mark.parametrize("old,new", [
    ('uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:leg2-credit")', 'uuid.uuid5(uuid.NAMESPACE_DNS, f"fx:{swap_id}:leg2-credit")'),
    ('f"fx:{swap_id}:leg2-fee"', 'f"fx:{swap_id}:leg2-fees"'),
    ('f"fx:{swap_id}:leg1-lock"', 'f"fx2:{swap_id}:leg1-lock"'),
    ('    refund_key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:refund"))\n', '    refund_key = "kept-elsewhere"\n'),
])
def test_control_a_booth_that_derived_otherwise_is_reported(old, new):
    assert BOOTH_SOURCE.count(old) == 1, f"the control's anchor is not in the booth: {old!r}"
    assert _differences(BOOTH_SOURCE.replace(old, new)), "the comparison could not fail"


def test_leg_key_answers_the_same_key_as_a_plain_uuid5():
    from agentvault_registry.services import fx_leg_keys as flk
    assert flk.leg_key(SWAP, "leg2-credit") == str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{SWAP}:leg2-credit"))
    assert flk.LEGS == ("leg1-lock", "leg2-credit", "leg2-fee", "refund")
    assert all(leg in (flk.__doc__ or "") for leg in flk.LEGS), "the module's docstring names every leg"


# ── 2. FxSwapSettled names the reserves its rate was priced from ────────────────────────────────────────────────────

class _Resp:
    def __init__(self, body):
        self._b = body
        self.status_code = 200

    def json(self):
        return self._b


@pytest.fixture
def booth(monkeypatch):
    """The real booth with its legs answered by a script: {reason: (status, why)}; it returns (answer, seen)."""
    from agentvault_registry.services import federation_license_gate as flg
    seen = SimpleNamespace(legs=[], keys={}, events=[], dead=[])

    async def _nobody(db, registry_id):
        return None

    async def _base(*a, **k):
        return "https://dest-teg.example:8443"

    async def _pct(*a, **k):
        return None

    async def _dl(db, **kw):
        seen.dead.append(kw)

    def _event(event_type, **kw):
        seen.events.append((event_type, kw))

    async def _fee(teg_base, admin_key, **move):
        seen.keys[move["reason"]] = move["idem_key"]
        return SimpleNamespace(status_code=200)
    monkeypatch.setattr(flg, "quarantined_registry", _nobody, raising=False)
    monkeypatch.setenv("FX_ENABLED", "true")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", SRC_TD)
    monkeypatch.setattr(ti, "_fx_rate", lambda a, b: Decimal("0.5"))
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _pct)
    monkeypatch.setattr(ti, "_record_fx_dead_letter", _dl)
    monkeypatch.setattr(ti, "_emit_fx_event", _event)
    monkeypatch.setattr(ti, "_fx_teg_move", _fee)

    def run(script, *, mode="fixed", reserves=None):
        monkeypatch.setenv("FX_RATE_MODE", mode)
        if reserves is not None:
            async def _read(base, key):
                return reserves["dest"] if "dest-teg" in base else reserves["local"]

            async def _nothing(*a, **k):
                return None
            monkeypatch.setattr(ti, "_fx_read_reserve", _read)
            monkeypatch.setattr(ti, "_fx_breaker_check_and_update", _nothing)
            monkeypatch.setattr(ti, "_fx_enforce_caps", lambda *a, **k: None)

        async def _leg(teg_base, admin_key, **move):
            seen.legs.append(move["reason"])
            seen.keys[move["reason"]] = move["idem_key"]
            st, why = script[move["reason"]]
            return st, (_Resp({"transaction_id": f"tx-{move['reason']}"}) if st == "moved" else None), why
        monkeypatch.setattr(ti, "_fx_move_until_known", _leg)
        req = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount="20")
        agent = SimpleNamespace(did="did:theprotocol:eu-sender")
        try:
            out = asyncio.run(ti._fx_cross_currency_swap(
                xfer_req=req, current_agent=agent, sender_did=agent.did, target_teg_id="asia-teg",
                target_registry_id="asia-registry", target_peer=SimpleNamespace(trust_domain=DST_TD),
                source_currency="ECU", dest_currency="ACU", db=None))
        except HTTPException as e:
            out = e
        return out, seen
    return run


MOVED = {"fx_swap_lock": ("moved", ""), "fx_swap_credit": ("moved", "")}


def test_a_pool_priced_swap_records_both_reserves_it_read(booth):
    out, seen = booth(MOVED, mode="pool", reserves={"local": Decimal("1000"), "dest": Decimal("500")})
    assert getattr(out, "status", None) == "completed", out
    (etype, kw), = seen.events
    assert etype == "FxSwapSettled" and kw["reserves"] == {"source_reserve": "1000", "dest_reserve": "500"}, kw


def test_a_fixed_rate_swap_read_no_reserve_and_records_none(booth):
    out, seen = booth(MOVED, mode="fixed")
    assert getattr(out, "status", None) == "completed", out
    (etype, kw), = seen.events
    assert etype == "FxSwapSettled" and kw.get("reserves") is None, kw


def test_the_booth_sends_each_leg_under_the_key_leg_key_derives(booth):
    from agentvault_registry.services import fx_leg_keys as flk
    out, seen = booth(MOVED, mode="fixed")
    swap = out.transfer_id
    assert seen.keys["fx_swap_lock"] == flk.leg_key(swap, "leg1-lock")
    assert seen.keys["fx_swap_credit"] == flk.leg_key(swap, "leg2-credit")
    assert seen.keys["fx_swap_fee"] == flk.leg_key(swap, "leg2-fee")


def test_the_settled_event_carries_the_reserves_as_two_additive_keys(monkeypatch):
    received = []

    class _Em:
        def emit_background(self, **kw):
            received.append(kw)
    from agentvault_registry import event_emitter as ee
    monkeypatch.setattr(ee, "get_event_emitter", lambda: _Em())
    common = dict(swap_id=SWAP, sender_did="did:a", receiver_did="did:b", amount_in=Decimal("20"),
                  source_currency="ECU", amount_out_net=Decimal("9.95"), fee=Decimal("0.05"), dest_currency="ACU",
                  rate=Decimal("0.5"), source_frame=SRC_TD, dest_frame=DST_TD, source_teg="eu-teg", dest_teg="asia-teg")
    ti._emit_fx_event("FxSwapSettled", **common)
    ti._emit_fx_event("FxSwapSettled", **common, reserves={"source_reserve": "1000", "dest_reserve": "500"})
    old, new = received[0]["data"], received[1]["data"]
    assert "source_reserve" not in old and "dest_reserve" not in old
    assert {k: v for k, v in new.items() if k not in ("source_reserve", "dest_reserve")} == old
    assert new["source_reserve"] == "1000" and new["dest_reserve"] == "500"
    assert received[0]["idempotency_key"] == received[1]["idempotency_key"] == f"FxSwapSettled:{SWAP}"
