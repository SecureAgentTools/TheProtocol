"""V0686 86-AG: the audit act across a treaty, without a database: who may be given a grant, who may present a read, what our developer may relay,
what a person is told, and what a manifest carries.

  - an auditor homed on a frame of a partner root is accepted for a grant only while the audit switch is `on`, the row is the partner's own (typed
    partner, with a trust domain) and reads `partner`; a draining treaty refuses with `treaty_draining`; the two frame-wide scopes stay closed to
    them with their own sentence; an auditor of this network is not touched by any of it;
  - the audit passport lane lets such a frame present (switch on or closing, verdict partner or draining) and no other lane does; the card's own
    name may differ from our row's name; an operator row, a row typed frame and an inactive row are still refused; two frames of one root are told
    apart by trust domain only between partner rows;
  - our developer's relay to a partner frame is refused at our edge while the switch is off or the treaty is not served, before any disclosure row
    and before the card is signed;
  - a grant's card says it is paused while the switch is not on or closing, and carries its stamp; a manifest carries the stamp only where there is
    one, and an older manifest's leaves are byte for byte what they were.
RED on the base: every partner path is a refusal there, and there is no stamp."""
import asyncio
import datetime as dt
import hashlib
import json
import types

import pytest

from agentvault_registry.core import mtls_auth
from agentvault_registry.services import audit_evidence as ev
from agentvault_registry.services import audit_grants as ag
from agentvault_registry.services import audit_passport as ap
from agentvault_registry.services import code_passport as cp
from agentvault_registry.services import peer_identity

PTD = "pframe.example.net"       # a frame of the partner root
OTD = "frame-o.example.org"      # a frame of this network
ROOT = "partner.example.net"
SWITCH = "TREATY_AUDIT_GRANTS_MODE"
STAMP = {"home_root": ROOT, "host_root": "genesis.example.org", "treaty": "ab" * 32, "governing_policy": "host_frame"}


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")


def _peer(name="pframe", peer_type="partner", verdict="partner", td=PTD, status="ACTIVE"):
    return types.SimpleNamespace(id=7, name=name, peer_type=peer_type, licence_state=verdict, trust_domain=td, status=status,
                                 cached_registry_card=None, partner_root=ROOT)


@pytest.fixture
def peers(monkeypatch):
    box = {}

    async def _peer_for_name(_db, _name):
        return box["row"]

    async def _sibling(_db, _td):
        return bool(box.get("sibling"))
    monkeypatch.setattr(peer_identity, "peer_for_name", _peer_for_name)
    monkeypatch.setattr(ag, "_td_holds_partner_row", _sibling)         # the row's trust domain is held by a partner row: off unless a test says so
    return box


BODY = {"grantee_remote_registry": "pframe", "grantee_remote_identity": "auditor-7"}


def _grantee(scope="developer", **body):
    return _run(ag._remote_grantee(None, {**BODY, **body}, scope))


def _refused(scope="developer"):
    with pytest.raises(ag.AuditRefusal) as e:
        _grantee(scope)
    return e.value


# ---------------------------------------------------------------------------------------------------------------------
# who may be given a grant
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scope", ["developer", "organization"])
def test_with_the_switch_on_a_partner_auditor_is_given_a_grant_of_a_persons_account_or_an_organization(peers, monkeypatch, scope):
    monkeypatch.setenv(SWITCH, "on")
    peers["row"] = _peer()
    got = _grantee(scope)
    assert got == ("pframe", PTD, "auditor-7") and got.peer is peers["row"]


@pytest.mark.parametrize("mode", [None, "", "off", "OFFF", "true"])
def test_with_the_switch_not_on_the_refusal_is_the_old_one(peers, monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv(SWITCH, mode)
    peers["row"] = _peer()
    r = _refused()
    assert (r.status, r.code, r.sentence) == (403, "partner_root", "pframe is a frame of a partner root: an audit grant does not cross roots")


def test_with_the_switch_closing_no_new_grant_is_opened_and_the_sentence_says_why(peers, monkeypatch):
    monkeypatch.setenv(SWITCH, "closing")
    peers["row"] = _peer()
    r = _refused()
    assert (r.status, r.code) == (403, "partner_root") and "closing" in r.sentence and "read on until they end" in r.sentence


def test_a_draining_treaty_opens_no_new_grant(peers, monkeypatch):
    monkeypatch.setenv(SWITCH, "on")
    peers["row"] = _peer(verdict="draining")
    r = _refused()
    assert (r.status, r.code) == (403, "treaty_draining") and "read on until they end" in r.sentence


@pytest.mark.parametrize("row", [
    dict(peer_type="frame"), dict(peer_type="cloud_operator"), dict(peer_type="discovered"), dict(verdict="revoked", peer_type="partner"),
    dict(verdict=None, peer_type="partner"), dict(td=None), dict(td=""),
])
def test_only_the_partners_own_row_with_a_trust_domain_and_a_partner_verdict_is_accepted(peers, monkeypatch, row):
    monkeypatch.setenv(SWITCH, "on")
    keep = {"verdict": "partner"} if row.get("peer_type") in ("frame", "cloud_operator", "discovered") else {}
    peers["row"] = _peer(**{**keep, **row})
    if row.get("verdict") == "revoked":
        assert _refused().code == "licence_refused"          # a refused licence is refused before the treaty is asked
    else:
        assert _refused().code == "partner_root"


@pytest.mark.parametrize("scope", ["frame_money", "frame_compliance"])
def test_a_frame_wide_grant_never_goes_to_an_auditor_of_another_network(peers, monkeypatch, scope):
    monkeypatch.setenv(SWITCH, "on")
    peers["row"] = _peer()
    r = _refused(scope)
    assert (r.status, r.code) == (403, "partner_frame_scope") and scope in r.sentence and "pframe" in r.sentence


@pytest.mark.parametrize("scope", ["frame_money", "frame_compliance", "developer", "organization"])
@pytest.mark.parametrize("mode", [None, "on", "closing"])
def test_an_auditor_of_this_network_is_never_touched_by_the_partner_rules(peers, monkeypatch, scope, mode):
    if mode:
        monkeypatch.setenv(SWITCH, mode)
    peers["row"] = _peer(name="o", peer_type="frame", verdict="licensed", td=OTD)
    got = _run(ag._remote_grantee(None, {"grantee_remote_registry": "o", "grantee_remote_identity": "auditor-7"}, scope))
    assert got == ("o", OTD, "auditor-7") and not ag._is_partner_peer(got.peer)


def test_a_call_without_a_scope_reads_as_before(peers, monkeypatch):
    monkeypatch.setenv(SWITCH, "on")
    peers["row"] = _peer()
    assert _run(ag._remote_grantee(None, dict(BODY))) == ("pframe", PTD, "auditor-7")


# ---------------------------------------------------------------------------------------------------------------------
# the audit passport lane
# ---------------------------------------------------------------------------------------------------------------------

SPIFFE = f"spiffe://{PTD}/registry/pframe"


def _bind(rows, home="pframe", mode="enforce", **kw):
    return cp.bind_home(rows, SPIFFE, home, mode, **kw)


@pytest.mark.parametrize("switch", ["on", "closing"])
@pytest.mark.parametrize("verdict", ["partner", "draining"])
def test_the_audit_lane_lets_a_partner_row_present_while_the_switch_is_on_or_closing_and_the_treaty_is_served(monkeypatch, switch, verdict):
    monkeypatch.setenv(SWITCH, switch)
    bound, refusal = _bind([("pframe", "partner", "ACTIVE", PTD, verdict)], lane="audit-passport", partner_audit=True)
    assert refusal is None and bound == {"name": "pframe", "peer_type": "partner", "trust_domain": PTD}


@pytest.mark.parametrize("switch", [None, "off", "weird"])
def test_with_the_switch_off_the_audit_lane_refuses_as_before(monkeypatch, switch):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    bound, refusal = _bind([("pframe", "partner", "ACTIVE", PTD, "partner")], lane="audit-passport", partner_audit=True)
    assert bound is None and refusal == (403, "partner_root", "pframe is a frame of a partner root: the audit-passport lane does not cross roots")


@pytest.mark.parametrize("switch", [None, "on", "closing"])
def test_the_code_passport_lane_and_every_caller_that_does_not_ask_keep_the_refusal(monkeypatch, switch):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    for kw in ({}, {"lane": "code-passport"}, {"partner_audit": False}, {"lane": "audit-passport"}):
        bound, refusal = _bind([("pframe", "partner", "ACTIVE", PTD, "partner")], **kw)
        assert bound is None and refusal[:2] == (403, "partner_root"), kw


def test_the_cards_name_may_differ_from_our_row_name_for_a_partner_row_only(monkeypatch):
    monkeypatch.setenv(SWITCH, "on")
    bound, refusal = _bind([("our-name-for-it", "partner", "ACTIVE", PTD, "partner")], home="Their Card Name", lane="audit-passport",
                           partner_audit=True)
    assert refusal is None and bound["name"] == "our-name-for-it"
    # without the audit lane's ask the frame's stand-in does not cover a partner row: home_mismatch, nothing is guessed
    bound, refusal = _bind([("our-name-for-it", "partner", "ACTIVE", PTD, "partner")], home="Their Card Name", lane="audit-passport")
    assert bound is None and refusal[1] == "home_mismatch"
    # a frame of this network is covered as before
    bound, refusal = cp.bind_home([("eu-row", "frame", "ACTIVE", OTD, "licensed")], f"spiffe://{OTD}/registry/x", "EU Card", "enforce",
                                  lane="audit-passport", partner_audit=True)
    assert refusal is None and bound["name"] == "eu-row"


@pytest.mark.parametrize("row", [
    ("pframe-op", "cloud_operator", "ACTIVE", PTD, "partner"),     # an operator of the partner's frame
    ("pframe", "frame", "ACTIVE", PTD, "partner"),                  # a row not typed partner, whatever its verdict reads
    ("pframe", "discovered", "ACTIVE", PTD, "draining"),
    ("pframe", "partner", "ACTIVE", PTD, "revoked"),                # typed partner, no longer served: it is the licence's refusal that speaks
])
def test_an_operator_a_frame_typed_row_and_a_row_that_no_longer_reads_partner_are_refused(monkeypatch, row):
    monkeypatch.setenv(SWITCH, "on")
    bound, refusal = _bind([row], home=row[0], lane="audit-passport", partner_audit=True)
    assert bound is None and refusal is not None
    if row[4] != "revoked":
        assert refusal[:2] == (403, "partner_root")


def test_an_inactive_partner_row_presents_nothing(monkeypatch):
    monkeypatch.setenv(SWITCH, "on")
    bound, refusal = _bind([("pframe", "partner", "INACTIVE", PTD, "partner")], lane="audit-passport", partner_audit=True)
    assert bound is None and refusal[:2] == (403, "unknown_peer")


def test_a_presenter_of_another_trust_domain_is_not_the_partner_row(monkeypatch):
    monkeypatch.setenv(SWITCH, "on")
    bound, refusal = cp.bind_home([("pframe", "partner", "ACTIVE", PTD, "partner")], "spiffe://other.example.net/registry/x", "pframe", "enforce",
                                  lane="audit-passport", partner_audit=True)
    assert bound is None and refusal[:2] == (403, "unknown_peer")


def _same(verified, home, stored_name, stored_td, types_by_name):
    async def row_type(name):
        return types_by_name.get(name)
    return _run(cp.same_home(verified, home, stored_name, stored_td, row_type))


def test_two_rows_of_one_partner_frame_are_one_home_only_between_partner_rows():
    verified = {"name": "ours-a", "peer_type": "partner", "trust_domain": PTD}
    assert _same(verified, "ours-a", "ours-b", PTD, {"ours-b": "partner"}) is True
    assert _same(verified, "ours-a", "ours-b", PTD, {"ours-b": "frame"}) is False          # a frame row is not a partner row
    assert _same(verified, "ours-a", "ours-b", PTD, {"ours-b": "cloud_operator"}) is False
    assert _same(verified, "ours-a", "ours-b", "other.example.net", {"ours-b": "partner"}) is False
    assert _same(verified, "ours-a", "ours-a", PTD, {}) is True
    frame = {"name": "f1", "peer_type": "frame", "trust_domain": OTD}
    assert _same(frame, "f1", "f2", OTD, {"f2": "frame"}) is True                           # a frame's twin: as before
    assert _same(frame, "f1", "f2", OTD, {"f2": "partner"}) is False
    op = {"name": "o1", "peer_type": "cloud_operator", "trust_domain": OTD}
    assert _same(op, "o1", "o2", OTD, {"o2": "cloud_operator"}) is False                    # an operator is only itself, by name


# ---------------------------------------------------------------------------------------------------------------------
# our developer's relay
# ---------------------------------------------------------------------------------------------------------------------

class _Db:
    """A session that records what was written: the relay's refusal must write nothing."""

    def __init__(self):
        self.added, self.committed = [], 0

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        self.committed += 1


@pytest.fixture
def relay(monkeypatch, peers):
    from agentvault_registry.routers import dev_card
    seen = {"signed": 0, "sent": []}

    async def first_agent(_db, _dev, _did):
        return types.SimpleNamespace(did="did:theprotocol:home:1")

    async def sign(_db, payload):
        seen["signed"] += 1
        return {"payload": payload, "signature": {"value": "x"}}

    async def send(_db, registry, body):
        seen["sent"].append((registry, body))
        return 200, {"data": "served"}
    monkeypatch.setattr(cp, "_first_agent", first_agent)
    monkeypatch.setattr(cp, "_home_name", lambda: "home-registry")
    monkeypatch.setattr(dev_card, "sign_devcard_payload", sign)
    monkeypatch.setattr(ap, "send", send)
    seen["call"] = lambda db: _run(ap.relay_read(db, types.SimpleNamespace(id=5), "pframe", ag.ID_PREFIX + "ab" * 16, "account"))
    return seen


@pytest.mark.parametrize("switch", [None, "off", "weird"])
def test_the_relay_to_a_partner_frame_is_refused_at_our_edge_with_the_switch_off_and_nothing_is_written(relay, peers, monkeypatch, switch):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    peers["row"] = _peer()
    db = _Db()
    status, body = relay["call"](db)
    assert (status, body["code"]) == (403, "partner_root") and "do not cross roots" in body["detail"]
    assert db.added == [] and db.committed == 0, "a disclosure row was written for a refused relay"
    assert relay["signed"] == 0 and relay["sent"] == [], "a card was signed or sent for a refused relay"


@pytest.mark.parametrize("row", [dict(peer_type="frame"), dict(verdict="revoked"), dict(peer_type="cloud_operator")])
def test_the_relay_to_a_row_that_is_not_the_served_partner_row_is_refused_even_with_the_switch_on(relay, peers, monkeypatch, row):
    monkeypatch.setenv(SWITCH, "on")
    peers["row"] = _peer(**{"verdict": "partner", **row})
    db = _Db()
    status, body = relay["call"](db)
    assert (status, body["code"]) == (403, "partner_root") and db.added == [] and relay["signed"] == 0 and relay["sent"] == []


@pytest.mark.parametrize("switch", ["on", "closing"])
@pytest.mark.parametrize("verdict", ["partner", "draining"])
def test_the_relay_is_served_while_the_switch_is_on_or_closing_and_the_treaty_is_active_or_draining(relay, peers, monkeypatch, switch, verdict):
    monkeypatch.setenv(SWITCH, switch)
    peers["row"] = _peer(verdict=verdict)
    db = _Db()
    status, body = relay["call"](db)
    assert status == 200 and body == {"data": "served"}
    assert len(db.added) == 1 and db.added[0].purpose == "audit_read" and db.committed == 1
    assert relay["signed"] == 1 and len(relay["sent"]) == 1


def test_a_relay_to_a_frame_of_this_network_never_meets_the_partner_check(relay, peers):
    peers["row"] = _peer(name="o", peer_type="frame", verdict="licensed", td=OTD)
    db = _Db()
    status, _ = relay["call"](db)
    assert status == 200 and len(db.added) == 1


# ---------------------------------------------------------------------------------------------------------------------
# what a person is told
# ---------------------------------------------------------------------------------------------------------------------

def _grant(stamp=None, revoked=False):
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)       # three days are left but an hour, whenever this runs
    return types.SimpleNamespace(
        id="agr_" + "cd" * 16, scope_kind="developer", scope_ref="1", grantee_developer_id=None, grantee_remote_registry="pframe",
        grantee_remote_identity="auditor-7", purpose="the review", reference=None, granted_by_developer_id=1, created_at=now,
        expires_at=now + dt.timedelta(days=3), revoked_at=now if revoked else None, revoked_by_developer_id=None, revoke_reason=None,
        rate_per_hour=60, read_count=0, last_read_at=None, presence_method=None, reads_version=1, cross_root=stamp)


def test_a_grant_to_an_auditor_of_this_network_carries_no_stamp_and_no_pause():
    out = ag.public(_grant())
    for key in ("cross_root", "other_network", "paused", "paused_why"):
        assert key not in out, key


@pytest.mark.parametrize("switch, paused", [(None, True), ("off", True), ("weird", True), ("on", False), ("closing", False)])
def test_a_partner_grant_says_whose_network_it_is_and_whether_its_reads_are_paused(monkeypatch, switch, paused):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    out = ag.public(_grant(STAMP))
    assert out["cross_root"] == STAMP and out["other_network"] == ROOT and out["paused"] is paused
    assert (out["paused_why"] is not None) is paused
    if paused:
        assert "nothing was revoked" in out["paused_why"] and "switched off" in out["paused_why"]
    assert out["state"] == "live"


def test_a_revoked_partner_grant_is_ended_not_paused():
    out = ag.public(_grant(STAMP, revoked=True))
    assert out["paused"] is False and out["state"] == "revoked"


# ---------------------------------------------------------------------------------------------------------------------
# the manifest
# ---------------------------------------------------------------------------------------------------------------------

def _read_row(stamp=None):
    return types.SimpleNamespace(read_name="account", endpoint="/api/v1/federation/audit-read agr_x/account", params_sha256="0" * 64,
                                 rows_returned=1, answer_sha256="1" * 64, read_at=dt.datetime(2026, 12, 16, 9, 1, tzinfo=dt.timezone.utc),
                                 reader_developer_id=None, reader_remote="auditor-7@pframe", cross_root=stamp)


def test_a_read_without_a_stamp_is_listed_exactly_as_before():
    leaf = ev.leaf_of(0, _read_row())
    assert set(leaf) == {"i", "read", "endpoint", "params_sha256", "rows_returned", "answer_sha256", "read_at", "reader"}
    old = {"i": 0, "read": "account", "endpoint": "/api/v1/federation/audit-read agr_x/account", "params_sha256": "0" * 64, "rows_returned": 1,
           "answer_sha256": "1" * 64, "read_at": "2026-12-16T09:01:00+00:00", "reader": "auditor-7@pframe"}
    assert leaf == old and ev.canonical(leaf) == ev.canonical(old)


def test_a_read_under_a_partner_grant_names_its_treaty_and_the_root_still_checks_offline():
    plain, stamped = ev.leaf_of(0, _read_row()), ev.leaf_of(1, _read_row(STAMP))
    assert stamped["cross_root"] == STAMP and "cross_root" not in plain
    reads = [plain, stamped]
    # the offline check holds its own copy of the rule (RFC 6962), over the leaves exactly as listed
    def leaf_hash(x):
        return hashlib.sha256(b"\x00" + json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).digest()
    a, b = leaf_hash(plain), leaf_hash(stamped)
    assert ev.merkle_root(reads) == hashlib.sha256(b"\x01" + a + b).hexdigest()
    assert ev.merkle_root([plain]) == a.hex()


@pytest.mark.parametrize("scope", ["frame_money", "frame_compliance", "developer", "organization"])
@pytest.mark.parametrize("mode", [None, "on", "closing"])
def test_a_row_of_the_partners_trust_domain_that_is_no_partner_row_is_refused_whatever_its_type_and_the_switch(peers, monkeypatch, scope, mode):
    """The edge fences by trust domain: an operator or discovered row of the partner's frame is the partner's too (a partner row holds the domain)."""
    if mode:
        monkeypatch.setenv(SWITCH, mode)
    peers["row"] = _peer(name="pframe", peer_type="cloud_operator", verdict="licensed", td=PTD)
    peers["sibling"] = True
    r = _refused(scope)
    assert (r.status, r.code) == (403, "partner_root")
    peers["sibling"] = False                                              # control: no partner row on that domain, an ordinary peer
    assert _grantee(scope)[1] == PTD


def _g(**kw):
    base = dict(cross_root={"home_root": ROOT}, revoked_at=None, expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
    return types.SimpleNamespace(**{**base, **kw})


@pytest.mark.parametrize("mode", [None, "off", "weird"])
def test_a_grant_the_switch_has_paused_says_so_only_while_it_could_read_again(monkeypatch, mode):
    if mode:
        monkeypatch.setenv(SWITCH, mode)
    assert ag.treaty_view(_g())["paused"] is True
    gone = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=5)
    assert ag.treaty_view(_g(expires_at=gone))["paused"] is False        # past its day: it reads no more, whatever the switch says
    assert ag.treaty_view(_g(revoked_at=gone))["paused"] is False
    assert ag.treaty_view(_g(), now=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2))["paused"] is False


@pytest.mark.parametrize("mode", ["on", "closing"])
def test_a_grant_with_the_switch_on_or_closing_is_not_paused(monkeypatch, mode):
    monkeypatch.setenv(SWITCH, mode)
    assert ag.treaty_view(_g())["paused"] is False
