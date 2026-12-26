"""V0686 86-PJ point 1 (order gwo_1c4a4be14e79e860e5ba6288): a frame of a partner root is judged by its registry card.

Measured on both sandbox frames at 11:53Z: FederationPeerNeverSynced (critical) fired on the partner test network's rows. Nothing was
wrong with the corridor. A partner is not a member of this federation: the agent-card feed and the discovery query are outside its
treaty (core/mtls_auth.PARTNER_FEDERATION_ROUTES), so asking them is answered 403 by design, the row never got `last_synced_at`, and
24 hours after it was made it read NEVER_SYNCED.

  * the discovery fan-out (federation_helper.query_all_peers) does not ask a partner's member route, and writes nothing on its row;
  * the registry card read of the sync cycle (the one route the treaty always gives a partner) is the row's outcome: an accepted card,
    or a 304, is an answer (`last_synced_at`, the failure count back to 0); a card that was not read, or not accepted, is a failure
    with its own words; a row that is not a partner's records nothing there (its sync does);
  * the report says it in words: a partner whose card has stopped answering says so and what to do (not the member routes' 403),
    a refused card says that, a draining treaty reads OK with its wind-down sentence, a partner that never read once says that;
    the gauges follow the same state (a partner whose card answers is OK, never_synced 0).
RED before: the fan-out asked the partner (a 403 recorded as a failed corridor), the card read wrote nothing on the row, a partner
row read NEVER_SYNCED with a remedy about the member routes.
"""
import datetime as dt
import sys
import types
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentvault_registry import federation_helper as fh  # noqa: E402
from agentvault_registry.background_tasks import federation_sync as fs  # noqa: E402
from agentvault_registry.services import federation_reachability as fr  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
PTN_TD = "ptn.example.org"


def _peer(pid, name, ptype, td, *, licence_state=None, registered=NOW - dt.timedelta(days=3), synced=None, attempted=None, failures=0,
          error=None, status="ACTIVE"):
    return types.SimpleNamespace(id=pid, name=name, peer_type=ptype, trust_domain=td, status=status, licence_state=licence_state,
                                 base_url=f"https://{name.lower().replace(' ', '-')}.example.org", spiffe_id=None,
                                 registered_at=registered, last_synced_at=synced, last_sync_attempt_at=attempted,
                                 last_sync_error=error, consecutive_sync_failures=failures)


# ── the report ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_predicate_reads_the_type_and_the_verdict():
    assert fr.is_partner_corridor(_peer(1, "p", "partner", PTN_TD))
    assert fr.is_partner_corridor(_peer(1, "p", "frame", PTN_TD, licence_state="partner"))        # verdict before a cycle typed the row
    assert fr.is_partner_corridor(_peer(1, "p", "frame", PTN_TD, licence_state="draining"))
    assert not fr.is_partner_corridor(_peer(1, "f", "frame", "eu.example.org", licence_state="valid"))
    assert not fr.is_partner_corridor(_peer(1, "f", "frame", "eu.example.org"))
    assert not fr.is_partner_corridor(_peer(1, "o", "cloud_operator", "eu.example.org"))


def test_a_partner_whose_card_answers_is_ok_and_names_no_member_route():
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, synced=NOW - dt.timedelta(seconds=40), attempted=NOW))
    assert row["state"] == fr.STATE_OK and row["severity"] == "ok"
    assert row["judged_by"] == "registry card" and row["treaty"] == "active"
    assert row["diagnosis"] is None and row["remedy"] is None


def test_a_partner_that_never_read_once_says_so_and_does_not_blame_the_member_routes():
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, registered=NOW - dt.timedelta(days=2)))
    assert row["state"] == fr.STATE_NEVER_SYNCED
    assert row["diagnosis"] == "card never read"
    assert "registry card" in row["remedy"] and "member routes are not asked of a partner" in row["remedy"]


def test_a_partner_whose_card_stopped_answering_says_what_to_do():
    err = f"{fr.PARTNER_CARD_READ} ConnectTimeout: timed out"
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, synced=NOW - dt.timedelta(minutes=20), attempted=NOW, failures=4, error=err))
    assert row["state"] == fr.STATE_UNREACHABLE
    assert row["diagnosis"] == "card read not answered"
    assert "stopped answering its card" in row["remedy"] and "Ask the partner's operator" in row["remedy"]
    assert "stay as they are" in row["remedy"] and "ConnectTimeout" in row["remedy"]
    assert row["last_sync_error"] == err


def test_a_partner_whose_card_is_refused_says_so():
    err = f"{fr.PARTNER_CARD_READ} HTTP 403"
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, synced=NOW - dt.timedelta(minutes=20), attempted=NOW, failures=3, error=err))
    assert row["state"] == fr.STATE_UNREACHABLE
    assert row["diagnosis"] == "card read refused"
    assert "ended the treaty on its side" in row["remedy"] and "HTTP 403" in row["remedy"]


def test_a_partner_that_answered_long_ago_reads_stale_in_its_own_words():
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, synced=NOW - dt.timedelta(hours=9), attempted=NOW))
    assert row["state"] == fr.STATE_STALE and row["diagnosis"] == "card read not answered"


def test_a_draining_treaty_reads_ok_with_its_wind_down_sentence():
    row = fr.classify(_peer(1, "Partner Hub", "partner", PTN_TD, licence_state="draining", synced=NOW - dt.timedelta(seconds=40), attempted=NOW))
    assert row["state"] == fr.STATE_OK and row["treaty"] == "draining"
    assert row["diagnosis"] == "treaty draining"
    assert "winding down" in row["remedy"] and "no new swap or payment starts" in row["remedy"]


def test_other_rows_read_as_before():
    never = fr.classify(_peer(1, "Lisbon", "cloud_operator", "eu.example.org", registered=NOW - dt.timedelta(days=2)))
    assert never["state"] == fr.STATE_NEVER_SYNCED
    assert never["judged_by"] is None and never["treaty"] is None
    assert "Check that federation_sync considers it syncable" in never["remedy"]
    down = fr.classify(_peer(2, "Lisbon", "cloud_operator", "eu.example.org", synced=NOW - dt.timedelta(minutes=20), attempted=NOW,
                             failures=4, error="HTTP 403 forbidden"))
    assert down["diagnosis"] == "forbidden"            # a member's 403 is still a finding: its feed is a route it must answer


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self.rows)


class _Db:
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


@pytest.mark.asyncio
async def test_the_gauges_follow_the_card_read(monkeypatch):
    never, ratio = _Gauge(), _Gauge()
    monkeypatch.setattr(fr, "PEERS_NEVER_SYNCED", never, raising=False)
    monkeypatch.setattr(fr, "PEERS_REACHABLE_RATIO", ratio, raising=False)
    monkeypatch.setattr(fr, "PEER_LAST_SYNC_AGE", _Gauge(), raising=False)
    monkeypatch.setattr(fr, "PEER_STATE", _Gauge(), raising=False)
    monkeypatch.setattr(fr, "_PROM", True, raising=False)
    rows = [_peer(1, "EU", "frame", "eu.example.org", synced=NOW - dt.timedelta(seconds=30)),
            _peer(2, "Partner Hub", "partner", PTN_TD, registered=NOW - dt.timedelta(days=3), synced=NOW - dt.timedelta(seconds=40), attempted=NOW)]
    report = await fr.build_report(_Db(rows), include_ok=True)
    assert report["counts"].get(fr.STATE_NEVER_SYNCED, 0) == 0 and report["reachable"] == 2
    assert never.values[()] == 0 and ratio.values[()] == 1.0
    assert "judged by its registry card" in report["definition"]


# ── the discovery fan-out asks no partner ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_fan_out_asks_no_partner_and_records_nothing_on_its_row(monkeypatch):
    rows = [_peer(1, "EU", "frame", "eu.example.org"), _peer(2, "Partner Hub", "partner", PTN_TD),
            _peer(3, "Hub Two", "frame", PTN_TD, licence_state="draining")]     # a verdict before the row was typed
    asked, recorded = [], []

    async def _query(peer, **kw):
        asked.append(peer.name)
        kw["outcomes"][peer.id] = (True, None)
        return []

    async def _record(db, peer_id, *, ok, error=None):
        recorded.append((peer_id, ok))

    async def _report(db, include_ok=False):
        return {}
    monkeypatch.setattr(fh, "query_peer_registry", _query)
    monkeypatch.setattr(fh.svid_client, "is_initialized", lambda: True)
    monkeypatch.setattr(fr, "record_outcome", _record)
    monkeypatch.setattr(fr, "build_report", _report)
    await fh.query_all_peers(_Db(rows), search="x")
    assert asked == ["EU"], f"a partner was asked a member route: {asked}"
    assert recorded == [(1, True)]


# ── the card read is the partner's outcome ────────────────────────────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.content = b"{}"
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


@pytest.fixture
def card_read(monkeypatch):
    """The worker's _sync_registry_card run whole against one answer; the outcomes the row recorded are returned."""
    from agentvault_registry.crud import crud_peer_registry
    from agentvault_registry.routers import teg_integration
    from agentvault_registry.services import registry_card_validator
    recorded, plan = [], {}

    class _Client:
        def __init__(self, **_cfg):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, url):
            if plan.get("raise"):
                raise plan["raise"]
            return plan["resp"]

    class _Session:
        async def __aenter__(self):
            return types.SimpleNamespace()

        async def __aexit__(self, *_a):
            return False

    async def _upsert(db, peer_id, card, **kw):
        return None

    async def _record(db, peer_id, *, ok, error=None):
        recorded.append((peer_id, ok, error))
    monkeypatch.setattr(fs.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    monkeypatch.setattr(fs, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(crud_peer_registry, "upsert_registry_card_from_peer", _upsert)
    monkeypatch.setattr(teg_integration, "_to_registry_dialable_url", lambda u: u)
    monkeypatch.setattr(fr, "record_outcome", _record)
    monkeypatch.setattr(registry_card_validator, "validate_and_normalize",
                        lambda card, *_a, **_k: (None if card.get("invalid") else {"identity": {"trust_domain": PTN_TD}, "visual": {}}))
    for k in ("FEDERATION_INGEST_FAIL_CLOSED", "STOCK_CARD_SYNC_ENABLED", "OPERATOR_DID"):
        monkeypatch.delenv(k, raising=False)
    worker = object.__new__(fs.FederationSyncWorker)

    async def run(peer, resp=None, raising=None):
        recorded.clear()
        plan["resp"], plan["raise"] = resp, raising
        await worker._sync_registry_card(peer, {}, {})
        return list(recorded)
    return run


def _card_peer(ptype="partner", **kw):
    p = _peer(7, "Partner Hub", ptype, PTN_TD, **kw)
    p.card_etag, p.cached_registry_card, p.card_signature_verified, p.card_signature_kid = None, None, False, None
    return p


@pytest.mark.asyncio
async def test_an_accepted_card_is_an_answer(card_read):
    got = await card_read(_card_peer(), _Resp(200, {"identity": {}}, {"etag": '"abc"'}))
    assert got == [(7, True, None)]


@pytest.mark.asyncio
async def test_a_304_is_an_answer(card_read):
    got = await card_read(_card_peer(), _Resp(304))
    assert got == [(7, True, None)]


@pytest.mark.asyncio
async def test_a_refused_card_read_is_a_failure_with_its_words(card_read):
    got = await card_read(_card_peer(), _Resp(403))
    assert got == [(7, False, "registry card read: HTTP 403")]


@pytest.mark.asyncio
async def test_a_card_read_that_timed_out_is_a_failure(card_read):
    import httpx
    got = await card_read(_card_peer(), raising=httpx.ConnectTimeout("timed out"))
    assert len(got) == 1 and got[0][:2] == (7, False)
    assert got[0][2].startswith("registry card read: ConnectTimeout")


@pytest.mark.asyncio
async def test_an_answer_that_is_not_json_and_a_card_that_does_not_validate_are_failures(card_read):
    assert await card_read(_card_peer(), _Resp(200, None)) == [(7, False, "registry card read: the answer is not JSON")]
    assert await card_read(_card_peer(), _Resp(200, {"invalid": True})) == [(7, False, "registry card read: the card did not validate")]


@pytest.mark.asyncio
async def test_a_member_row_records_nothing_from_its_card_read(card_read):
    for ptype in ("frame", "cloud_operator", "direct_peer", "discovered"):
        assert await card_read(_card_peer(ptype), _Resp(200, {"identity": {}}, {"etag": '"abc"'})) == [], ptype
        assert await card_read(_card_peer(ptype), _Resp(403)) == [], ptype


@pytest.mark.asyncio
async def test_a_row_typed_frame_with_a_partner_verdict_is_judged_the_same_way(card_read):
    got = await card_read(_card_peer("frame", licence_state="partner"), _Resp(403))
    assert got == [(7, False, "registry card read: HTTP 403")]
