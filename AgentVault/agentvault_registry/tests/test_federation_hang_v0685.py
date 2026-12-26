"""V0685 85-HG: a federation peer that HANGS (accepts the connection, never answers) shows, and does not stall the sync.

Measured by the network suite (sessionlogs2026/orders_v0685/V0685_NS_FINDINGS.md, F17 and F20): one frame's federation door was
paused for eight minutes. Every other frame lost one sync timeout per back-off period (30 s on the sandbox frames, 60 s on a
runner frame, against a 30 s interval), nothing alerted, and `federation_peer_state` read OK on every frame the whole time.
What this file pins, one claim per group:

  1. THE PER-PEER TIMEOUT FOLLOWS THE INTERVAL. A constant 30 s was one whole interval on a frame that runs a 30 s one.
     The default is a third of the interval (5-30 s), the old 30 s on a long interval, and the environment names it outright.
  2. A TIMEOUT IS ASKED ONCE. The watermark probe's fail-open swallowed a timeout and fell through to the page pull, which timed
     out again: 60 s on a runner frame. A peer that answers badly is still asked again; one that does not answer is not.
  3. A TIMEOUT IS WRITTEN WHERE THE GAUGE READS IT. The sync's timeout path returned False and wrote nothing on the peer's row,
     so a hanging peer stayed OK until its last answer was six hours old. The row now carries the mark, classify() reads it, and
     the peer-state gauge says UNREACHABLE / timeout until the peer answers. A timeout the fan-out helpers record, and every
     other failure, keep the three-failure rule: nothing changes for a peer that answers.
  4. THE COUNTER AND THE INTERVAL THE ALERTS READ EXIST, the counter opened at zero for every peer (increase() cannot see a series
     first scraped at 1), and the last-cycle gauge is the leader's latest write, not a multiprocess maximum (F20).

Each test is red on the base (AgentVault main d05c824a8) except the ones named controls, and carries a mutation in the hand-in.
"""
from __future__ import annotations

import datetime
import inspect
import sys
import types
from pathlib import Path

import httpx
import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from prometheus_client import REGISTRY  # noqa: E402

from agentvault_registry.background_tasks import federation_sync as fs  # noqa: E402
from agentvault_registry.services import federation_reachability as fr  # noqa: E402

_REAL_PEER_CLIENT = fs.peer_reader.client  # the fixture below swaps the reader's client factory for a scripted one

TIMEOUT_TEXT = f"{fr.SYNC_TIMEOUT_MARK} no answer within 10 s"


def _row(*, failures=0, error=None, synced_ago_s=30.0, registered_ago_h=240.0, status="ACTIVE", name="x72a", pid=7):
    now = datetime.datetime.now(datetime.timezone.utc)
    return types.SimpleNamespace(
        id=pid, name=name, peer_type="frame", trust_domain=f"{name}.example", status=status,
        base_url=f"https://{name}.example:8443", spiffe_id=None,
        last_synced_at=(now - datetime.timedelta(seconds=synced_ago_s)) if synced_ago_s is not None else None,
        last_sync_attempt_at=None, last_sync_error=error, consecutive_sync_failures=failures,
        registered_at=now - datetime.timedelta(hours=registered_ago_h),
    )


# ── 1. the per-peer timeout follows the interval ──────────────────────────────────────────────────────────────────

def test_the_default_timeout_is_a_third_of_a_short_interval():
    assert fs.peer_sync_timeout_seconds(30, {}) == 10.0
    assert fs.peer_sync_timeout_seconds(30, {}) < 30 / 2, "one hanging peer must cost the others less than a cycle"
    assert fs.peer_sync_timeout_seconds(45, {}) == 15.0


def test_a_long_interval_keeps_the_old_thirty_second_cap():
    # CONTROL for "nothing changes": a frame on the source default (600 s) or on 300 s read 30 s before and reads it now.
    for interval in (90, 300, 600, 3600):
        assert fs.peer_sync_timeout_seconds(interval, {}) == 30.0, interval


def test_a_very_short_interval_is_floored():
    assert fs.peer_sync_timeout_seconds(6, {}) == 5.0
    assert fs.peer_sync_timeout_seconds(1, {}) == 5.0


def test_the_environment_names_the_timeout_outright():
    assert fs.peer_sync_timeout_seconds(30, {"FEDERATION_SYNC_PEER_TIMEOUT_SECONDS": "7.5"}) == 7.5
    assert fs.peer_sync_timeout_seconds(600, {"FEDERATION_SYNC_PEER_TIMEOUT_SECONDS": "12"}) == 12.0


@pytest.mark.parametrize("bad", ["0", "-3", "abc", "nan", "inf", " "])
def test_an_environment_value_that_is_not_a_number_of_seconds_is_ignored(bad):
    assert fs.peer_sync_timeout_seconds(30, {"FEDERATION_SYNC_PEER_TIMEOUT_SECONDS": bad}) == 10.0


@pytest.mark.parametrize("junk", [None, "x", 0, -5, float("nan"), float("inf")])
def test_an_interval_that_is_not_a_positive_number_reads_as_the_source_default(junk):
    assert fs.peer_sync_timeout_seconds(junk, {}) == 30.0


def test_the_worker_takes_its_timeout_from_its_interval(monkeypatch):
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "30")
    monkeypatch.delenv("FEDERATION_SYNC_PEER_TIMEOUT_SECONDS", raising=False)
    w = fs.FederationSyncWorker()
    assert w.sync_interval == 30 and w.httpx_timeout == 10.0


def test_the_worker_on_a_long_interval_is_unchanged(monkeypatch):
    # CONTROL: nothing changes for a frame whose interval is long.
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "600")
    monkeypatch.delenv("FEDERATION_SYNC_PEER_TIMEOUT_SECONDS", raising=False)
    assert fs.FederationSyncWorker().httpx_timeout == 30.0


# ── 3. a timeout is written where the gauge reads it ──────────────────────────────────────────────────────────────

def test_a_peer_whose_newest_sync_ended_at_the_timeout_is_not_ok():
    c = fr.classify(_row(failures=1, error=TIMEOUT_TEXT))
    assert c["state"] == fr.STATE_UNREACHABLE
    assert c["diagnosis"] == "timeout" and c["severity"] == "warning"


def test_the_mark_reads_as_a_timeout_in_the_diagnosis():
    assert fr.diagnose(TIMEOUT_TEXT)["diagnosis"] == "timeout"


def test_a_peer_that_answers_stays_ok():
    # CONTROL: no failure on the row.
    assert fr.classify(_row(failures=0, error=None))["state"] == fr.STATE_OK


def test_a_timeout_text_with_no_failure_counted_is_not_a_finding():
    # CONTROL: an answer clears the count; the text alone, with nothing counted, is a stale string.
    assert fr.classify(_row(failures=0, error=TIMEOUT_TEXT))["state"] == fr.STATE_OK


def test_a_timeout_the_fan_out_helpers_record_keeps_the_three_failure_rule():
    # CONTROL: one slow discovery query is not a corridor that stopped answering.
    one = fr.classify(_row(failures=1, error="ReadTimeout: timed out"))
    assert one["state"] == fr.STATE_OK
    assert fr.classify(_row(failures=fr.UNREACHABLE_FAILURES, error="ReadTimeout: timed out"))["state"] == fr.STATE_UNREACHABLE


def test_any_other_single_failure_keeps_the_three_failure_rule():
    # CONTROL
    assert fr.classify(_row(failures=1, error="HTTP 500 from the peer"))["state"] == fr.STATE_OK
    assert fr.classify(_row(failures=2, error="HTTP 500 from the peer"))["state"] == fr.STATE_OK


def test_stale_and_never_synced_still_win_over_the_timeout_mark():
    # CONTROL: the order of the rules did not change.
    assert fr.classify(_row(failures=1, error=TIMEOUT_TEXT, synced_ago_s=7 * 3600))["state"] == fr.STATE_STALE
    assert fr.classify(_row(failures=1, error=TIMEOUT_TEXT, synced_ago_s=None))["state"] == fr.STATE_NEVER_SYNCED


class _Db:
    def __init__(self, row):
        self.row = row

    async def execute(self, _stmt):
        row = self.row
        return types.SimpleNamespace(scalar_one_or_none=lambda: row)

    async def commit(self):
        return None

    async def rollback(self):
        return None


async def test_the_next_answer_clears_the_mark():
    row = _row(failures=0, error=None)
    db = _Db(row)
    await fr.record_outcome(db, row.id, ok=False, error=TIMEOUT_TEXT)
    assert fr.classify(row)["state"] == fr.STATE_UNREACHABLE
    await fr.record_outcome(db, row.id, ok=True)
    assert fr.classify(row)["state"] == fr.STATE_OK and row.last_sync_error is None


def _state_sample(peer, state, diagnosis):
    return REGISTRY.get_sample_value("federation_peer_state", {"peer": peer, "state": state, "diagnosis": diagnosis})


def test_the_peer_state_gauge_says_unreachable_timeout_for_a_peer_that_timed_out():
    fr.publish_metrics({"peers": [fr.classify(_row(failures=1, error=TIMEOUT_TEXT, name="hg-hung"))]})
    assert _state_sample("hg-hung", "UNREACHABLE", "timeout") == 1.0
    assert not _state_sample("hg-hung", "OK", "none"), "the peer still reads OK beside the timeout"
    # it answers: the same peer's series moves back
    fr.publish_metrics({"peers": [fr.classify(_row(failures=0, error=None, name="hg-hung"))]})
    assert _state_sample("hg-hung", "UNREACHABLE", "timeout") == 0.0
    assert _state_sample("hg-hung", "OK", "none") == 1.0


# ── 2. a timeout is asked once ────────────────────────────────────────────────────────────────────────────────────

class _Client:
    """httpx.AsyncClient with a scripted answer per GET; every dial is kept."""

    script = []        # a list of Exceptions to raise or httpx.Responses to return, consumed in order
    dials = []
    configs = []

    def __init__(self, **cfg):
        type(self).configs.append(cfg)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, **kw):
        type(self).dials.append(url)
        step = type(self).script.pop(0) if type(self).script else httpx.ReadTimeout("no answer")
        if isinstance(step, Exception):
            raise step
        return step


@pytest.fixture
def hung(monkeypatch):
    """One peer, its sync driven for real up to the HTTP client; the client, the backoff store and the row writer are the stubs."""
    from agentvault_registry.routers import teg_integration as ti

    _Client.script, _Client.dials, _Client.configs = [], [], []
    noted, recorded = [], []

    async def _no_backoff(name):
        return None

    async def _refusal(name, reason):
        noted.append((name, reason))

    async def _noop(*a, **k):
        return None

    async def _record(db, peer_id, *, ok, error=None):
        recorded.append({"peer_id": peer_id, "ok": ok, "error": error})

    async def _seen(name):
        return "v1"

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(fs.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda u: u)
    monkeypatch.setattr(fs.svid_client, "get_client_cert_config", lambda **kw: {"verify": False})
    monkeypatch.setattr(fs, "_card_pull_backoff_reason", _no_backoff)
    monkeypatch.setattr(fs, "_note_card_pull_refusal", _refusal)
    monkeypatch.setattr(fs, "_clear_card_pull_backoff", _noop)
    monkeypatch.setattr(fs, "_watermark_enabled", lambda: True)
    monkeypatch.setattr(fs, "_last_export_version", _seen)
    monkeypatch.setattr(fs, "AsyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(fr, "record_outcome", _record)
    monkeypatch.setenv("FEDERATION_SYNC_INTERVAL_SECONDS", "30")
    monkeypatch.delenv("FEDERATION_SYNC_PEER_TIMEOUT_SECONDS", raising=False)
    return types.SimpleNamespace(noted=noted, recorded=recorded, worker=fs.FederationSyncWorker())


def _counter(peer):
    return REGISTRY.get_sample_value("federation_sync_peer_timeouts_total", {"registry": fs._fed_registry_label(), "peer": peer}) or 0.0


async def test_a_watermark_timeout_is_one_request_not_two(hung):
    peer = _row(name="hg-wm", synced_ago_s=10.0)
    assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
    assert [u.rsplit("/", 1)[1] for u in _Client.dials] == ["sync-watermark"], \
        "the page pull asked the dead door a second time after the watermark probe timed out"


async def test_a_watermark_that_answers_badly_still_falls_through_to_the_page_pull(hung):
    # CONTROL: fail-open stays for a peer that answers (404 on an older release), only a timeout is final.
    _Client.script = [httpx.Response(404, json={}), httpx.ReadTimeout("no answer")]
    peer = _row(name="hg-404", synced_ago_s=10.0)
    assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
    ends = [u.split("/api/v1/federation/")[1].split("?")[0] for u in _Client.dials]
    assert ends == ["sync-watermark", "agent-cards"]


async def test_a_page_pull_timeout_is_noted_like_a_watermark_timeout(hung):
    peer = _row(name="hg-page", synced_ago_s=None)         # never synced: no watermark probe, the page pull is the first dial
    assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
    assert [u.split("/api/v1/federation/")[1].split("?")[0] for u in _Client.dials] == ["agent-cards"]
    assert [r["ok"] for r in hung.recorded] == [False]


async def test_the_timeout_is_written_on_the_peer_and_counted(hung):
    peer = _row(name="hg-rec", pid=41, synced_ago_s=10.0)
    before = _counter("hg-rec")
    assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
    assert len(hung.recorded) == 1
    rec = hung.recorded[0]
    assert rec["peer_id"] == 41 and rec["ok"] is False and rec["error"].startswith(fr.SYNC_TIMEOUT_MARK)
    assert "10 s" in rec["error"], "the text names the timeout the peer was given"
    assert _counter("hg-rec") == before + 1.0
    assert hung.noted == [("hg-rec", "unreachable")], "the card-pull back-off that was there is still armed"


async def test_the_http_client_is_built_with_the_shortened_timeout(hung):
    await hung.worker._sync_with_peer(_row(name="hg-cfg", synced_ago_s=10.0), "spiffe://me")
    assert _Client.configs and _Client.configs[0]["timeout"] == 10.0


async def test_a_peer_that_answers_is_not_written_to_and_not_counted(hung):
    # CONTROL: a watermark that says "nothing newer" is an answer; no failure, no timeout, one request.
    old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).isoformat()
    _Client.script = [httpx.Response(200, json={"max_updated_at": old, "export_version": "v1"})]
    peer = _row(name="hg-ok", synced_ago_s=10.0)
    before = _counter("hg-ok")
    assert await hung.worker._sync_with_peer(peer, "spiffe://me") == "watermark"
    assert [r for r in hung.recorded if r["ok"] is False] == []
    assert _counter("hg-ok") == before and len(_Client.dials) == 1


# ── 4. the counter and the interval the alerts read ───────────────────────────────────────────────────────────────

def test_the_cycle_opens_every_peers_timeout_series_at_zero_and_says_the_interval():
    fs._publish_sync_shape("hg-reg", 30, ["hg-a", "hg-b", None, "x" * 200])
    for peer in ("hg-a", "hg-b", "unknown", "x" * 64):
        assert REGISTRY.get_sample_value("federation_sync_peer_timeouts_total", {"registry": "hg-reg", "peer": peer}) == 0.0, peer
    assert REGISTRY.get_sample_value("federation_sync_interval_seconds", {"registry": "hg-reg"}) == 30.0


def test_publishing_the_shape_again_never_resets_a_count():
    fs._publish_sync_shape("hg-reg2", 30, ["hg-c"])
    fs.FEDERATION_SYNC_PEER_TIMEOUTS_TOTAL.labels(registry="hg-reg2", peer="hg-c").inc()
    fs._publish_sync_shape("hg-reg2", 30, ["hg-c"])
    assert REGISTRY.get_sample_value("federation_sync_peer_timeouts_total", {"registry": "hg-reg2", "peer": "hg-c"}) == 1.0


def test_the_cycle_publishes_the_shape_before_it_syncs():
    src = inspect.getsource(fs.FederationSyncWorker._perform_sync_cycle)
    assert "_publish_sync_shape(registry_label, self.sync_interval" in src
    assert src.index("_publish_sync_shape(") < src.index("asyncio.gather(*tasks"), "the series must exist before the first timeout"


def test_the_last_cycle_gauge_is_the_leaders_latest_not_a_multiprocess_maximum():
    assert fs.FEDERATION_SYNC_LAST_CYCLE_DURATION_MS._multiprocess_mode == "livemostrecent"


def test_the_interval_gauge_is_a_constant_of_the_process():
    assert fs.FEDERATION_SYNC_INTERVAL_SECONDS._multiprocess_mode == "max"


async def test_a_real_hanging_peer_is_dialled_once_and_costs_one_timeout(hung, monkeypatch):
    """The F17 fault itself with the real httpx client: a socket that accepts the connection and never answers.

    Before 85-HG the watermark probe's timeout fell through to the page pull, so the peer was dialled twice and the
    sync cost two timeouts; now it is dialled once. The per-peer timeout is shortened here only to keep the test fast."""
    import asyncio
    import time

    monkeypatch.setattr(fs.peer_reader, "client", _REAL_PEER_CLIENT)
    accepted, held = [], []

    async def _hang(reader, writer):
        accepted.append(1)
        held.append(writer)
        await asyncio.sleep(30)

    server = await asyncio.start_server(_hang, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    hung.worker.httpx_timeout = 0.7
    peer = _row(name="hg-real", synced_ago_s=10.0)
    peer.base_url = f"http://127.0.0.1:{port}"
    before = _counter("hg-real")
    started = time.monotonic()
    try:
        assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
        took = time.monotonic() - started
    finally:
        for w in held:
            w.close()
        server.close()
    assert len(accepted) == 1, f"the hanging peer was dialled {len(accepted)} times in one sync"
    assert 0.6 < took < 1.5, f"one timeout of 0.7 s expected, the sync took {took:.2f} s"
    assert _counter("hg-real") == before + 1
    assert len(hung.recorded) == 1 and hung.recorded[0]["ok"] is False
    assert hung.recorded[0]["error"].startswith(fr.SYNC_TIMEOUT_MARK)
