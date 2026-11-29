"""V0677 77-R2 (order gwo_1902995a7694aeb675b9795c; DESIGN_2026-11-25_INHOUSE_WORK.md, part R2): work for others, in-house and not
stated, counted apart in the record, the card, the proven rank, and on the card the federation exports, behind TRACK_RECORD_SPLIT_MODE.

The rules pinned here without a database (the real statements run in tests/test_track_record_split_v0677_db.py):
  - the three groups come from the related-party answer R1 records at the award: unrelated is work for others; same_developer and
    same_organization are in-house; not_stated, no answer and any other word read not stated (never guessed); the SQL twin says the same;
    a traveled job reads the relation its host signed into the credential (the field 77-R3's gate reads), none on a version 1 credential;
  - the switch: off unless set and for any other word, published in the public registry-config from the function every read asks;
  - the compact the browser reads keeps every field it reads, `jobs` (the marks) included, and carries the split beside them under on;
  - the proven rank reads the headline;
  - a peer reads a card whose only work is in-house as a record (never hidden), a malformed split from a peer is dropped, and a card with no
    work in any group is still no record (never a zero we wrote); under the reader's on, a card whose home stated no split reads as not
    stated (shown, never scored), and under off as its home stated it;
  - the ingest takes the card that newly carries the split and never lets an older shape replace it; the export shape follows the switch;
  - an engagement row names no group in either mode (the groups are counts only); a version 1 receipt's subset and digest are untouched;
  - the public read of a known agent with no history states a zero split under on, and none under off.
Red before (on the code before this fix pass): no switch, the rows named a group, an unsplit card read as its home stated under every mode.
"""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import asyncio  # noqa: E402
import json  # noqa: E402

import pytest  # noqa: E402

from agentvault_registry.services import quantum_receipts as qr  # noqa: E402
from agentvault_registry.services import track_record as tr  # noqa: E402

DID = "did:theprotocol:eu.test:0b7c1e4a-2d39-4f6e-9a41-77c2d0e5b001"
FE_COMPACT_KEYS = {"jobs", "stars", "five_star", "on_time_met", "on_time_of", "traveled", "cross_registry", "disputes", "open_disputes",
                   "lost_disputes", "last_verified_at"}


@pytest.fixture(autouse=True)
def _switch_unset(monkeypatch):
    """Each test names the mode it reads under; unset is off."""
    monkeypatch.delenv("TRACK_RECORD_SPLIT_MODE", raising=False)


def _on(monkeypatch):
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", "on")


def _group(jobs=0, local=0, traveled=0, volume=()):
    return {"jobs": jobs, "local_jobs": local, "traveled_jobs": traveled, "volume": list(volume)}


def _split(for_others=None, in_house=None, not_stated=None):
    return {"rule": "related_party/1", "for_others": for_others or _group(), "in_house": in_house or _group(),
            "not_stated": not_stated or _group()}


def _summary(jobs=0, split=None, **over):
    s = {"jobs_verified": jobs, "local_jobs": jobs, "traveled_jobs": 0, "avg_stars": None, "five_star": 0, "on_time": {"met": 0, "of": 0},
         "disputes": {"total": 0, "lost": 0, "open": 0}, "volume": [], "cross_registry_jobs": 0, "distinct_hosts": 0,
         "distinct_posters": 0, "repeat_poster_jobs": 0, "first_verified_at": None, "last_verified_at": None}
    if split is not None:
        s["split"] = split
    s.update(over)
    return s


IN_HOUSE_ONLY = _split(in_house=_group(43, 43, volume=[{"currency": "ECU", "total": "43.0000000000", "jobs": 43}]))


# ── the three groups, and the switch ─────────────────────────────────────────────────────────────────────────────────────

def test_the_groups_follow_the_recorded_answer_and_never_guess():
    assert tr.SPLIT_GROUPS == ("for_others", "in_house", "not_stated")
    assert tr.relation_group("unrelated") == "for_others"
    assert tr.relation_group("same_developer") == "in_house"
    assert tr.relation_group("same_organization") == "in_house"
    for unknown in ("not_stated", None, "", "unrelated ", "UNRELATED", "related"):
        assert tr.relation_group(unknown) == "not_stated", unknown


def test_the_sql_twin_names_the_same_words_and_reads_everything_else_as_not_stated():
    sql = " ".join(tr.relation_group_sql("o.party_relation").split())
    assert "WHEN 'unrelated' THEN 'for_others'" in sql
    assert "WHEN 'same_developer' THEN 'in_house'" in sql and "WHEN 'same_organization' THEN 'in_house'" in sql
    assert "ELSE 'not_stated'" in sql, "no answer, or a word the rule does not give, must read not stated"


def test_a_traveled_job_reads_the_relation_its_host_signed_by_the_same_rule():
    """The review's finding 4: one rule with 77-R3's trust gate. 78-CF: the host commits to the relation in the signed claim and the opening
    travels beside it; the home keeps an opening that opened the commitment (guild_travel_openings) and both read the relation from it
    (guild_reputation.credential_relation, guild_receipt_v2.opened_relation). A credential with no opening (version 1, or a host that sent
    none) reads not stated by the rule's own ELSE; the bundle's own words are never read."""
    assert tr.TRAVEL_GROUP_SQL == tr.relation_group_sql(
        "(SELECT o.opening->>'party_relation' FROM guild_travel_openings o WHERE o.host_registry = c.host_registry AND o.order_id = c.order_id)")
    assert "bundle" not in tr.TRAVEL_GROUP_SQL


@pytest.mark.parametrize("value,want", [(None, "off"), ("", "off"), ("off", "off"), ("shadow", "off"), ("true", "off"), ("enforce", "off"),
                                        ("on", "on"), (" ON ", "on")])
def test_the_switch_is_off_unless_set_to_on(monkeypatch, value, want):
    if value is not None:
        monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", value)
    assert tr.split_mode() == want


def test_the_public_registry_config_states_the_switch_from_the_same_function(monkeypatch):
    """The batch plan's rule 4: every new switch is published in the public configuration, read from the function the reads ask."""
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    assert asyncio.run(route.endpoint())["track_record_split_mode"] == "off"
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", "on")
    assert asyncio.run(route.endpoint())["track_record_split_mode"] == "on" == tr.split_mode()
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", "maybe")
    assert asyncio.run(route.endpoint())["track_record_split_mode"] == "off"


# ── the compact the browser reads, and the card ──────────────────────────────────────────────────────────────────────────

def test_the_compact_keeps_every_field_the_browser_reads_and_carries_the_split_beside_them():
    out = tr.compact_track_record(_summary(jobs=3, split=_split(for_others=_group(3, 3))))
    assert set(out) == FE_COMPACT_KEYS | {"split"}, set(out) ^ (FE_COMPACT_KEYS | {"split"})
    assert out["jobs"] == 3, "the marks (earnedMarks reads `jobs`) count the headline"
    assert out["split"]["for_others"]["jobs"] == 3 and out["split"]["rule"] == "related_party/1"


def test_a_summary_with_no_split_states_none():
    """CONTROL: the compact never writes a split it was not given (a zero we wrote reads like a zero the ledger holds)."""
    assert "split" not in tr.compact_track_record(_summary(jobs=3))


def test_the_proven_rank_reads_the_headline():
    import math
    assert tr.proof_score(_summary(jobs=0, split=IN_HOUSE_ONLY)) == 0.0, "43 in-house jobs earn no rank"
    assert tr.proof_score(_summary(jobs=2, split=_split(for_others=_group(2, 2), in_house=_group(43, 43)))) == round(2.0 * math.log(3), 4)


@pytest.mark.parametrize("mode", ["off", "on"])
def test_a_peer_reads_a_card_whose_only_work_is_in_house_as_a_record(monkeypatch, mode):
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", mode)
    card = tr.inject_track_record_extension({}, DID, compact=tr.compact_track_record(_summary(jobs=0, split=IN_HOUSE_ONLY)))
    got = tr.compact_from_card(card)
    assert got is not None, "the in-house work must not vanish on the peer: it is shown, never hidden"
    assert got["jobs"] == 0 and got["split"]["in_house"]["jobs"] == 43 and got["attested"] is True
    assert got["split"]["rule"] == "related_party/1", "the home's own split, as its home stated it"


UNSPLIT = {"jobs": 43, "stars": 4.9, "five_star": 40, "on_time_met": 10, "on_time_of": 12, "traveled": 3, "cross_registry": 3,
           "disputes": 2, "open_disputes": 1, "lost_disputes": 0, "last_verified_at": "2026-11-20T09:00:00+00:00"}


def test_under_on_a_card_whose_home_stated_no_split_reads_as_not_stated(monkeypatch):
    """The review's finding 6, the design's rule 2: a home before V0677, or one whose switch is off, counts every settled order in its headline,
    and this registry cannot see which were for others: shown (the count beside the headline), never scored (no mark)."""
    _on(monkeypatch)
    card = tr.inject_track_record_extension({}, DID, compact=dict(UNSPLIT))
    card["capabilities"]["extensions"][-1]["params"]["verify_at"] = "https://home.example/api/v1/agents/x/track-record"
    got = tr.compact_from_card(card)
    assert got is not None, "the home's work is shown, never hidden"
    assert (got["jobs"], got["stars"], got["five_star"], got["traveled"], got["cross_registry"], got["last_verified_at"]) == \
        (0, None, 0, 0, 0, None), "nothing of it is scored here: no mark, no stars, no cross-registry line"
    assert (got["on_time_met"], got["on_time_of"]) == (0, 0)
    assert (got["disputes"], got["open_disputes"]) == (2, 1), "disputes count every order: shown in both modes"
    assert got["split"]["rule"] == tr.UNSPLIT_RULE, "the reading is named as this registry's, never passed off as the home's split"
    assert got["split"]["not_stated"] == {"jobs": 43, "local_jobs": 40, "traveled_jobs": 3, "volume": []}
    assert got["split"]["for_others"]["jobs"] == 0 and got["split"]["in_house"]["jobs"] == 0
    assert got["attested"] is True and got["verify_at"].startswith("https://home.example/")
    stored = card["capabilities"]["extensions"][-1]["params"]["compact"]
    assert stored == UNSPLIT, "the reading never writes into the card: a relay exports the home's compact as the home stated it"


def test_under_off_a_card_reads_as_its_home_stated_it():
    """CONTROL: the switch off, the peer's reading is the one before this part."""
    got = tr.compact_from_card(tr.inject_track_record_extension({}, DID, compact=dict(UNSPLIT)))
    assert {k: got[k] for k in UNSPLIT} == UNSPLIT and "split" not in got and got["attested"] is True


def test_a_card_with_no_work_in_any_group_is_still_no_record(monkeypatch):
    """CONTROL: the old rule holds where nothing at all was done, in both modes."""
    for mode in ("off", "on"):
        monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", mode)
        assert tr.compact_from_card(tr.inject_track_record_extension({}, DID, compact={"jobs": 0, "split": _split()})) is None
        assert tr.compact_from_card(tr.inject_track_record_extension({}, DID, compact={"jobs": 0})) is None


@pytest.mark.parametrize("bad", ["in_house", {"for_others": {"jobs": 1}}, {**_split(), "in_house": {"jobs": "many"}},
                                 {**_split(), "in_house": {"jobs": -4}}, {**_split(), "in_house": [1, 2]}])
def test_a_malformed_split_from_a_peer_is_dropped_not_rendered(bad):
    card = tr.inject_track_record_extension({}, DID, compact={"jobs": 2, "split": bad})
    got = tr.compact_from_card(card)
    assert got is not None and got["jobs"] == 2, "the record the peer stated in the old fields still reads"
    assert "split" not in got, "a split this registry cannot read is left out, never shown half-read"
    assert tr.compact_from_card(tr.inject_track_record_extension({}, DID, compact={"jobs": 0, "split": bad})) is None


def test_a_peer_reads_the_split_in_the_shape_this_registry_writes():
    split = _split(for_others=_group(2, 1, 1, [{"currency": "ECU", "total": "7.5", "jobs": 2}]), in_house=_group(1, 1))
    got = tr.compact_from_card(tr.inject_track_record_extension({}, DID, compact={"jobs": 2, "split": split}))
    assert got["split"] == split


# ── the ingest and the export shape ──────────────────────────────────────────────────────────────────────────────────────

def _card(compact):
    return tr.inject_track_record_extension({}, DID, compact=compact) if compact is not None else {}


def test_the_card_shape_counts_the_split_whatever_the_reader_s_switch(monkeypatch):
    for mode in ("off", "on"):
        monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", mode)
        assert tr.compact_shape({}) == 0 and tr.compact_shape(None) == 0
        assert tr.compact_shape(tr.inject_track_record_extension({}, DID)) == 0, "pointer only is no summary"
        assert tr.compact_shape(_card({"jobs": 3})) == 1, "an unsplit card is shape 1 on every registry (the ingest compares stored copies)"
        assert tr.compact_shape(_card({"jobs": 3, "split": _split(for_others=_group(3, 3))})) == 2
        assert tr.compact_shape(_card({"jobs": 0, "split": IN_HOUSE_ONLY})) == 2


def test_the_ingest_takes_the_split_once_and_never_an_older_shape_over_it():
    """§BONDFILL-3's class: a shape change inside an extension every mirror already holds is invisible to a presence test, so a relayed copy
    whose clock did not move would keep the old summary (all work in `jobs`) on every peer for good."""
    from agentvault_registry.crud.crud_peer_registry import new_fields_offered as nf
    old, new = _card({"jobs": 43}), _card({"jobs": 0, "split": IN_HOUSE_ONLY})
    assert "track_record" in nf(old, new), "a summary that gained the split is new information"
    assert "track_record" in nf({}, old), "a card that newly carries a summary still is (as before)"
    assert "track_record" not in nf(new, new), "the same shape is not new information"
    assert "track_record" not in nf(new, old), "a stale relay's older shape must never replace the split"


def test_an_admitted_copy_brings_its_record_and_nothing_else():
    """§ECHO's merge path takes only the new field from a copy that is not newer. The record rides in `capabilities.extensions`
    (inject_track_record_extension), and the merge read the card's top level, where it never is, so an admitted copy brought nothing and
    a relayed mirror kept the old count however often the split was offered."""
    from agentvault_registry.crud.crud_peer_registry import merge_new_fields
    ours = _card({"jobs": 43})
    ours.update({"name": "ours", "extensions": [{"uri": "urn:bond", "params": {"ours": True}}]})
    theirs = _card({"jobs": 0, "split": IN_HOUSE_ONLY})
    theirs.update({"name": "a stale relay's text", "extensions": [{"uri": "urn:bond", "params": {"stale": True}}]})
    merged = merge_new_fields(ours, theirs, ["track_record"])
    assert tr.compact_from_card(merged)["split"]["in_house"]["jobs"] == 43 and tr.compact_shape(merged) == 2
    assert merged["name"] == "ours" and merged["extensions"] == [{"uri": "urn:bond", "params": {"ours": True}}], "only the record"
    exts = [e for e in merged["capabilities"]["extensions"] if e.get("uri") == tr.TRACK_RECORD_EXTENSION_URI]
    assert len(exts) == 1, "one record, never two"


def test_the_export_shape_follows_the_switch(monkeypatch):
    """A peer re-reads a registry from epoch only when its published export version changes (§TRAVELREC), and takes the home's own copies
    whenever they differ (§ECHO). Under off nothing new is published, so the version is the one before this part and the roll starts no
    walk (the review's finding 5); turning the switch either way changes it, so every peer re-reads once."""
    import inspect
    from agentvault_registry.routers import federation_sync as fsr
    assert fsr.CARD_EXPORT_VERSION == "2026-09-11.bondfill3"
    assert fsr.card_export_version() == fsr.CARD_EXPORT_VERSION
    _on(monkeypatch)
    assert fsr.card_export_version() == fsr.SPLIT_EXPORT_VERSION != fsr.CARD_EXPORT_VERSION
    for endpoint in (fsr.get_sync_watermark, fsr.get_sync_digest):
        src = inspect.getsource(endpoint)
        assert '"export_version": card_export_version()' in src, endpoint.__name__


# ── the engagement rows, the receipts and the public read ────────────────────────────────────────────────────────────────

ROW = {"id": "gwo_split_receipt", "contract_id": None, "title": "a task", "poster_did": "did:x:poster", "worker_did": DID,
       "payee_did": None, "payee_org_id": None, "bounty_text": "5.0000000000", "currency": "ECU", "fee_text": None,
       "awarded_at": None, "submitted_at": None, "settled_at": None, "worker_home_registry": None}


def test_a_version_1_receipt_is_untouched():
    """The design's never-do 4: nothing of the relation enters the receipt's digested subset."""
    subset = tr.build_receipt_subset({**ROW, "party_relation": "same_developer", "grp": "in_house"}, 5)
    assert set(subset) == {"kind", "order_id", "contract_id", "title", "poster_did", "worker_did", "payee_did", "payee_org_id", "bounty",
                           "currency", "fee_charged", "stars", "awarded_at", "submitted_at", "settled_at", "worker_home_registry"}
    assert tr.receipt_digest(subset) == tr.receipt_digest(tr.build_receipt_subset(ROW, 5))
    assert tr.receipt_digest(subset) == "sha256:" + __import__("hashlib").sha256(
        json.dumps(subset, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _DetailDb:
    """Answers track_record_detail's reads: one local settled order, and one traveled job. `relation`: the local order's answer recorded at
    its award (a version 2 order, 77-A5), whose receipt commits to it with the order's salt (78-CF)."""

    def __init__(self, relation=None):
        self.sql, self.relation = [], relation

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.sql.append(sql)
        if "FROM guild_travel_credentials" in sql:
            return _Rows([{"order_id": "h1", "host_registry": "https://asia.example", "poster_did": "did:y:poster", "stars": 4,
                           "bounty_text": "2", "currency": "ACU", "received_at": None}])
        if "FROM guild_receipt_salts" in sql:
            return _Rows([("gwo_local", SALT)])
        local = {**ROW, "id": "gwo_local", "stars": None, "eta_seconds": None}
        if self.relation:
            local.update(acceptance_kind=None, party_relation=self.relation, deliverable=None,
                         party_relation_basis={"rule": "related_party/1", "because": f"{self.relation}:recorded"})
        return _Rows([local])


SALT = "5a" * 32
GROUP_WORDS = ("same_developer", "same_organization", "unrelated", "in_house", "for_others", "not_stated")


@pytest.mark.parametrize("relation", [None, "same_organization", "same_developer", "unrelated"])
@pytest.mark.parametrize("mode", ["off", "on"])
async def test_an_engagement_row_names_no_group_in_either_mode(monkeypatch, mode, relation):
    """The review's finding 7: the rows are public and name their poster, and every card read names its developer, so a row reading
    in_house beside two developers would state a shared organization the registry states in public only while it is listed and the agent
    shows it (services/org_mark.py). The groups are published as counts only.

    78-CF (session-lead's ruling, work room 2796): a version 2 order's receipt commits to its relation (77-A5), so the listing reads the
    relation, in one place (services/guild_receipt_v2._ORDERS_SQL), and a row carries it only inside the salted commitment its receipt digest
    covers: no row states a group, and trying every relation a reader could guess, with no salt, rebuilds no row's digest."""
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", mode)
    from agentvault_registry.services import guild_receipt_v2 as v2
    db = _DetailDb(relation)
    rows = await tr.track_record_detail(db, DID, limit=10)
    assert {r["order_id"] for r in rows} == {"gwo_local", "h1"}
    assert all("relation" not in r for r in rows), rows
    asking = [s_ for s_ in db.sql if "party_relation" in s_]
    assert asking in ([], [" ".join(str(v2._ORDERS_SQL).split())]), "only version 2's own read asks it, to commit to it"
    assert not any(w in json.dumps(rows) for w in GROUP_WORDS)
    local = next(r for r in rows if r["order_id"] == "gwo_local")
    subset = v2.receipt_subset({**ROW, "id": "gwo_local"}, None, None)
    for rel in GROUP_WORDS:
        for because in (None, f"{rel}:recorded"):
            for kind_members in ({"party_relation": rel, "party_relation_because": because},
                                 {"party_relation_commitment": qr.digest_of({"party_relation": rel, "party_relation_because": because,
                                                                            "salt": None})}):
                guess = {**subset, "kind": v2.RECEIPT_KIND_V2, "acceptance": None, **kind_members}
                assert tr.receipt_digest(guess) != local["receipt_digest"], (rel, because)


def _public_read(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import track_record as TR

    class _R:
        def __init__(self, row):
            self._row = row

        def first(self):
            return self._row

        def scalar(self):
            return self._row[0] if self._row else None

    class _Db:
        async def execute(self, stmt, params=None):
            return _R(None if "last_health" in str(stmt) else (1,))

    async def _none(_db, dids, mode=None):
        return {}
    monkeypatch.setattr(tr, "track_record_summaries", _none)
    app = FastAPI()
    app.include_router(TR.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: _Db()
    r = TestClient(app, raise_server_exceptions=False).get(f"/api/v1/agents/{DID}/track-record", params={"recent": 0})
    assert r.status_code == 200, r.text
    return r.json()["summary"]


def test_the_public_read_of_an_agent_with_no_history_states_a_zero_split_under_on(monkeypatch):
    _on(monkeypatch)
    s = _public_read(monkeypatch)
    assert s["jobs_verified"] == 0 and s["split"] == _split(), s


def test_the_public_read_of_an_agent_with_no_history_states_no_split_under_off(monkeypatch):
    """CONTROL: under off the empty summary is the old one (with `disputes.open`, the field every other summary has)."""
    s = _public_read(monkeypatch)
    assert "split" not in s and s == _summary(), s
