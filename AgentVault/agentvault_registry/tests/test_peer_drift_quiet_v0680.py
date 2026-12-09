"""V0680 80-PD (order gwo_b1620bccdbe4b308f7d88b2a): the peer URL drift stays quiet on a fresh federation and on a peer never dialled.

The Commander's banner on EU, 2026-11-29: "Federation drift detected - peerurlmisconfigured on peer 5". Peer 5 is on Nila: a `discovered`
row for Rosa the card fan-out inserted at 09:41Z, two minutes after Nila federated with EU. Nila and Rosa do not federate with each other.
Measured that day: Nila's worker dialled the row every cycle ("Failed to connect to peer rosa") and check 5 emitted peer_url_misconfigured
for it (and for its twin 'Rosa Regulator', peer 9) at once and every hour after; 11 such rows on six registries, none ever synced.
  1. check 5 judges a row only after a grace period from its registration or approval (FEDERATION_PEER_DRIFT_GRACE_SECONDS, 900);
  2. a discovered row of a trust domain this registry holds no federation with is neither dialled by the sync worker nor judged by check
     5: one predicate, federation_sync.is_peer_unfederated, asked by both;
  3. a federated peer whose URL lacks the mTLS port, past the grace period and never synced, is still drift.
RED before: peer_url_drift_skip and is_peer_unfederated did not exist; check 5 judged every never-synced row at once.
"""
import ast
import datetime as dt
import sys
import types
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentvault_registry.background_tasks import federation_sync as fs  # noqa: E402
from agentvault_registry.background_tasks import license_drift_monitor as ldm  # noqa: E402

NOW = dt.datetime(2026, 11, 29, 18, 41, 37, tzinfo=dt.timezone.utc)
LONG_AGO = NOW - dt.timedelta(hours=9)


def _peer(pid, name, ptype, td, *, base_url=None, registered_at=LONG_AGO, approved_at=None, last_synced_at=None):
    return types.SimpleNamespace(id=pid, name=name, peer_type=ptype, trust_domain=td, status="ACTIVE",
                                 base_url=base_url or f"https://{name.lower().replace(' ', '-')}.theprotocol.cloud",
                                 registered_at=registered_at, approved_at=approved_at, last_synced_at=last_synced_at)


# Nila's peer table, 2026-11-29 18:41Z (the shape the banner came from)
NILA_TD = "nila.theprotocol.cloud"
NILA = [_peer(1, "eu", "frame", "eu.theprotocol.cloud", last_synced_at=NOW - dt.timedelta(seconds=20)),
        _peer(3, "asia", "frame", "asia.theprotocol.cloud", last_synced_at=NOW - dt.timedelta(seconds=20)),
        _peer(2, "amsterdam", "discovered", "eu.theprotocol.cloud"),
        _peer(6, "hochiminh", "discovered", "asia.theprotocol.cloud"),
        _peer(5, "rosa", "discovered", "rosa.theprotocol.cloud"),
        _peer(9, "Rosa Regulator", "discovered", "rosa.theprotocol.cloud")]
ROSA, ROSA_REG, AMSTERDAM = NILA[4], NILA[5], NILA[2]

# EU's: its own two operators, the ASIA frame and ASIA's operators (the control: nothing on EU is unfederated)
EU_TD = "eu.theprotocol.cloud"
EU = [_peer(1, "amsterdam", "cloud_operator", EU_TD, last_synced_at=NOW), _peer(2, "lisbon", "cloud_operator", EU_TD, last_synced_at=NOW),
      _peer(3, "asia", "frame", "asia.theprotocol.cloud", last_synced_at=NOW),
      _peer(7, "hochiminh", "discovered", "asia.theprotocol.cloud"), _peer(8, "shenzhen", "discovered", "asia.theprotocol.cloud")]


# ── 2. one predicate: the rows no dial can reach ────────────────────────────────────────────────────────────────────────────
def test_nilas_rows_for_rosa_are_unfederated():
    assert fs.is_peer_unfederated(ROSA, NILA, NILA_TD) and fs.is_peer_unfederated(ROSA_REG, NILA, NILA_TD)


def test_a_federated_frames_operator_is_not_unfederated_it_is_the_frames():
    assert not fs.is_peer_unfederated(AMSTERDAM, NILA, NILA_TD)
    assert fs.is_peer_frames_operator(AMSTERDAM, NILA)


def test_nothing_on_eu_is_unfederated():
    assert [p.name for p in EU if fs.is_peer_unfederated(p, EU, EU_TD)] == []


def test_an_operator_does_not_dial_a_frame_its_parent_federates_with_and_it_does_not():
    """amsterdam's table: its parent EU and ASIA as frames, the two regulator frames learned through the fan-out."""
    ams = [_peer(1, "EU", "frame", EU_TD), _peer(4, "asia", "frame", "asia.theprotocol.cloud"),
           _peer(6, "lisbon", "discovered", EU_TD), _peer(16, "Rosa Regulator", "discovered", "rosa.theprotocol.cloud"),
           _peer(17, "Nila Regulator", "discovered", NILA_TD)]
    assert [p.name for p in ams if fs.is_peer_unfederated(p, ams, EU_TD)] == ["Rosa Regulator", "Nila Regulator"]


def test_what_the_predicate_does_not_decide():
    own = _peer(20, "sibling", "discovered", NILA_TD)              # a row of this registry's own trust domain
    no_td = _peer(21, "unknown", "discovered", "")
    cloud_op = _peer(22, "op-x", "cloud_operator", "x.theprotocol.cloud")   # written by a provision, never by the fan-out
    rows = NILA + [own, no_td, cloud_op]
    assert not fs.is_peer_unfederated(own, rows, NILA_TD)
    assert not fs.is_peer_unfederated(no_td, rows, NILA_TD)
    assert not fs.is_peer_unfederated(cloud_op, rows, NILA_TD)
    assert not fs.is_peer_unfederated(ROSA, NILA, "")             # this registry's own trust domain unknown: the older path dials


def test_the_sync_worker_asks_the_same_question():
    src = (_SRC / "agentvault_registry" / "background_tasks" / "federation_sync.py").read_text()
    cycle = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_perform_sync_cycle")
    called = {n.func.id for n in ast.walk(cycle) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert {"is_peer_frames_operator", "is_peer_unfederated"} <= called, called


# ── 1. the grace period, and 3. a real misconfiguration still fires ────────────────────────────────────────────────────────
def test_a_row_the_fan_out_inserted_two_minutes_ago_is_not_judged():
    fresh = _peer(30, "newpeer", "cloud_operator", NILA_TD, registered_at=NOW - dt.timedelta(minutes=2))
    assert ldm.peer_url_drift_skip(fresh, NILA + [fresh], now=NOW, own_trust_domain=NILA_TD, grace_seconds=900) == ldm.SKIP_IN_GRACE


def test_the_grace_period_counts_from_the_approval_too():
    approved = _peer(31, "late", "cloud_operator", NILA_TD, registered_at=NOW - dt.timedelta(days=3),
                     approved_at=NOW - dt.timedelta(minutes=5))
    assert ldm.peer_url_drift_skip(approved, NILA + [approved], now=NOW, own_trust_domain=NILA_TD, grace_seconds=900) == ldm.SKIP_IN_GRACE


def test_check_5_skips_nilas_rows_for_rosa_for_the_reason_the_worker_skips_them():
    for p in (ROSA, ROSA_REG):
        assert ldm.peer_url_drift_skip(p, NILA, now=NOW, own_trust_domain=NILA_TD, grace_seconds=900) == ldm.SKIP_UNFEDERATED


def test_a_federated_peer_whose_url_lacks_the_mtls_port_is_still_drift():
    broken = _peer(32, "op-broken", "cloud_operator", NILA_TD, base_url="https://op-broken.nila.theprotocol.cloud",
                   registered_at=NOW - dt.timedelta(hours=2))
    assert ldm.peer_url_drift_skip(broken, NILA + [broken], now=NOW, own_trust_domain=NILA_TD, grace_seconds=900) is None


def test_the_other_reasons_keep_their_answers():
    assert ldm.peer_url_drift_skip(EU[0], EU, now=NOW, own_trust_domain=EU_TD) == ldm.SKIP_SYNCED
    assert ldm.peer_url_drift_skip(AMSTERDAM, NILA, now=NOW, own_trust_domain=NILA_TD) == ldm.SKIP_FRAMES_OPERATOR


def test_the_grace_period_is_a_named_env_default():
    src = (_SRC / "agentvault_registry" / "background_tasks" / "license_drift_monitor.py").read_text()
    assert 'PEER_DRIFT_GRACE_SECONDS = int(os.getenv("FEDERATION_PEER_DRIFT_GRACE_SECONDS", "900"))' in src
    assert ldm.PEER_DRIFT_GRACE_SECONDS == 900 or "FEDERATION_PEER_DRIFT_GRACE_SECONDS" in __import__("os").environ
