"""V0680 80-NS (order gwo_ae8ebbc6cb2e83ed4430e159): a peer this registry only heard of is not a corridor that never answered.

On 2026-11-29 at 21:40Z FederationPeerNeverSynced (critical, `federation_peers_never_synced > 0` for 1 h) fired on all four production
cloud operators. On each, the row is the Rosa regulator frame's: peer_type `discovered`, inserted by the registry-card fan-out on 11-28
at 20:38Z, its 24-hour grace over. The operator holds no federation with rosa.theprotocol.cloud, so nothing there dials it (V0680
80-PD: federation_sync.is_peer_unfederated), and no corridor failed.
  * the reachability report (services/federation_reachability.build_report) gives such a row NOT_DIALLED, "not dialled by design", with
    its own sentence (known from the fan-out only, nothing here dials it), and the gauges read it so: federation_peers_never_synced 0,
    no age series judged, the ratio without it, the row's state series NOT_DIALLED;
  * unchanged: a frame, a cloud operator or a direct peer row that never answered past its grace still counts, and so does a
    discovered row of a trust domain this registry federates with that it dials; a frame's own operator keeps its old sentence.
RED before: the Rosa row read NEVER_SYNCED and federation_peers_never_synced read 1.
"""
import datetime as dt
import math
import sys
import types
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentvault_registry.services import federation_reachability as fr  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)        # build_report reads the real clock; every row is placed relative to it
EU_TD, ASIA_TD, ROSA_TD = "eu.theprotocol.cloud", "asia.theprotocol.cloud", "rosa.theprotocol.cloud"


def _peer(pid, name, ptype, td, *, registered=NOW - dt.timedelta(days=80), synced=NOW - dt.timedelta(seconds=30), status="ACTIVE"):
    return types.SimpleNamespace(id=pid, name=name, peer_type=ptype, trust_domain=td, status=status,
                                 base_url=f"https://{name.lower().replace(' ', '-')}.theprotocol.cloud", spiffe_id=None,
                                 registered_at=registered, last_synced_at=synced, last_sync_attempt_at=None,
                                 last_sync_error=None, consecutive_sync_failures=0)


def _amsterdam():
    """amsterdam's table on 2026-11-29 (cloud-op-amsterdam-db): EU and ASIA as frames, the frames' operators lisbon, hochiminh and
    shenzhen, and the two regulator frames' rows the fan-out inserted (Rosa's 25 h ago, its grace over; Nila's 12 h ago)."""
    return [_peer(1, "EU", "frame", EU_TD), _peer(4, "asia", "frame", ASIA_TD),
            _peer(6, "lisbon", "discovered", EU_TD, synced=NOW - dt.timedelta(days=1)),
            _peer(7, "hochiminh", "discovered", ASIA_TD, synced=NOW - dt.timedelta(days=1)),
            _peer(8, "shenzhen", "discovered", ASIA_TD, synced=NOW - dt.timedelta(days=1)),
            _peer(16, "Rosa Regulator", "discovered", ROSA_TD, registered=NOW - dt.timedelta(hours=25, minutes=2), synced=None),
            _peer(17, "Nila Regulator", "discovered", "nila.theprotocol.cloud", registered=NOW - dt.timedelta(hours=11, minutes=56),
                  synced=None)]


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self.rows)


class _Db:
    """The one read build_report makes, `select(PeerRegistry)`, answered from a table."""
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, _stmt):
        return _Rows(self.rows)


class _Gauge:
    def __init__(self):
        self.values = {}

    def labels(self, **kw):
        key = tuple(sorted(kw.items()))
        gauge = self

        class _Child:
            def set(self, v):
                gauge.values[key] = v
        return _Child()

    def set(self, v):
        self.values[()] = v


@pytest.fixture
def gauges(monkeypatch):
    g = types.SimpleNamespace(age=_Gauge(), state=_Gauge(), ratio=_Gauge(), never=_Gauge())
    monkeypatch.setattr(fr, "_PROM", True)
    monkeypatch.setattr(fr, "PEER_LAST_SYNC_AGE", g.age, raising=False)
    monkeypatch.setattr(fr, "PEER_STATE", g.state, raising=False)
    monkeypatch.setattr(fr, "PEERS_REACHABLE_RATIO", g.ratio, raising=False)
    monkeypatch.setattr(fr, "PEERS_NEVER_SYNCED", g.never, raising=False)
    monkeypatch.setattr(fr, "_AGE_SERIES", {})
    monkeypatch.setattr(fr, "_STATE_SERIES", {})
    return g


async def _report(rows, own_td, monkeypatch, **kw):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", own_td)
    return await fr.build_report(_Db(rows), include_ok=True, **kw)


def _row(report, name):
    return next(c for c in report["peers"] if c["peer"] == name)


# ── 1. the operators' shape ────────────────────────────────────────────────────────────────────────────────────────────────
async def test_a_regulator_row_the_operator_only_heard_of_is_not_counted(gauges, monkeypatch):
    rep = await _report(_amsterdam(), EU_TD, monkeypatch)
    rosa = _row(rep, "Rosa Regulator")
    assert rosa["state"] == fr.STATE_NOT_DIALLED and rosa["severity"] == "info", rosa
    assert rosa["diagnosis"] == "not dialled by design" and rosa["not_dialled_why"] == fr.NOT_DIALLED_UNFEDERATED
    assert "card fan-out" in rosa["remedy"] and "nothing here dials it" in rosa["remedy"] and ROSA_TD in rosa["remedy"]
    assert rep["counts"].get(fr.STATE_NEVER_SYNCED, 0) == 0 and rep["findings"] == [], rep["counts"]
    assert gauges.never.values[()] == 0.0                                         # federation_peers_never_synced: what the alert reads
    assert gauges.state.values[(("diagnosis", "not dialled by design"), ("peer", "Rosa Regulator"), ("state", "NOT_DIALLED"))] == 1
    assert math.isnan(gauges.age.values[(("peer", "Rosa Regulator"), ("peer_type", "discovered"))])   # not judged as a corridor
    assert rep["peers_active"] == 2 and rep["reachable"] == 2 and gauges.ratio.values[()] == 1.0   # the two frames, both answering


async def test_the_nila_row_inside_its_grace_is_not_pending_either_it_is_never_dialled(gauges, monkeypatch):
    rep = await _report(_amsterdam(), EU_TD, monkeypatch)
    assert _row(rep, "Nila Regulator")["state"] == fr.STATE_NOT_DIALLED
    assert rep["peers_pending"] == 0 and rep["peers_not_dialled"] == 5               # three frames' operators, two regulators


async def test_a_frames_own_operator_keeps_its_own_sentence(gauges, monkeypatch):
    rep = await _report(_amsterdam(), EU_TD, monkeypatch)
    lisbon = _row(rep, "lisbon")
    assert lisbon["state"] == fr.STATE_NOT_DIALLED and lisbon["not_dialled_why"] == fr.NOT_DIALLED_FRAMES_OPERATOR
    assert "federated frame's own operator" in lisbon["remedy"]


# ── 2. what still counts ───────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ptype,td", [("frame", ROSA_TD), ("cloud_operator", EU_TD), ("direct_peer", "partner.example")])
async def test_a_frame_operator_or_direct_peer_that_never_answered_still_counts(gauges, monkeypatch, ptype, td):
    rows = _amsterdam() + [_peer(30, "silent", ptype, td, registered=NOW - dt.timedelta(days=3), synced=None)]
    rep = await _report(rows, EU_TD, monkeypatch)
    assert _row(rep, "silent")["state"] == fr.STATE_NEVER_SYNCED
    assert gauges.never.values[()] == 1.0 and [f["peer"] for f in rep["findings"]] == ["silent"]


async def test_a_discovered_row_of_a_trust_domain_this_registry_federates_with_and_dials_still_counts(gauges, monkeypatch):
    """EU's own trust domain (a registry of it EU learned of but did not provision): EU dials it, so its silence is a finding."""
    eu = [_peer(1, "amsterdam", "cloud_operator", EU_TD), _peer(3, "asia", "frame", ASIA_TD),
          _peer(9, "op-new", "discovered", EU_TD, registered=NOW - dt.timedelta(days=2), synced=None)]
    rep = await _report(eu, EU_TD, monkeypatch)
    assert _row(rep, "op-new")["state"] == fr.STATE_NEVER_SYNCED and gauges.never.values[()] == 1.0


async def test_the_rosa_row_counts_where_the_registry_does_federate_with_rosa(gauges, monkeypatch):
    """The same discovered row on a registry that holds a frame row for rosa's trust domain is that frame's operator, not a stranger."""
    rows = _amsterdam() + [_peer(40, "rosa-frame", "frame", ROSA_TD)]
    rep = await _report(rows, EU_TD, monkeypatch)
    assert _row(rep, "Rosa Regulator")["not_dialled_why"] == fr.NOT_DIALLED_FRAMES_OPERATOR


def test_classify_without_a_reason_reads_as_before():
    c = fr.classify(_amsterdam()[2], NOW, not_dialled=True)
    assert c["state"] == fr.STATE_NOT_DIALLED and c["not_dialled_why"] == fr.NOT_DIALLED_FRAMES_OPERATOR
    assert "federated frame's own operator" in c["remedy"]
    assert fr.classify(_amsterdam()[0], NOW)["not_dialled_why"] is None
