"""V0685 85-B3: a treaty's states on this frame (services/partner_treaty.py), the pure parts and the calls out.

  - a draining treaty severs at its sunset (at once for 0), or earlier once it has lasted the settle time with no open
    FX dead letter naming the partner root; an unreadable count never severs early;
  - the drain starts only on an active treaty, with a clamped sunset and a known reason;
  - this frame's TEG is asked to stop a partner root's frames right after a cycle moved their treaty (and after a
    withdrawal), with the admin key, at its stop route; a TEG that cannot be reached is reported, never raised;
  - the licence cycle asks the TEG only after it committed, and a failed ask costs the cycle nothing; while licensing is
    off, a frame that holds a treaty steps its treaties alone, and one that holds none is skipped as before;
  - the card's ETag basis is what it was for a frame that holds no treaty, and moves with a treaty's state;
  - a severed row's reason is one the revival prober never revives;
  - a severed treaty never severs again, however long ago its drain's sunset passed;
  - a verdict that reads draining marks a partner root's row wherever a row is told: the lanes' trust domains, the
    certificate check's domains in any status, the TEG proxy's check and the invitation rail's.
RED on c0c9e1d3c: there is no services/partner_treaty, no drain, and the ETag basis does not see a treaty.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
from types import SimpleNamespace as NS

import pytest

from agentvault_registry.services import federation_licence as fl

try:
    from agentvault_registry.services import partner_treaty as pt
except ImportError:   # RED on the tip before this change: there is no such module
    pt = None

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
PTD, PFTD = "partner.example.net", "pframe.example.net"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _module():
    assert pt is not None, "there is no services/partner_treaty"
    return pt


def _row(**kw):
    base = dict(withdrawn_at=None, severed_at=None, drain_started_at=None, drain_sunset_seconds=None,
                drain_reason=None, drain_by=None, drain_note=None)
    base.update(kw)
    return NS(**base)


def _drain(age_s, sunset):
    return _row(drain_started_at=NOW - dt.timedelta(seconds=age_s), drain_sunset_seconds=sunset, drain_reason="withdrawn")


# ------------------------------------------------------------------------------------------------ the sever's time
@pytest.fixture
def settle_600(monkeypatch):
    monkeypatch.delenv("PARTNER_TREATY_SETTLE_SECONDS", raising=False)


def test_a_drain_severs_at_its_sunset_and_at_once_for_zero(settle_600):
    m = _module()
    assert m.sever_due(_drain(0, 0), open_dead_letters=5, now=NOW) == "the emergency withdrawal severs at once"
    assert m.sever_due(_drain(3600, 3600), open_dead_letters=5, now=NOW) == "the drain's sunset of 3600 s has passed"
    assert m.sever_due(_drain(3599, 3600), open_dead_letters=5, now=NOW) is None, "open dead letters severed early"
    assert m.sever_due(_drain(3600, 3600), open_dead_letters=None, now=NOW), "an unreadable count kept a sunset"
    # a row that records no sunset drains for the default
    assert m.sever_due(_drain(fl.DRAIN_SUNSET_DEFAULT_SECONDS - 1, None), open_dead_letters=1, now=NOW) is None
    assert m.sever_due(_drain(fl.DRAIN_SUNSET_DEFAULT_SECONDS, None), open_dead_letters=1, now=NOW)


def test_a_drain_with_no_open_dead_letter_severs_once_it_has_settled(settle_600):
    m = _module()
    assert m.settle_seconds() == 600
    assert m.sever_due(_drain(599, 3600), open_dead_letters=0, now=NOW) is None
    assert m.sever_due(_drain(600, 3600), open_dead_letters=0, now=NOW) == "no open FX dead letter names the partner root"
    assert m.sever_due(_drain(600, 3600), open_dead_letters=1, now=NOW) is None
    assert m.sever_due(_drain(10_000, 72 * 3600), open_dead_letters=None, now=NOW) is None, \
        "an unreadable count severed early"
    # a sunset shorter than the settle time severs at the sunset
    assert m.sever_due(_drain(300, 300), open_dead_letters=0, now=NOW) == "the drain's sunset of 300 s has passed"


def test_only_a_draining_treaty_severs(settle_600):
    m = _module()
    long_ago = NOW - dt.timedelta(days=5)
    for row in (_row(), _row(withdrawn_at=NOW), _row(severed_at=NOW, drain_started_at=NOW),
                _row(drain_started_at=None, drain_sunset_seconds=0), None,
                # severed (or withdrawn) long after a drain whose sunset has passed: never severed a second time
                _row(severed_at=NOW, drain_started_at=long_ago, drain_sunset_seconds=0, drain_reason="emergency"),
                _row(withdrawn_at=NOW, drain_started_at=long_ago, drain_sunset_seconds=3600, drain_reason="withdrawn")):
        assert m.sever_due(row, open_dead_letters=0, now=NOW) is None, row


@pytest.mark.parametrize("value,expected", [("0", 0), ("-5", 0), ("120", 120), ("999999", 86400), ("soon", 600)])
def test_the_settle_time_is_bounded(monkeypatch, value, expected):
    monkeypatch.setenv("PARTNER_TREATY_SETTLE_SECONDS", value)
    assert _module().settle_seconds() == expected


# ------------------------------------------------------------------------------------------------ the drain
def test_a_drain_starts_only_on_an_active_treaty():
    assert fl.treaty_state_of(None) is None
    assert fl.treaty_state_of(_row()) == fl.TREATY_ACTIVE
    assert fl.treaty_state_of(_row(drain_started_at=NOW)) == fl.TREATY_DRAINING
    assert fl.treaty_state_of(_row(drain_started_at=NOW, severed_at=NOW)) == fl.TREATY_SEVERED
    assert fl.treaty_state_of(_row(withdrawn_at=NOW)) == fl.TREATY_SEVERED
    row = _row()
    assert fl.start_drain(row, "emergency", 0, by=7, note="x" * 300, now=NOW) is True
    assert (row.drain_started_at, row.drain_reason, row.drain_sunset_seconds, row.drain_by, len(row.drain_note)) == \
        (NOW, "emergency", 0, 7, 240)
    assert fl.start_drain(row, "withdrawn", 3600, now=NOW + dt.timedelta(seconds=5)) is False, "a drain restarted"
    assert (row.drain_started_at, row.drain_reason, row.drain_sunset_seconds) == (NOW, "emergency", 0)
    assert fl.start_drain(_row(withdrawn_at=NOW), "withdrawn", 60, now=NOW) is False
    for reason, sunset, want in (("made up", 60, ("withdrawn", 60)), ("root_revoked", -1, ("root_revoked", 0)),
                                 ("partner_revoked", 10 ** 9, ("partner_revoked", fl.DRAIN_SUNSET_MAX_SECONDS)),
                                 ("withdrawn", None, ("withdrawn", fl.DRAIN_SUNSET_DEFAULT_SECONDS))):
        row = _row()
        assert fl.start_drain(row, reason, sunset, now=NOW)
        assert (row.drain_reason, row.drain_sunset_seconds) == want and row.drain_note is None


# ------------------------------------------------------------------------------------------------ the TEG's stop
class _Resp:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture
def teg(monkeypatch):
    from agentvault_registry.routers import teg_integration as ti
    seen = NS(calls=[], answer=_Resp(200, {"refreshed": True}), boom=None)

    class _Client:
        async def post(self, url, json=None, headers=None, timeout=None):
            seen.calls.append(NS(url=url, json=json, headers=headers, timeout=timeout))
            if seen.boom:
                raise seen.boom
            return seen.answer
    monkeypatch.setattr(ti, "_get_teg_client", lambda: _Client())
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", "http://teg.test:8100")
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", "test-admin-key-of-a-made-up-value")
    return seen


def test_the_stop_asks_the_teg_with_the_admin_key_at_its_route(teg):
    m = _module()
    out = _run(m.stop_on_teg([PFTD.upper(), f"{PTD}", PFTD, ""], seconds=900))
    both = sorted([PFTD, PTD])
    assert out == {"asked": True, "ok": True, "status": 200, "trust_domains": both, "refreshed": True}, out
    (call,) = teg.calls
    assert call.url == "http://teg.test:8100/api/v1/admin/licence/partner-stop"
    assert call.json == {"trust_domains": both, "seconds": 900}
    assert call.headers == {"Authorization": "Bearer test-admin-key-of-a-made-up-value"} and call.timeout == 10.0
    _run(m.stop_on_teg([f"p{i:03d}.example" for i in range(70)]))
    assert len(teg.calls[-1].json["trust_domains"]) == 64 and "seconds" not in teg.calls[-1].json
    # V0686 86-TX: a treaty that ended is said to have ended, and only that one
    _run(m.stop_on_teg([PFTD], ended=True))
    assert teg.calls[-1].json == {"trust_domains": [PFTD], "ended": True}
    _run(m.stop_on_teg([PFTD]))
    assert teg.calls[-1].json == {"trust_domains": [PFTD]}


def test_a_stop_of_nobody_asks_nothing(teg):
    out = _run(_module().stop_on_teg(["", None]))
    assert out == {"asked": False, "why": "no partner frame to stop"} and teg.calls == []


def test_a_teg_that_refuses_or_cannot_be_reached_is_reported_never_raised(teg):
    m = _module()
    teg.answer = _Resp(403, text="not this frame's identity")
    out = _run(m.stop_on_teg([PFTD]))
    assert (out["ok"], out["status"], out["error"]) == (False, 403, "not this frame's identity"), out
    teg.answer = _Resp(200)   # an answer without a body
    assert _run(m.stop_on_teg([PFTD]))["refreshed"] is None
    teg.boom = OSError("connection refused")
    out = _run(m.stop_on_teg([PFTD]))
    assert (out["asked"], out["ok"], out["error"]) == (True, False, "OSError"), out


def test_after_the_commit_only_a_treaty_the_cycle_moved_is_stopped(monkeypatch):
    """V0686 86-TX: the frames of a severed treaty are stopped as ended, apart from those of a treaty that only winds down."""
    m = _module()
    asked, answers = [], {}

    async def stop(tds, **kw):
        asked.append((sorted(tds), kw))
        return {"asked": True, "ok": True, "trust_domains": sorted(tds), **answers.get(bool(kw.get("ended")), {})}
    monkeypatch.setattr(m, "stop_on_teg", stop)
    assert _run(m.after_commit({})) is None and _run(m.after_commit({"treaties": {}})) is None
    quiet = {"treaties": {PTD: {"state": "draining", "open_dead_letters": 2},
                          "other.example": {"state": "severed", "spire_retried": True, "spire_left": []},
                          "error": "the opt-ins could not be read: OperationalError"}}
    assert _run(m.after_commit(quiet)) is None and asked == []
    moved = {"treaties": {PTD: {"from": "active", "to": "draining", "stop": [PFTD, PTD]},
                          "other.example": {"from": "draining", "to": "severed", "stop": ["other.example"]},
                          "third.example": {"state": "draining", "open_dead_letters": 0}}}
    both = sorted([PFTD, PTD, "other.example"])
    assert _run(m.after_commit(moved)) == {"asked": True, "ok": True, "trust_domains": both}
    assert asked == [(["other.example"], {"ended": True}), (sorted([PFTD, PTD]), {})]
    for which in (True, False):   # one answer for both: the stop that did not go through is the one it shows
        answers.clear()
        answers[which] = {"ok": False, "status": 503, "error": "busy"}
        assert _run(m.after_commit(moved)) == {"asked": True, "ok": False, "status": 503, "error": "busy", "trust_domains": both}
    answers.clear()
    for step, ended in (("draining", {}), ("severed", {"ended": True})):
        asked.clear()
        assert _run(m.after_commit({"treaties": {PTD: {"to": step, "stop": [PTD]}}}))["trust_domains"] == [PTD]
        assert asked == [([PTD], ended)]


# ------------------------------------------------------------------------------------------------ the licence cycle
def test_the_cycle_asks_the_teg_after_it_committed_and_a_failed_ask_costs_nothing(monkeypatch):
    m = _module()
    from agentvault_registry.background_tasks import federation_sync as fs
    events = []

    class _Result:
        def scalars(self):
            return self

        def all(self):
            return []

    class _Db:
        async def execute(self, *a, **k):
            return _Result()

        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    class _Session:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *a):
            return False

    summary = {"treaties": {PTD: {"from": "active", "to": "draining", "stop": [PFTD, PTD]}}, "notes": []}

    async def cycle(db, peers, fetch_json):
        events.append("cycle")
        return dict(summary, notes=[])

    async def after(s):
        events.append("after_commit")
        return {"asked": True, "ok": True, "trust_domains": [PFTD, PTD]}

    async def save(s):
        events.append(("save", s.get("teg_stop"), tuple(s.get("notes") or ())))
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(fs, "AsyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(fl, "licence_mode", lambda: "enforce")
    monkeypatch.setattr(fl, "refresh_frame_cycle", cycle)
    monkeypatch.setattr(fl, "save_summary", save)
    monkeypatch.setattr(m, "after_commit", after)
    out = _run(fs.licence_cycle())
    assert events == ["cycle", "commit", "after_commit", ("save", {"asked": True, "ok": True, "trust_domains": [PFTD, PTD]}, ())]
    assert out["teg_stop"]["ok"] is True

    async def broken(s):
        raise RuntimeError("the TEG client could not be built")
    monkeypatch.setattr(m, "after_commit", broken)
    events.clear()
    out = _run(fs.licence_cycle())
    assert events[:2] == ["cycle", "commit"] and events[-1][0] == "save"
    assert "teg_stop" not in out and out["notes"] == ["the TEG was not asked to stop: RuntimeError"]


def test_a_frame_whose_licensing_is_off_still_steps_its_treaties_and_one_that_holds_none_is_skipped(monkeypatch):
    """V0685 85-B3: while FEDERATION_LICENCE_MODE is off, a frame that holds a treaty runs the treaty steps alone (never the
    verdict cycle), commits, then stops the moved treaties' frames on its TEG; a frame that holds none is skipped as before.
    RED on f27432be1: the cycle returned `skipped` in off mode and no treaty stepped."""
    m = _module()
    from agentvault_registry.background_tasks import federation_sync as fs
    events = []

    class _Result:
        def scalars(self):
            return self

        def all(self):
            return []

    class _Db:
        async def execute(self, *a, **k):
            return _Result()

        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    class _Session:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *a):
            return False

    holds = {"value": True}

    async def holds_a_treaty(db):
        events.append("holds")
        return holds["value"]

    async def treaties(db, peers, fetch_json):
        events.append("treaties")
        return {"treaties": {PTD: {"from": "draining", "to": "severed", "stop": [PFTD, PTD]}}, "notes": []}

    async def full(db, peers, fetch_json):
        events.append("full")
        return {"notes": []}

    async def after(s):
        events.append(("after_commit", sorted(s["treaties"])))
        return {"asked": True, "ok": True}

    async def save(s):
        events.append("save")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(fs, "AsyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(fl, "licence_mode", lambda: "off")
    monkeypatch.setattr(fl, "holds_a_treaty", holds_a_treaty, raising=False)
    monkeypatch.setattr(fl, "treaty_cycle", treaties, raising=False)
    monkeypatch.setattr(fl, "refresh_frame_cycle", full)
    monkeypatch.setattr(fl, "save_summary", save)
    monkeypatch.setattr(m, "after_commit", after)
    out = _run(fs.licence_cycle())
    assert events == ["holds", "treaties", "commit", ("after_commit", [PTD]), "save"], events
    assert "skipped" not in out and out["teg_stop"] == {"asked": True, "ok": True}
    holds["value"] = False
    events.clear()
    assert _run(fs.licence_cycle()) == {"skipped": "FEDERATION_LICENCE_MODE=off"}
    assert events == ["holds", "rollback"], events


# ------------------------------------------------------------------------------------------------ the card
def test_the_cards_etag_basis_is_unchanged_without_a_treaty_and_moves_with_one():
    block = {"state": "licensed", "hash": "ab" * 32, "operator": {"state": "genesis", "hash": "cd" * 32}}
    old_token = "|".join(["licensed", "ab" * 32, "genesis", "cd" * 32])   # the basis before this change
    assert fl.etag_token(block) == old_token
    assert fl.etag_token({**block, "treaties": [], "partner_opt_ins": []}) == old_token
    assert fl.etag_token(None) == "|||"
    opt_in = [{"partner_root": PTD, "genesis_hash": "ef" * 32, "state": "active", "since": "2026-12-12T09:00:00+00:00"}]
    with_one = fl.etag_token({**block, "partner_opt_ins": opt_in})
    assert with_one.startswith(old_token + "|") and len(with_one) == len(old_token) + 17
    assert with_one == old_token + "|" + hashlib.sha256(
        b'[[],[{"genesis_hash":"' + b"ef" * 32 + b'","partner_root":"partner.example.net","since":'
        b'"2026-12-12T09:00:00+00:00","state":"active"}]]').hexdigest()[:16]
    draining = [{**opt_in[0], "state": "draining", "since": "2026-12-12T10:00:00+00:00"}]
    assert fl.etag_token({**block, "partner_opt_ins": draining}) != with_one
    treaty = [{"partner_root": PTD, "hash": "12" * 32, "terms_hash": "34" * 32, "state": "active"}]
    assert fl.etag_token({**block, "treaties": treaty}) != fl.etag_token(
        {**block, "treaties": [{**treaty[0], "state": "revoked"}]})


def test_a_severed_row_is_never_revived():
    from agentvault_registry.crud.crud_peer_registry import PEER_DEACTIVATION_GUARD_REASONS
    assert _module().SEVER_DEACTIVATION_REASON == "partner_severed" in PEER_DEACTIVATION_GUARD_REASONS


# ------------------------------------------------------------------------------------------------ a root's frames
def test_a_roots_frames_are_the_subjects_its_own_list_names_never_this_networks():
    m = _module()
    payload = {"licences": [{"type": "frame", "sub_trust_domain": "SPIFFE://PFrame.Example.Net/"},
                            {"type": "operator", "sub_trust_domain": "op.pframe.example.net"},
                            {"type": "genesis", "sub_trust_domain": PTD},
                            {"type": "partner", "sub_trust_domain": "genesis.example.org"},
                            {"type": "frame"}, "junk"]}
    assert fl.list_subjects(payload) == frozenset({PFTD, "op.pframe.example.net", PTD})
    assert fl.list_subjects({}) == frozenset() and fl.list_subjects(None) == frozenset()
    ctx = fl.PartnerRoot(trust_domain=PTD, list_subjects=fl.list_subjects(payload),
                         held_trust_domains=frozenset({"op.pframe.example.net"}))
    assert m.subjects_of(ctx) == frozenset({PFTD, PTD}), "a trust domain this network holds was named a partner's"
    assert m.subjects_of(None) == frozenset() and m.subjects_of(fl.PartnerRoot(trust_domain=PTD)) == frozenset()


def test_the_partners_page_reads_the_tegs_fx_peers_and_says_when_it_cannot(monkeypatch):
    _module()
    from agentvault_registry.routers import federation_licence as route
    from agentvault_registry.routers import teg_integration as ti
    seen = NS(calls=[], answer=_Resp(200, {"window_hours": 24, "peers": []}), boom=None)

    class _Client:
        async def get(self, url, headers=None, timeout=None):
            seen.calls.append((url, headers, timeout))
            if seen.boom:
                raise seen.boom
            return seen.answer
    monkeypatch.setattr(ti, "_get_teg_client", lambda: _Client())
    monkeypatch.setattr(ti, "TEG_API_BASE_URL", "http://teg.test:8100")
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", "test-admin-key-of-a-made-up-value")
    assert _run(route._teg_fx_peers()) == {"window_hours": 24, "peers": []}
    assert seen.calls == [("http://teg.test:8100/api/v1/admin/fx/peers",
                           {"Authorization": "Bearer test-admin-key-of-a-made-up-value"}, 5.0)]
    seen.answer = _Resp(503)
    assert _run(route._teg_fx_peers()) == {"error": "this frame's TEG answered HTTP 503"}
    seen.answer = _Resp(200, ["not", "an", "object"])
    assert _run(route._teg_fx_peers()) == {"error": "this frame's TEG answered no object"}
    seen.boom = OSError("connection refused")
    assert _run(route._teg_fx_peers()) == {"error": "this frame's TEG could not be read: OSError"}


# ------------------------------------------------------------------------- a draining frame is still another root's
def _peer(name, peer_type, state, td):
    return NS(name=name, peer_type=peer_type, licence_state=state, status="ACTIVE", trust_domain=td, base_url=None,
              cached_registry_card=None, card_signature_verified=True)


@pytest.mark.parametrize("mode", ["off", "observe", "enforce"])
def test_a_code_passport_or_audit_lane_refuses_a_draining_frame_as_another_roots_in_every_mode(mode):
    from agentvault_registry.services.code_passport import bind_home
    spiffe = f"spiffe://{PFTD}/registry/pframe"
    for row in (("pframe", "frame", "ACTIVE", PFTD, "draining"), ("pframe", "partner", "ACTIVE", PFTD, "draining")):
        bound, refusal = bind_home([row], spiffe, "pframe", mode)
        assert bound is None and refusal is not None and refusal[:2] == (403, "partner_root"), (row, refusal)


def test_an_audit_grant_names_no_auditor_on_a_draining_frame(monkeypatch):
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import peer_identity
    seen = {}

    async def _peer_for_name(_db, _name):
        return seen["row"]
    monkeypatch.setattr(peer_identity, "peer_for_name", _peer_for_name)
    body = {"grantee_remote_registry": "pframe", "grantee_remote_identity": "auditor-7"}
    for peer_type in ("frame", "partner"):
        seen["row"] = _peer("pframe", peer_type, "draining", PFTD)
        with pytest.raises(ag.AuditRefusal) as e:
            _run(ag._remote_grantee(None, body))
        assert (e.value.status, e.value.code) == (403, "partner_root"), peer_type


def test_the_audit_grant_report_reads_a_draining_home_as_drift(monkeypatch):
    from agentvault_registry.services import compliance_checks as cc
    from agentvault_registry.services.compliance_check_audit_grants import AuditGrantsCheck
    now = dt.datetime.now(UTC)
    grant = NS(revoked_at=None, expires_at=now + dt.timedelta(days=30), grantee_remote_registry="pframe",
               grantee_remote_trust_domain=PFTD)

    class _Db:
        async def get(self, _model, _ident):
            return grant

        async def execute(self, _stmt):
            return NS(scalars=lambda: NS(all=lambda: [_peer("pframe", "frame", "draining", PFTD)]))
    monkeypatch.delenv("FEDERATION_LICENCE_MODE", raising=False)
    r = _run(AuditGrantsCheck().read(_Db(), cc.Subject("grant", "1", "g")))
    assert r.state == "drift" and "partner root" in r.saw["change"], r


def test_the_licence_report_reads_a_draining_verdict_as_ending_soon():
    from agentvault_registry.services import compliance_checks as cc
    from agentvault_registry.services.compliance_check_licence import LicenceCheck
    now = dt.datetime(2027, 1, 1, tzinfo=UTC)
    s = cc.Subject("peer", "1", "pframe")
    r = LicenceCheck()._judge(s, "draining", None, now, now + dt.timedelta(days=300), now, {"state": "draining"},
                              "the licence cycle", what="w")
    assert r.state == "soon" and "drains" in r.saw["treaty"], r


def test_a_draining_verdict_marks_a_partner_roots_row_wherever_a_row_is_told():
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.routers import frame_invitations as inv
    from agentvault_registry.routers import teg_integration as ti
    rows = [("frame", "ACTIVE", PFTD, "draining"), ("frame", "INACTIVE", "gone.example.net", "draining"),
            ("frame", "ACTIVE", "plain.example.org", "licensed")]
    assert mtls_auth.partner_domains_from_peer_rows(rows) == {PFTD}, "the lanes' domains: ACTIVE rows only"
    assert mtls_auth.partner_binding_domains_from_peer_rows(rows) == {PFTD, "gone.example.net"}, \
        "the certificate check's domains: rows in any status"
    for peer_type in ("frame", "partner"):
        row = _peer("pframe", peer_type, "draining", PFTD)
        assert ti._is_partner_row(row) is True and inv._row_is_partner(row) is True, peer_type
    plain = _peer("asia", "frame", "licensed", "asia.example.org")
    assert ti._is_partner_row(plain) is False and inv._row_is_partner(plain) is False
