"""V0685 85-SR: the attestation reduction of a slash, its arithmetic and its records (no database).

A dispute may cite the defendant's attestations. Each one the deciding registry holds for the defendant (verified,
neither revoked nor expired) takes ZKP_DISPUTE_SLASH_REDUCTION (0.1 by default, at most 0.5) off the slash, all of them
together at most 0.5. One copy of the arithmetic, in crud/attestation; SLASH_ATTESTATION_MODE (off, shadow, enforce;
default shadow) says whether it is read, recorded or applied. A cross-registry slash request carries the cited ids
(SlashRequest.referenced_attestations, optional both ways), and the home's confirmation carries its record back.

RED on 94ea0b5d6: crud/attestation has no reduction, core/slash_attestation_mode does not exist, SlashRequest and
SlashConfirmation have no such fields, and the settlement serializer reads a reduced slash as partial. RED on 2da541d15
(the record checks): a peer's record is read without the amount requested, a number the decimal context overflows on
raises, a longer number is cut into another one, and the amounts are not bounded by the request.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentvault_registry.crud import attestation as ca

U = [str(uuid.UUID(int=i + 1)) for i in range(30)]


# ─── the per-attestation reduction, the cap, the factor ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [
    (None, "0.1"), ("0.2", "0.2"), ("0.5", "0.5"), ("0.9", "0.5"), ("-1", "0"), ("0", "0"),
    ("abc", "0.1"), ("nan", "0.1"), ("inf", "0.1"), (" 0.25 ", "0.25"),
])
def test_the_per_attestation_reduction_is_read_and_bounded(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("ZKP_DISPUTE_SLASH_REDUCTION", raising=False)
    else:
        monkeypatch.setenv("ZKP_DISPUTE_SLASH_REDUCTION", raw)
    assert ca.per_attestation_reduction() == Decimal(want)


@pytest.mark.parametrize("counted, per, reduction, factor", [
    (0, "0.1", "0", "1"), (1, "0.1", "0.1", "0.9"), (3, "0.1", "0.3", "0.7"), (5, "0.1", "0.5", "0.5"),
    (7, "0.1", "0.5", "0.5"), (4, "0.2", "0.5", "0.5"), (2, "0.2", "0.4", "0.6"), (20, "0.5", "0.5", "0.5"),
])
def test_the_factor_at_each_count_and_its_cap(counted, per, reduction, factor):
    raw, capped, f = ca.reduction_for(counted, Decimal(per))
    assert raw == Decimal(per) * counted
    assert capped == Decimal(reduction) and f == Decimal(factor)
    assert ca.ZKP_DISPUTE_SLASH_REDUCTION_CAP == Decimal("0.5")


# ─── the reduced amount: whole units, never below what the factor says ─────────────────────────────────────────────────

@pytest.mark.parametrize("amount, reduction, want", [
    (100, "0.1", 90), (100, "0.5", 50), (1, "0.5", 1), (3, "0.5", 2), (7, "0.3", 5), (10, "0", 10), (19, "0.1", 18),
])
def test_the_credit_is_whole_units_rounded_down(amount, reduction, want):
    out = ca.reduced_amount(amount, Decimal(reduction))
    assert out == want and isinstance(out, int)


def test_a_decimal_amount_stays_a_decimal():
    out = ca.reduced_amount(Decimal("100.000000"), Decimal("0.1"))
    assert out == Decimal("90") and isinstance(out, Decimal)


def test_a_slash_never_falls_below_what_the_factor_says_and_never_to_zero():
    for amount in range(1, 301):
        for r in ("0.1", "0.2", "0.3", "0.4", "0.5"):
            after = ca.reduced_amount(amount, Decimal(r))
            assert amount * (1 - Decimal(r)) <= after <= amount, (amount, r, after)
            assert after >= 1, (amount, r)


# ─── the ids cited ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_cited_ids_are_uuids_each_once_in_order_at_most_twenty():
    assert ca.cited_ids([U[2], U[1], U[2].upper(), "not-a-uuid", 7, None, U[0]]) == [uuid.UUID(U[2]), uuid.UUID(U[1]),
                                                                                     uuid.UUID(U[0])]
    assert len(ca.cited_ids(U)) == ca.MAX_CITED == 20
    assert ca.cited_ids(None) == [] and ca.cited_ids("x") == [] and ca.cited_ids({"a": 1}) == []
    assert ca.cited_for_request([U[3], U[3]]) == [U[3]]


# ─── the mode ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [(None, "shadow"), ("off", "off"), ("OFF", "off"), (" Enforce ", "enforce"),
                                       ("shadow", "shadow"), ("on", "shadow"), ("", "shadow"), ("bogus", "shadow")])
def test_the_mode_is_off_shadow_or_enforce_and_anything_else_reads_shadow(monkeypatch, raw, want):
    from agentvault_registry.core.slash_attestation_mode import slash_attestation_mode
    if raw is None:
        monkeypatch.delenv("SLASH_ATTESTATION_MODE", raising=False)
    else:
        monkeypatch.setenv("SLASH_ATTESTATION_MODE", raw)
    assert slash_attestation_mode() == want


def test_the_mode_is_declared_in_the_switch_manifest():
    from agentvault_registry.services import switch_manifest as sm
    by = sm.by_name(sm.read())
    s = by["SLASH_ATTESTATION_MODE"]
    assert s["type"] == "mode" and s["values"] == ["off", "shadow", "enforce"]
    assert s["default"] == "shadow" and s["other"] == "shadow" and s["env_only"] is True


# ─── the record, and a peer's record rebuilt ───────────────────────────────────────────────────────────────────────────

def _reduction(counted=2, cited=3):
    raw, capped, f = ca.reduction_for(counted, Decimal("0.1"))
    return ca.SlashReduction(cited=tuple(U[:cited]), counted=tuple(U[:counted]), per_attestation=Decimal("0.1"),
                             raw=raw, reduction=capped, factor=f)


def test_the_record_names_the_mode_the_ids_the_factor_and_both_amounts():
    r = _reduction()
    assert r.amount(100) == 80
    rec = r.record("enforce", 100, 80)
    assert rec["mode"] == "enforce" and rec["applied"] is True
    assert rec["cited"] == U[:3] and rec["counted"] == U[:2]
    assert (rec["per_attestation"], rec["reduction"], rec["factor"]) == ("0.1", "0.2", "0.8")
    assert (rec["amount_before"], rec["amount_after"]) == ("100", "80")
    assert r.record("shadow", 100, 80)["applied"] is False
    plain = _reduction(counted=0).record("shadow", Decimal("100.000000"), Decimal("100.000000"))
    assert (plain["factor"], plain["reduction"], plain["amount_before"]) == ("1", "0", "100")


def test_a_peers_record_is_rebuilt_from_the_fields_a_record_has():
    rec = _reduction().record("enforce", 100, 80)
    sent = {**rec, "extra": "x" * 5000, "cited": rec["cited"] + ["junk"]}
    got = ca.reduction_from_peer(sent, requested=100)
    assert got is not None and "extra" not in got and got["cited"] == U[:3]
    assert {k: got[k] for k in ("mode", "applied", "counted", "factor", "amount_after")} == {
        "mode": "enforce", "applied": True, "counted": U[:2], "factor": "0.8", "amount_after": "80"}


@pytest.mark.parametrize("bad", [
    None, "a string", [1], {"mode": "on"},
    {"mode": "enforce", "applied": "true"},
    {"mode": "enforce", "applied": True, "cited": "x", "counted": []},
])
def test_a_peers_record_that_is_not_one_is_not_kept(bad):
    assert ca.reduction_from_peer(bad, requested=100) is None


@pytest.mark.parametrize("mode", ["on", "ENFORCE", "", None, 1])
@pytest.mark.parametrize("shape", ["enforce", "shadow"])
def test_a_peers_record_with_a_mode_no_registry_has_is_not_kept(mode, shape):
    # a shadow record says applied false, so only the mode itself can refuse it
    rec = _reduction().record(shape, 100, 80)
    assert ca.reduction_from_peer(rec, requested=100) is not None
    assert ca.reduction_from_peer({**rec, "mode": mode}, requested=100) is None


@pytest.mark.parametrize("key, value", [("factor", "nan"), ("amount_after", "inf"), ("reduction", "abc"),
                                        ("amount_before", None)])
def test_a_peers_record_with_a_number_that_is_not_one_is_not_kept(key, value):
    rec = {**_reduction().record("enforce", 100, 80), key: value}
    assert ca.reduction_from_peer(rec, requested=100) is None


@pytest.mark.parametrize("key", ["per_attestation", "reduction", "factor", "amount_before", "amount_after"])
def test_a_number_the_decimal_context_overflows_on_drops_the_record_and_raises_nothing(key):
    rec = {**_reduction().record("enforce", 100, 80), key: "1E+1000000"}
    assert ca.reduction_from_peer(rec, requested=100) is None


def test_a_number_longer_than_a_record_has_is_refused_never_cut():
    rec = _reduction().record("enforce", 100, 80)
    assert ca.reduction_from_peer({**rec, "amount_after": "80." + "0" * 37}, requested=100)["amount_after"] == "80"
    assert ca.reduction_from_peer({**rec, "amount_after": "80." + "0" * 38}, requested=100) is None
    assert ca.reduction_from_peer({**rec, "factor": "0.8" + "0" * 38}, requested=100) is None


@pytest.mark.parametrize("requested, key, value, kept", [
    (100, "amount_after", "50", True),          # the least the 0.5 cap leaves of 100
    (100, "amount_after", "49", False),
    (100, "amount_after", "0", False),
    (101, "amount_after", "51", True),          # of 101: a credit of floor(50.5) = 50
    (101, "amount_after", "50", False),
    (100, "amount_after", "100", True),         # nothing taken off
    (100, "amount_after", "101", False),        # more than was asked
    (100, "amount_before", "90", False),        # not the amount this settlement asked for
    (100, "amount_before", "100.000", True),
    (100, "per_attestation", "0.51", False),
    (100, "per_attestation", "-0.1", False),
    (100, "reduction", "0.6", False),
    (100, "factor", "0.4", False),
    (100, "factor", "1.01", False),
])
def test_the_numbers_are_bounded_by_the_request_and_the_cap(requested, key, value, kept):
    rec = {**_reduction().record("enforce", 100, 80), "amount_before": str(requested), key: value}
    got = ca.reduction_from_peer(rec, requested=Decimal(requested))
    assert (got is not None) is kept, got


@pytest.mark.parametrize("requested", [None, "abc", 0, -5, "1E+1000000"])
def test_a_request_that_is_no_amount_keeps_no_record(requested):
    assert ca.reduction_from_peer(_reduction().record("enforce", 100, 80), requested=requested) is None


def test_applied_is_said_only_under_enforce():
    rec = _reduction().record("enforce", 100, 80)
    assert ca.reduction_from_peer({**rec, "mode": "shadow"}, requested=100) is None
    assert ca.reduction_from_peer({**rec, "applied": False}, requested=100) is None
    shadow = ca.reduction_from_peer(_reduction().record("shadow", 100, 80), requested=100)
    assert shadow["applied"] is False and ca.applied_target(shadow, Decimal(100)) == Decimal(100)


def test_a_time_longer_than_a_record_has_is_left_out():
    rec = _reduction().record("enforce", 100, 80)
    assert ca.reduction_from_peer({**rec, "computed_at": "x" * 41}, requested=100)["computed_at"] is None
    assert ca.reduction_from_peer({**rec, "computed_at": 5}, requested=100)["computed_at"] is None


def test_the_target_is_the_reduced_amount_only_when_the_record_says_applied():
    applied = _reduction().record("enforce", 100, 80)
    assert ca.applied_target(applied, Decimal(100)) == Decimal(80)
    assert ca.applied_target(_reduction().record("shadow", 100, 80), Decimal(100)) == Decimal(100)
    assert ca.applied_target(None, Decimal(100)) == Decimal(100)
    assert ca.applied_target({**applied, "amount_after": "x"}, Decimal(100)) == Decimal(100)


# ─── the mode decides what is read, recorded and applied ───────────────────────────────────────────────────────────────

class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _SavepointDb:
    """A session that opens savepoints and is asked nothing else (the attestation read is replaced)."""
    def __init__(self):
        self.savepoints = 0

    def begin_nested(self):
        self.savepoints += 1
        return _Nested()


def _held(counted):
    async def read(db, *, defendant_did, cited):
        return _reduction(counted=counted, cited=len(cited))
    return read


@pytest.mark.parametrize("mode, target, applied", [("enforce", 80, True), ("shadow", 100, False)])
async def test_the_mode_says_whether_the_reduction_is_applied(monkeypatch, mode, target, applied):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", mode)
    monkeypatch.setattr(ca, "dispute_slash_reduction", _held(2))
    db = _SavepointDb()
    rec, got = await ca.slash_reduction_for(db, defendant_did="did:d", cited=U[:3], amount=100)
    assert got == target and rec["applied"] is applied and rec["amount_after"] == "80" and db.savepoints == 1


@pytest.mark.parametrize("mode, cited", [("off", U[:3]), ("enforce", None), ("enforce", []), ("shadow", ["x"])])
async def test_off_or_nothing_cited_reads_nothing(monkeypatch, mode, cited):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", mode)

    async def never(*a, **k):
        raise AssertionError("an attestation was read")
    monkeypatch.setattr(ca, "dispute_slash_reduction", never)
    db = _SavepointDb()
    assert await ca.slash_reduction_for(db, defendant_did="did:d", cited=cited, amount=100) == (None, 100)
    assert db.savepoints == 0


async def test_an_unreadable_reduction_leaves_the_slash_unreduced_and_says_so(monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")

    async def down(*a, **k):
        raise RuntimeError("the store is down")
    monkeypatch.setattr(ca, "dispute_slash_reduction", down)
    rec, target = await ca.slash_reduction_for(_SavepointDb(), defendant_did="did:d", cited=[U[0]], amount=100)
    assert target == 100 and rec["applied"] is False and rec["mode"] == "enforce" and rec["cited"] == [U[0]]
    assert "not reduced" in rec["error"]
    assert ca.applied_target(rec, Decimal(100)) == Decimal(100) and ca.reduction_from_peer(rec, requested=100) is None


# ─── the request and the confirmation carry them, optionally ───────────────────────────────────────────────────────────

def _request(**extra):
    from agentvault_registry.routers import federation_disputes as fd
    return fd.SlashRequest(settlement_id="s-1", dispute_id=7, ruling="IN_FAVOR_OF_COMPLAINANT", amount=100,
                           complainant_did="did:c", defendant_did="did:d", origin_registry_url="https://o.test",
                           callback_url="https://o.test/api/v1/federation/disputes/slash-confirmation", **extra)


def test_a_request_without_the_field_reads_as_before():
    assert _request().referenced_attestations is None


def test_a_request_carries_at_most_twenty_ids_of_at_most_64_characters():
    assert _request(referenced_attestations=U[:20]).referenced_attestations == U[:20]
    with pytest.raises(ValidationError):
        _request(referenced_attestations=U[:21])
    with pytest.raises(ValidationError):
        _request(referenced_attestations=["x" * 65])


def test_the_confirmation_takes_the_record_optionally():
    from agentvault_registry.routers import federation_disputes as fd
    base = dict(settlement_id="s-1", status="slashed", amount=80)
    assert fd.SlashConfirmation(**base).attestation_reduction is None
    rec = _reduction().record("enforce", 100, 80)
    assert fd.SlashConfirmation(**base, attestation_reduction=rec).attestation_reduction == rec


# ─── the settlement reads a reduced slash as reduced, not partial ─────────────────────────────────────────────────────

def _settlement(slashed, record=None):
    return SimpleNamespace(
        id="s-1", dispute_id=7, status="SLASHED", complainant_did="did:c", defendant_did="did:d",
        requested_amount=Decimal(100), slashed_amount=Decimal(slashed), minted_amount=Decimal(0), ruling="r",
        origin_registry_url="https://o.test", defendant_registry_url="https://h.test", callback_url=None,
        slash_tx_id="", mint_tx_id="", requested_at=None, slashed_at=None, settled_at=None, error_message=None,
        saga_state="SLASH_CONFIRMED", saga_timeout_at=None, attestation_reduction=record)


def test_a_slash_reduced_under_enforce_is_not_partial():
    from agentvault_registry.routers import federation_disputes as fd
    rec = _reduction().record("enforce", 100, 80)
    out = fd._serialize_settlement(_settlement(80, rec))
    assert out["is_partial"] is False and out["shortfall"] == 0 and out["attestation_reduction"] == rec
    short = fd._serialize_settlement(_settlement(60, rec))
    assert short["is_partial"] is True and short["shortfall"] == Decimal(20)


def test_without_an_applied_reduction_the_requested_amount_measures_it():
    from agentvault_registry.routers import federation_disputes as fd
    shadow = _reduction().record("shadow", 100, 80)
    for record in (None, shadow):
        out = fd._serialize_settlement(_settlement(80, record))
        assert out["is_partial"] is True and out["shortfall"] == Decimal(20)
    assert fd._serialize_settlement(_settlement(100))["is_partial"] is False


def test_the_settlements_line_names_the_factor_or_why_there_is_none():
    from agentvault_registry.routers import federation_disputes as fd
    assert fd._reduction_words(_reduction().record("enforce", 100, 80)) == (
        "Attestation reduction (enforce): factor 0.8, 100 -> 80")
    words = fd._reduction_words({"mode": "shadow", "applied": False, "cited": [U[0]],
                                 "error": "the cited attestations could not be read; the slash is not reduced"})
    assert words == "Attestation reduction (shadow): the cited attestations could not be read; the slash is not reduced"


# ─── the first request ─────────────────────────────────────────────────────────────────────────────────────────────────

class _Rows:
    def __init__(self, rows):
        self.rows, self.rowcount = rows, 1

    def scalars(self):
        return self

    def all(self):
        return self.rows

    def scalar_one_or_none(self):
        return self.rows[0] if self.rows else None


class _SendDb:
    """The origin's session for a first send: every query answers the one active peer; rows added are kept."""
    def __init__(self, rows):
        self.rows, self.added = rows, []

    async def execute(self, stmt, *a, **k):
        return _Rows(self.rows)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        pass

    async def refresh(self, row):
        pass

    async def rollback(self):
        pass


@pytest.mark.parametrize("cited, sent", [([U[1], U[0], U[1], "x"], [U[1], U[0]]), (None, None), ([], None)])
async def test_the_first_request_carries_the_ids_the_dispute_cites_and_only_then(monkeypatch, cited, sent):
    from agentvault_registry.crud import crud_disputes as cd
    from agentvault_registry.identity import svid_client
    from agentvault_registry.services import registry_card_builder
    monkeypatch.setenv("CROSS_REGISTRY_SETTLEMENT_DELIVERY", "on")
    monkeypatch.setattr(registry_card_builder, "federation_base_url", lambda: "https://origin.example.test:8443")
    posted = []

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            posted.append(json)
            return SimpleNamespace(status_code=200, text="", json=lambda: {})

    from tests._doubles import StrictEmitter
    emitter = StrictEmitter()       # the real emit signature, and the receipt is asserted below
    monkeypatch.setattr(cd, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(svid_client, "get_client_cert_config", lambda *a, **k: {"cert": ("c", "k"), "verify": "b"})
    _fake = _Client
    monkeypatch.setattr(cd.httpx, "AsyncClient", _fake)
    monkeypatch.setattr(cd.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **kw: _fake(**kw))
    peer = SimpleNamespace(name="peer", base_url="https://peer.example.test:8443", status="ACTIVE",
                           federation_access_token=None)
    dispute = SimpleNamespace(id=50, complainant_did="did:c", defendant_did="did:d", referenced_attestations=cited)
    await cd._process_cross_registry_compensation(_SendDb([peer]), dispute, "IN_FAVOR_OF_COMPLAINANT", 3, {})
    (body,) = posted
    assert [r["_method"] for r in emitter.received] == ["emit_dispute_compensation_request"]
    if sent:
        assert body["referenced_attestations"] == sent
    else:
        assert "referenced_attestations" not in body, "a home that predates the field sees the request it always saw"


# ─── the resend ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_dispute_that_cannot_be_read_sends_the_request_without_the_field():
    from agentvault_registry.tasks import settlement_reconciliation as rec

    class _Savepoint:
        def __init__(self, db):
            self.db = db

        async def __aenter__(self):
            self.db.opened += 1

        async def __aexit__(self, kind, value, tb):
            self.db.rolled_back += kind is not None
            return False

    class _Down:
        opened = rolled_back = 0

        def begin_nested(self):
            return _Savepoint(self)

        async def get(self, model, key):
            raise RuntimeError("the store is down")
    s = SimpleNamespace(id="s-1", dispute_id=7, defendant_did="did:d", complainant_did="did:c")
    down = _Down()
    assert await rec._cited_for_resend(down, s) == []
    assert (down.opened, down.rolled_back) == (1, 1), "the read runs in a savepoint, rolled back when it fails"
    assert await rec._cited_for_resend(down, SimpleNamespace(**{**vars(s), "dispute_id": None})) == []


# ─── a local ruling under off ──────────────────────────────────────────────────────────────────────────────────────────

async def test_a_ruling_under_off_reads_nothing(monkeypatch):
    from agentvault_registry.crud import crud_disputes as cd
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "off")

    class _Never:
        async def execute(self, *a, **k):
            raise AssertionError("a ruling under off read the database")

        def begin_nested(self):
            raise AssertionError("a ruling under off opened a savepoint")
    dispute = SimpleNamespace(id=9, defendant_did="did:d", referenced_attestations=U[:2])
    assert await cd.ruling_slash_reduction(_Never(), dispute, 100) == (None, 100)
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    assert await cd.ruling_slash_reduction(_Never(), SimpleNamespace(**{**vars(dispute), "referenced_attestations": None}),
                                           100) == (None, 100)


# ─── one copy of the arithmetic ────────────────────────────────────────────────────────────────────────────────────────

def test_the_preview_route_keeps_no_arithmetic_of_its_own():
    from agentvault_registry.routers import attestations as ra
    assert not hasattr(ra, "ZKP_DISPUTE_SLASH_REDUCTION") and not hasattr(ra, "ZKP_DISPUTE_SLASH_REDUCTION_CAP")


async def test_the_preview_reports_the_computation_a_slash_takes_and_the_mode(monkeypatch):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.routers import attestations as ra
    monkeypatch.setenv("SANDBOX_MODE", "true")
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    monkeypatch.setattr(ra, "ZKP_PHASE_3_ENABLED", True)
    seen = []

    async def dispute(db, dispute_id):
        return SimpleNamespace(id=dispute_id, defendant_did="did:d", referenced_attestations=U[:3])

    async def computed(db, *, defendant_did, cited):
        seen.append((defendant_did, cited))
        return _reduction(counted=2, cited=3)
    monkeypatch.setattr(crud_disputes, "get_dispute_by_id", dispute)
    monkeypatch.setattr(ca, "dispute_slash_reduction", computed)
    out = await ra.admin_preview_slash_reduction(7, None, SimpleNamespace(id=1))
    assert seen == [("did:d", U[:3])]
    assert out == {"dispute_id": 7, "defendant_did": "did:d", "referenced_attestations_total": 3,
                   "eligible_attestations": U[:2], "per_attestation_reduction": 0.1, "raw_reduction": 0.2,
                   "capped_reduction": 0.2, "slash_factor": 0.8, "mode": "enforce"}
