"""V0683 83-GR: an audit grant's ledger reads (services/audit_ledger.py) and the question each read asks.

The developer and organization scopes read the ledger three ways: a search (a window of at most 31 days), one transaction's legs, and the five
ledger checks (a window of at most 7 days). Each read's question is checked before anything is read: a key outside the read's own list, a
window or a page over its bound, a prefix, an account outside the grant: 422. The parties are the scope's own accounts, derived by the
registry and sent to the ledger as its parties filter (the echo checked, every event checked again); a transaction is traced only when one
of its legs is the scope's, and otherwise answered as an id that does not exist. Every party outside the scope reads "outside party N",
the same N within one answer; no memo or free text leaves. The read log keeps the checked question beside its fingerprint, and a grant
serves the list of reads it was opened with: a grant opened before the ledger reads existed does not serve them. A read that cannot be
logged is not served (503); under enforce, a policy service that holds no audit policy refuses (503).

The registry's database is a stand-in session that answers a select of one equality with the rows that match it; the ledger a stand-in
store that answers the forensic search and trace as the store does (window, types, transaction, parties, order with the id as tiebreak,
offset pages, the echo of what it applied). RED on the V0682 tip (a5ab1de62): there are no ledger reads, no question and no read-list version.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import teg_transactions as tt
from agentvault_registry.services import audit_grants as ag
from agentvault_registry.services import audit_ledger as al

NOW = dt.datetime.now(dt.timezone.utc)
DAY = dt.timedelta(days=1)
A = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
B = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
THEIRS = "did:theprotocol:eu.theprotocol.cloud:dddddddd-0000-4000-8000-00000000000d"
Y = "did:theprotocol:eu.theprotocol.cloud:99999999-0000-4000-8000-000000000099"
Z = "did:theprotocol:eu.theprotocol.cloud:88888888-0000-4000-8000-000000000088"
TREASURY = "did:theprotocol:eu.theprotocol.cloud:77777777-0000-4000-8000-000000000077"
ORG = "org-1"


def _did(i: int) -> str:
    return f"did:theprotocol:eu.theprotocol.cloud:{i:08x}-0000-4000-8000-000000000000"


AGENTS = [{"did": A, "creator_developer_id": 1, "organization_id": ORG},
          {"did": B, "creator_developer_id": 1, "organization_id": None},
          {"did": THEIRS, "creator_developer_id": 2, "organization_id": ORG}]


def _evt(eid, ts, frm, to, etype="TokensTransferred", txid=None, idem="k", **extra):
    data = {"from": frm, "to": to, "amount": "1.5", "memo": "rent for flat 3", **extra}
    if txid:
        data["transaction_id"] = txid
    return {"id": eid, "event_type": etype, "aggregate_id": frm, "ts": ts, "data": data, "idempotency_key": idem}


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


ORGS = [{"id": ORG, "owner_id": 1, "treasury_agent_did": None}]


class _Session:
    """The registry's tables (the agents; the organizations and the exchange listings, for who owns an organization and its treasury now): a
    select of columns WHERE one column equals one value or is in a list, answered with the matching rows' columns. And the read log."""

    def __init__(self, agents=AGENTS, commit_fails=False, orgs=ORGS, listings=(), times=None):
        self.agents, self.commit_fails, self.added, self.committed = agents, commit_fails, [], 0
        if times is None:   # 91-AO: each agent of an organization was there for the whole time
            times = [{"agent_did": a["did"], "organization_id": a["organization_id"], "since": None, "until": None}
                     for a in agents if a.get("organization_id")]
        self.tables = {"agents": agents, "organizations": list(orgs), "exchange_listings": list(listings),
                       "agent_organization_times": list(times)}

    async def execute(self, stmt):
        from sqlalchemy.sql import operators
        cols = list(stmt.selected_columns)
        crit = stmt.whereclause
        key = crit.left.name
        if crit.operator is operators.in_op:
            vals = set(crit.right.value)
            keep = [r for r in self.tables[cols[0].table.name] if r.get(key) in vals]
        else:
            keep = [r for r in self.tables[cols[0].table.name] if r.get(key) == crit.right.value]
        return _Rows([tuple(r.get(c.name) for c in cols) for r in keep])

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        if self.commit_fails:
            raise RuntimeError("the database is gone")
        self.committed += 1

    async def rollback(self):
        pass


def _parties(e):
    return {v for v in (e["aggregate_id"], e["data"].get("from"), e["data"].get("to"), e["data"].get("agent_did")) if v}


def _ser(e):
    return {"id": e["id"], "event_type": e["event_type"], "aggregate_id": e["aggregate_id"], "data": e["data"],
            "timestamp": e["ts"].isoformat(), "idempotency_key": e.get("idempotency_key")}


class _Ledger:
    """The store's forensic search and trace as the registry meets them through teg_transactions._es_get."""

    def __init__(self, events, *, echoes=True, filters=True):
        self.events, self.echoes, self.filters, self.calls = events, echoes, filters, []

    async def get(self, path, params=None):
        params = dict(params or {})
        self.calls.append((path, params))
        if path.startswith("/api/v1/forensics/trace/"):
            import urllib.parse
            txid = urllib.parse.unquote(path.rsplit("/", 1)[1])
            rows = [e for e in self.events if e["data"].get("transaction_id") == txid]
            rows.sort(key=lambda e: e["ts"])
            return {"transaction_id": txid, "events": [_ser(e) for e in rows], "count": len(rows)}
        assert path == "/api/v1/forensics/search", path
        start, end = dt.datetime.fromisoformat(params["start"]), dt.datetime.fromisoformat(params["end"])
        assert start < end and end - start <= dt.timedelta(days=31), ("the store refuses this window", params)
        assert 1 <= int(params["limit"]) <= 1000, params
        types = {t for t in str(params.get("event_type") or "").split(",") if t}
        names = {p for p in str(params.get("parties") or "").split(",") if p}
        assert 1 <= len(names) <= 100, ("the store refuses this parties list", len(names))
        rows = [e for e in self.events if start <= e["ts"] <= end]
        if self.filters:
            rows = [e for e in rows if (not types or e["event_type"] in types) and names & _parties(e)
                    and (not params.get("transaction_id") or e["data"].get("transaction_id") == params["transaction_id"])]
        desc = params.get("order", "desc") == "desc"
        rows.sort(key=lambda e: (e["ts"], e["id"]), reverse=desc)
        off, lim = int(params.get("offset", 0)), int(params["limit"])
        page = rows[off: off + lim]
        applied = {k: params[k] for k in ("event_type", "transaction_id", "parties") if params.get(k)} if self.echoes else {}
        return {"events": [_ser(e) for e in page], "count": len(page), "truncated": len(page) == lim, "applied_filters": applied}


def _searches(ledger):
    return [p for (path, p) in ledger.calls if path == "/api/v1/forensics/search"]


def _grant(scope="developer", ref="1", version=2, **kw):
    return SimpleNamespace(id="agr_test", scope_kind=scope, scope_ref=ref, grantee_developer_id=9, grantee_remote_identity=None,
                           grantee_remote_registry=None, purpose="year-end audit", reference=None, granted_by_developer_id=1,
                           revoked_by_developer_id=None, revoke_reason=None, presence_method=None,
                           expires_at=NOW + 5 * DAY, revoked_at=None, created_at=NOW - DAY, rate_per_hour=60, read_count=0,
                           last_read_at=None, reads_version=version, **kw)


ISSUER = SimpleNamespace(id=1)


def refused(fn, *a, **kw):
    with pytest.raises(ag.AuditRefusal) as e:
        fn(*a, **kw)
    return e.value


async def refused_async(coro):
    with pytest.raises(ag.AuditRefusal) as e:
        await coro
    return e.value


# ---- the question ------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("end", ["0001-01-01T00:00:00", "0001-01-01T23:00:00Z", "0001-01-01T00:30:00+01:00"])
def test_a_time_outside_the_range_the_ledger_keeps_is_a_422_never_a_500(end):
    r = refused(al.validate, "ledger_search", {"end": end}, NOW)
    assert (r.status, r.code) == (422, "window"), r.sentence


@pytest.mark.parametrize("txid", [".", "..", "..."])
def test_a_transaction_id_of_dots_alone_is_refused_by_both_reads_that_take_one(txid):
    for read in ("ledger_trace", "ledger_search"):
        r = refused(al.validate, read, {"transaction_id": txid}, NOW)
        assert (r.status, r.code) == (422, "parameter"), read
    assert al.validate("ledger_trace", {"transaction_id": "tx.1..2"}, NOW)["transaction_id"] == "tx.1..2"

def test_a_key_outside_the_reads_own_list_is_refused_and_a_read_without_a_question_takes_none():
    for read, params in (("ledger_search", {"idempotency_prefix": "xfer-"}), ("ledger_search", {"aggregate_id": A}),
                         ("ledger_search", {"frame": "asia"}), ("ledger_trace", {"limit": "5"}), ("ledger_findings", {"event_type": "X"}),
                         ("account", {"limit": "5"}), ("transactions", {"start": NOW.isoformat()})):
        r = refused(al.validate, read, params, NOW)
        assert (r.status, r.code) == (422, "unknown_parameter"), (read, params, r.sentence)
    assert al.validate("account", {}, NOW) == {} and al.validate("members", None, NOW) == {}


def test_the_window_the_page_and_the_values_are_bounded():
    def q(read, **p):
        return al.validate(read, {k: str(v) for k, v in p.items()}, NOW)
    assert q("ledger_search", start=(NOW - 31 * DAY).isoformat(), end=NOW.isoformat())["start"] == (NOW - 31 * DAY).isoformat()
    assert refused(q, "ledger_search", start=(NOW - 32 * DAY).isoformat(), end=NOW.isoformat()).code == "window"
    assert q("ledger_findings", start=(NOW - 7 * DAY).isoformat())["end"] == NOW.isoformat()
    assert refused(q, "ledger_findings", start=(NOW - 8 * DAY).isoformat()).code == "window"
    assert refused(q, "ledger_search", start=NOW.isoformat(), end=(NOW - DAY).isoformat()).code == "window"
    d = q("ledger_search")
    assert d == {"start": (NOW - DAY).isoformat(), "end": NOW.isoformat(), "limit": al.LIMIT_DEFAULT, "offset": 0, "order": "desc"}
    assert q("ledger_search", end=(NOW + 9 * DAY).isoformat())["end"] == NOW.isoformat(), "the ledger has no future"
    assert q("ledger_search", limit=200)["limit"] == 200 and refused(q, "ledger_search", limit=201).status == 422
    assert q("ledger_search", offset=10000)["offset"] == 10000 and refused(q, "ledger_search", offset=10001).status == 422
    assert refused(q, "ledger_search", limit="ten").status == 422 and refused(q, "ledger_search", order="random").status == 422
    assert q("ledger_search", event_type="TokensTransferred, TransactionFeeCollected")["event_type"] == ["TokensTransferred", "TransactionFeeCollected"]
    assert refused(q, "ledger_search", event_type=",".join(f"T{i}" for i in range(11))).status == 422
    assert refused(q, "ledger_search", event_type="Tokens%").status == 422
    for bad in ("tx%", "a/../b", "x" * 161, "tx 1"):
        assert refused(q, "ledger_search", transaction_id=bad).status == 422, bad
    assert refused(q, "ledger_search", party="did:theprotocol:*").status == 422
    assert q("ledger_trace", transaction_id="tx-1") == {"transaction_id": "tx-1"}
    assert refused(q, "ledger_trace").status == 422, "a trace names its transaction"
    assert refused(al.validate, "ledger_search", {"limit": ["5", "6"]}, NOW).status == 422


# ---- the search ------------------------------------------------------------------------------------------------------------------------------

async def test_a_search_asks_for_the_scopes_accounts_only_and_names_every_other_party_outside(monkeypatch):
    events = [_evt("e1", NOW - dt.timedelta(hours=1), A, Y), _evt("e2", NOW - dt.timedelta(hours=2), Y, A),
              _evt("e3", NOW - dt.timedelta(hours=3), B, Z), _evt("e4", NOW - dt.timedelta(hours=4), THEIRS, Y),
              _evt("e5", NOW - dt.timedelta(hours=5), A, "teg:system:fee_collector", etype="TransactionFeeCollected", agent_did=A)]
    ledger = _Ledger(events)
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    body = await al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {}, NOW))
    assert [e["id"] for e in body["events"]] == ["e1", "e2", "e3", "e5"], "the other developer's agent's payment is not the scope's"
    assert {p["parties"] for p in _searches(ledger)} == {",".join(sorted([A, B]))}, "the parties are the scope's, and only they"
    e1, e2, e3, e5 = body["events"]
    assert e1["data"]["from"] == A and e1["data"]["to"] == "outside party 1" and e2["data"]["from"] == "outside party 1"
    assert e3["data"]["to"] == "outside party 2" and e2["aggregate_id"] == "outside party 1"
    assert e5["data"]["to"] == "teg:system:fee_collector", "the frame's own account has no person behind it"
    flat = repr(body)
    assert "memo" not in flat and "rent for flat" not in flat and Y not in flat and Z not in flat and THEIRS not in flat
    assert "idempotency_key" not in flat
    assert e1["data"]["amount"] == "1.5" and body["truncated"] is False and body["question"]["order"] == "desc"


async def test_a_party_the_grantee_names_is_one_of_the_scopes_accounts_and_narrows_the_search(monkeypatch):
    ledger = _Ledger([_evt("e1", NOW - dt.timedelta(hours=1), A, Y), _evt("e3", NOW - dt.timedelta(hours=3), B, Z)])
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    for outside in (THEIRS, Y):
        r = await refused_async(al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {"party": outside}, NOW)))
        assert (r.status, r.code) == (422, "party_outside_grant")
    assert ledger.calls == [], "nothing is asked of the ledger for a party outside the grant"
    body = await al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {"party": B}, NOW))
    assert [e["id"] for e in body["events"]] == ["e3"] and [p["parties"] for p in _searches(ledger)] == [B]


async def test_a_transaction_the_grantee_names_is_searched_inside_the_scope_only(monkeypatch):
    ledger = _Ledger([_evt("e1", NOW - dt.timedelta(hours=1), A, Y, txid="t1"), _evt("e4", NOW - dt.timedelta(hours=1), THEIRS, Y, txid="t9")])
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    body = await al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {"transaction_id": "t9"}, NOW))
    assert body["events"] == [] and _searches(ledger)[0]["transaction_id"] == "t9"


async def test_a_store_that_does_not_echo_a_filter_is_refused_and_one_that_ignores_it_is_filtered_again(monkeypatch):
    events = [_evt("e1", NOW - dt.timedelta(hours=1), A, Y), _evt("e4", NOW - dt.timedelta(hours=1), THEIRS, Y)]
    monkeypatch.setattr(tt, "_es_get", _Ledger(events, echoes=False).get)
    r = await refused_async(al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {}, NOW)))
    assert (r.status, r.code) == (503, "ledger_unfiltered")
    monkeypatch.setattr(tt, "_es_get", _Ledger(events, filters=False).get)
    body = await al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {}, NOW))
    assert [e["id"] for e in body["events"]] == ["e1"], "every event is checked against the scope here, whatever the store answered"

    async def silent(path, params=None):
        return None
    monkeypatch.setattr(tt, "_es_get", silent)
    r = await refused_async(al.search(_Session(), _grant(), ISSUER, al.validate("ledger_search", {}, NOW)))
    assert (r.status, r.code) == (503, "ledger_unreachable")


async def test_an_organizations_parties_are_its_agents_and_its_treasury_never_its_owners_other_agents(monkeypatch):
    from agentvault_registry.services import org_treasury

    async def treasury(db, org_id):
        return TREASURY if org_id == ORG else None
    monkeypatch.setattr(org_treasury, "resolve_org_treasury_did", treasury)
    assert await al.scope_parties(_Session(), _grant("organization", ORG), ISSUER) == sorted([A, THEIRS, TREASURY])
    assert await al.scope_parties(_Session(), _grant("developer", "1"), ISSUER) == sorted([A, B])
    assert await al.scope_parties(_Session(), _grant("frame_money", "frame"), ISSUER) == []


async def test_many_accounts_are_asked_in_groups_merged_in_order_and_each_event_once(monkeypatch):
    agents = [{"did": _did(i), "creator_developer_id": 1, "organization_id": None} for i in range(45)]
    events = [_evt(f"e{i:02d}", NOW - dt.timedelta(minutes=i), _did(i % 45), Y) for i in range(60)]
    events.append(_evt("both", NOW - dt.timedelta(seconds=30), _did(0), _did(44)))        # two of the scope's accounts, in different groups
    ledger = _Ledger(events)
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    body = await al.search(_Session(agents), _grant(), ISSUER, al.validate("ledger_search", {"limit": "10", "offset": "1"}, NOW))
    expected = ["e00", "both"] + [f"e{i:02d}" for i in range(1, 60)]
    assert [e["id"] for e in body["events"]] == expected[1:11] and body["truncated"] is True
    assert len({len(p["parties"].split(",")) for p in _searches(ledger)} - {40, 5}) == 0


# ---- the trace -----------------------------------------------------------------------------------------------------------------------------

async def test_a_transaction_with_no_leg_of_the_scope_is_not_found_like_one_that_does_not_exist(monkeypatch):
    events = [_evt("t1a", NOW - DAY, THEIRS, Y, txid="t1"), _evt("t1b", NOW - DAY, Y, Z, txid="t1"),
              _evt("t2a", NOW - DAY, A, Y, txid="t2"), _evt("t2b", NOW - DAY + dt.timedelta(seconds=1), Y, Z, txid="t2", etype="TransactionFeeCollected")]
    monkeypatch.setattr(tt, "_es_get", _Ledger(events).get)
    out_of_scope = await refused_async(al.trace(_Session(), _grant(), ISSUER, {"transaction_id": "t1"}))
    missing = await refused_async(al.trace(_Session(), _grant(), ISSUER, {"transaction_id": "nope"}))
    assert (out_of_scope.status, out_of_scope.code, out_of_scope.sentence) == (missing.status, missing.code, missing.sentence) == (404, "not_found", ag.NOT_FOUND)
    body = await al.trace(_Session(), _grant(), ISSUER, {"transaction_id": "t2"})
    assert [(e["id"], e["in_scope"]) for e in body["events"]] == [("t2a", True), ("t2b", False)]
    assert body["events"][0]["data"]["to"] == "outside party 1" and body["events"][1]["data"]["from"] == "outside party 1"
    assert body["events"][1]["data"]["to"] == "outside party 2" and body["events"][1]["aggregate_id"] == "outside party 1"
    assert Y not in repr(body) and Z not in repr(body) and "memo" not in repr(body)


# ---- the findings --------------------------------------------------------------------------------------------------------------------------

async def test_the_ledger_checks_count_the_scopes_own_events_only(monkeypatch):
    events = [_evt("n1", NOW - DAY, A, Y, idem=None), _evt("n2", NOW - DAY, THEIRS, Y, idem=None),
              _evt("ok", NOW - DAY, B, Y), _evt("fx", NOW - 2 * DAY, Y, A, etype="FxRouteRefunded"),
              _evt("fx2", NOW - 2 * DAY, Y, THEIRS, etype="FxRouteRefunded"), _evt("old", NOW - 9 * DAY, A, Y, idem=None)]
    ledger = _Ledger(events)
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    body = await al.findings(_Session(), _grant(), ISSUER, al.validate("ledger_findings", {"start": (NOW - 7 * DAY).isoformat()}, NOW))
    got = {f["key"]: (f["count"], f["samples"]) for f in body["findings"]}
    assert got == {"idem_null_balance_moving": (1, ["n1"]), "ledger_unknown_kind": (0, []), "supply_breach_events": (0, []),
                   "fx_refund_deadletter": (1, ["fx"]), "cross_frame_refunded": (0, [])}, got
    assert body["complete"] is True and body["events_read"] == 3
    assert all(p["parties"] == ",".join(sorted([A, B])) for p in _searches(ledger))


# ---- the grant's read list and the read log ------------------------------------------------------------------------------------------------

def test_a_grant_serves_the_reads_it_was_opened_with():
    ledger_reads = {"ledger_search", "ledger_trace", "ledger_findings"}
    for scope in ("developer", "organization"):
        assert ledger_reads <= set(ag.reads_for(scope, 2)) and not ledger_reads & set(ag.reads_for(scope, 1))
        assert set(ag.reads_for(scope, 1)) | ledger_reads == set(ag.reads_for(scope, 2))
        assert set(ag.reads_for(scope, None)) == set(ag.reads_for(scope, 1)), "a grant from before the column reads the old list"
    for scope in ("frame_money", "frame_compliance"):
        assert not ledger_reads & set(ag.READS[scope]), "the frame-wide scopes get no ledger search"
    assert ag.READS_VERSION == 2
    names = [r["name"] for r in ag.public(_grant(version=1))["reads_available"]]
    assert names == ["account", "transactions", "openings"]
    assert [r["name"] for r in ag.public(_grant(version=2))["reads_available"]][-3:] == ["ledger_search", "ledger_trace", "ledger_findings"]


async def test_a_grant_opened_now_is_written_with_the_read_list_its_owner_is_shown(monkeypatch):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    grantee = SimpleNamespace(id=9, deleted_at=None, is_suspended=False)

    async def resolve(db, body):
        return grantee

    async def not_remote(db, body, scope=None):
        return None

    async def nobody(db, g):
        return []

    async def refresh(row):
        pass
    monkeypatch.setattr(ag, "_resolve_grantee", resolve)
    monkeypatch.setattr(ag, "_remote_grantee", not_remote)
    monkeypatch.setattr(ag, "_audited_people", nobody)
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    db = _Session()
    db.refresh = refresh
    out = await ag.issue(db, ISSUER, {"scope_kind": "developer", "grantee": "9", "purpose": "year-end audit", "expires_in_days": 7})
    assert [row.reads_version for row in db.added] == [ag.READS_VERSION], "the row keeps the list a grant opened now serves"
    assert db.committed == 1 and out["reads_version"] == ag.READS_VERSION
    assert [r["name"] for r in out["reads_available"]][-3:] == ["ledger_search", "ledger_trace", "ledger_findings"]


@pytest.fixture
def serving(monkeypatch):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    holder = {}

    async def grant(db, grant_id):
        return holder.get("grant")

    async def issuer(db, g):
        return ISSUER

    async def nobody(db, g):
        return []

    async def none_this_hour(db, grant_id):
        return 0
    monkeypatch.setattr(ag, "_grant", grant)
    monkeypatch.setattr(ag, "_issuer_still_holds", issuer)
    monkeypatch.setattr(ag, "_audited_people", nobody)
    monkeypatch.setattr(ag, "_reads_last_hour", none_this_hour)
    monkeypatch.setattr(tt, "_es_get", _Ledger([_evt("e1", NOW - dt.timedelta(hours=1), A, Y)]).get)
    return holder


async def test_a_grant_opened_before_the_ledger_reads_does_not_serve_them(serving):
    serving["grant"] = _grant(version=1)
    r = await refused_async(ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={}))
    assert (r.status, r.code) == (403, "out_of_scope") and "ledger_search" not in r.sentence
    serving["grant"] = _grant(version=2)
    out = await ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={})
    assert [e["id"] for e in out["data"]["events"]] == ["e1"]


async def test_the_read_log_keeps_the_checked_question_beside_its_fingerprint(serving):
    serving["grant"] = _grant()
    db = _Session()
    params = {"start": (NOW - 2 * DAY).isoformat(), "event_type": "TokensTransferred", "limit": "20"}
    out = await ag.serve_read(db, SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params=params)
    row = db.added[-1]
    assert row.question == out["data"]["question"] and row.question["event_type"] == ["TokensTransferred"] and row.question["limit"] == 20
    assert row.params_sha256 == ag.params_digest(row.question) and db.committed == 1
    db2 = _Session()
    await ag.serve_read(db2, SimpleNamespace(id=9), "agr_test", "ledger_findings", endpoint="/x", params={})
    assert db2.added[-1].question["start"] and db2.added[-1].question["end"]


async def test_a_read_that_does_not_take_a_question_is_logged_without_one(serving, monkeypatch):
    serving["grant"] = _grant()

    async def account(db, grant, issuer):
        return {"profile": {"id": 1}}
    monkeypatch.setitem(ag.READS["developer"], "account", (account, "the account"))
    db = _Session()
    await ag.serve_read(db, SimpleNamespace(id=9), "agr_test", "account", endpoint="/x", params={})
    assert db.added[-1].question is None and db.added[-1].params_sha256 == ag.params_digest({})
    r = await refused_async(ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "account", endpoint="/x", params={"limit": "5"}))
    assert (r.status, r.code) == (422, "unknown_parameter")
    r = await refused_async(ag.serve_read(_Session(), SimpleNamespace(id=8), "agr_test", "account", endpoint="/x", params={"limit": "5"}))
    assert (r.status, r.code) == (404, "not_found"), "someone else's grant is not found, whatever they ask"


async def test_a_ledger_read_that_cannot_be_logged_is_not_served(serving):
    serving["grant"] = _grant()
    r = await refused_async(ag.serve_read(_Session(commit_fails=True), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={}))
    assert (r.status, r.code) == (503, "read_not_logged")


async def test_the_policy_service_judges_the_question_and_refuses_when_it_holds_no_audit_policy(serving, monkeypatch):
    from agentvault_registry import opa_client, opa_shadow
    serving["grant"] = _grant()
    seen = []

    async def answers(result):
        async def query(path, input_data):
            seen.append((path, input_data))
            return {"_latency_ms": 1.0} if result is None else {"result": result, "_latency_ms": 1.0}
        return query
    monkeypatch.setattr(opa_client, "opa_enabled", lambda: True)
    monkeypatch.setattr(opa_shadow, "opa_enforce", lambda: True)
    monkeypatch.setattr(opa_client, "query_opa", await answers(None))
    with pytest.raises(opa_shadow.OpaPolicyNotLoaded) as e:
        await ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={"limit": "20"})
    assert e.value.status_code == 503
    path, facts = seen[-1]
    assert path == "agentvault/audit/allow"
    assert facts == {"grant_live": True, "is_grantee": True, "read_in_scope": True, "issuer_holds": True, "method": "GET", "scope_kind": "developer",
                     "read_name": "ledger_search", "ledger_read": True, "question_keys": ["limit"], "question_valid": True,
                     "window_seconds": 86400, "limit": 20, "offset": 0}
    monkeypatch.setattr(opa_client, "query_opa", await answers(False))
    r = await refused_async(ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={}))
    assert (r.status, r.code) == (403, "policy")
    monkeypatch.setattr(opa_client, "query_opa", await answers(True))
    r = await refused_async(ag.serve_read(_Session(), SimpleNamespace(id=9), "agr_test", "ledger_search", endpoint="/x", params={"limit": "500"}))
    assert (r.status, r.code) == (422, "parameter"), "the policy service can only refuse more, never pass a question Python refuses"
    assert seen[-1][1]["question_valid"] is False


# ---- an auditor on another registry ------------------------------------------------------------------------------------------------------

def test_the_card_carries_the_question_and_only_when_there_is_one(monkeypatch):
    from agentvault_registry.services import audit_passport, code_passport as cp
    monkeypatch.setattr(cp, "home_standing", lambda dev, agent: "active")
    dev, agent = SimpleNamespace(id=7, display_name="Ada"), SimpleNamespace(did=A)
    p = audit_passport.card_payload(dev, agent, "asia", "agr_x", "ledger_search", NOW, {"limit": 20, "party": B})
    assert p["params"] == {"limit": "20", "party": B} and p["read"] == "ledger_search" and p["purpose"] == "audit_read"
    assert "params" not in audit_passport.card_payload(dev, agent, "asia", "agr_x", "account", NOW)


async def test_the_home_refuses_an_oversized_question_before_it_signs_anything(monkeypatch):
    from agentvault_registry.services import audit_passport
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    many = {f"k{i}": "v" for i in range(9)}
    for params in (many, {"start": "x" * 201}):
        status, body = await audit_passport.relay_read(None, SimpleNamespace(id=7), "asia", "agr_x", "ledger_search", None, params)
        assert status == 422, body


async def test_the_audited_registry_reads_the_question_off_the_verified_card(monkeypatch):
    from agentvault_registry.services import audit_passport, code_passport as cp, exchange_passport
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    asked = {}

    async def rows(db):
        return []

    async def verified(db, did, env, home_hint=None):
        return True

    async def serve(db, actor, grant_id, read_name, *, endpoint, params=None, remote=None, remote_home=None):
        asked.update(read=read_name, params=params, remote=remote)
        return {"ok": True}
    monkeypatch.setattr(cp, "card_refusal", lambda env, now, purpose=None: None)
    monkeypatch.setattr(cp, "_peer_rows", rows)
    monkeypatch.setattr(cp, "bind_home", lambda *a, **kw: ({"name": "asia"}, None))
    monkeypatch.setattr(exchange_passport, "verify_devcard_envelope", verified)
    monkeypatch.setattr(ag, "serve_read", serve)
    card = {"grant_id": "agr_x", "read": "ledger_search", "home_registry": "asia", "agent_did": A, "developer_ref": "7", "standing": "active",
            "params": {"limit": "20"}}
    assert await audit_passport.accept_read(None, "spiffe://asia", {"dev_card": {"payload": card}}) == (200, {"ok": True})
    assert asked == {"read": "ledger_search", "params": {"limit": "20"}, "remote": ("asia", "7")}
    del card["params"]
    await audit_passport.accept_read(None, "spiffe://asia", {"dev_card": {"payload": card}})
    assert asked["params"] == {}, "a card from an older home asks no question"
    card["params"] = ["limit", "20"]
    assert await audit_passport.accept_read(None, "spiffe://asia", {"dev_card": {"payload": card}}) == (
        403, {"code": "card_malformed", "detail": "the card's question is not a set of named values"})


# ---- the transactions read names the parties the same way ----------------------------------------------------------------------------------

async def test_the_transactions_read_names_every_party_outside_the_owners_agents_and_drops_the_memo(monkeypatch):
    agents = [{"did": A, "creator_developer_id": 1, "organization_id": None, "created_at": NOW - 3 * DAY},
              {"did": B, "creator_developer_id": 1, "organization_id": None, "created_at": NOW - 3 * DAY},
              {"did": THEIRS, "creator_developer_id": 2, "organization_id": None, "created_at": NOW - 3 * DAY}]
    events = [_evt("t1", NOW - dt.timedelta(hours=1), A, Y, txid="x1"), _evt("t2", NOW - dt.timedelta(hours=2), Z, B, txid="x2"),
              _evt("t3", NOW - dt.timedelta(hours=3), Y, A, txid="x3"),
              _evt("t4", NOW - dt.timedelta(hours=4), "system", A, etype="TokensIssued", target_agent_id=A, txid="x4"),
              _evt("t5", NOW - dt.timedelta(hours=5), THEIRS, Y)]
    monkeypatch.setattr(tt, "_es_get", _Ledger(events).get)
    body = await ag._developer_transactions(_Session(agents), _grant(), SimpleNamespace(id=1, created_at=NOW - 4 * DAY))
    got = [(t["id"], t["from"], t["to"], t["aggregate_id"]) for t in body["transactions"]]
    assert got == [("t1", A, "outside party 1", A), ("t2", "outside party 2", B, "outside party 2"), ("t3", "outside party 1", A, "outside party 1"),
                   ("t4", "system", A, "system")], got
    assert body["agents"] == sorted([A, B]) and body["total"] == 4
    t1, t4 = body["transactions"][0], body["transactions"][3]
    assert t1["data"] == {"amount": "1.5", "transaction_id": "x1", "from": A, "to": "outside party 1"} and t1["amount"] == "1.5"
    assert t4["data"]["target_agent_id"] == A and t4["data"]["from"] == "system"
    flat = repr(body)
    assert "memo" not in flat and "rent for flat" not in flat and Y not in flat and Z not in flat and THEIRS not in flat


# ---- a developer grant covers the agents its owner owns now --------------------------------------------------------------------------------

FORMER, OWNER_NOW, MEMBER = 1, 2, 3     # FORMER created the organization, its treasury and an agent in it, then handed it on to OWNER_NOW
IN_ORG = "did:theprotocol:eu.theprotocol.cloud:66666666-0000-4000-8000-000000000066"
LISTED = "did:theprotocol:eu.theprotocol.cloud:55555555-0000-4000-8000-000000000055"
HANDED_ON = {
    "agents": [{"did": A, "creator_developer_id": FORMER, "organization_id": ORG, "created_at": NOW - 9 * DAY},
               {"did": B, "creator_developer_id": FORMER, "organization_id": None, "created_at": NOW - 9 * DAY},
               {"did": TREASURY, "creator_developer_id": FORMER, "organization_id": None, "created_at": NOW - 9 * DAY},
               {"did": LISTED, "creator_developer_id": FORMER, "organization_id": None, "created_at": NOW - 9 * DAY},
               {"did": IN_ORG, "creator_developer_id": MEMBER, "organization_id": ORG, "created_at": NOW - 8 * DAY}],
    "orgs": [{"id": ORG, "owner_id": OWNER_NOW, "treasury_agent_did": TREASURY}],
    "listings": [{"treasury_agent_did": LISTED, "organization_id": ORG}],
}


async def test_a_former_owners_developer_grant_reaches_no_account_of_the_organization():
    got = await al.scope_parties(_Session(**HANDED_ON), _grant("developer", str(FORMER)), SimpleNamespace(id=FORMER))
    assert got == [B], "the agent in the organization, its treasury and its listing's treasury belong to whoever owns it now"


async def test_a_members_agent_in_an_organization_is_out_of_the_members_developer_scope():
    assert await al.scope_parties(_Session(**HANDED_ON), _grant("developer", str(MEMBER)), SimpleNamespace(id=MEMBER)) == []


async def test_the_owner_keeps_what_they_created_in_their_organization_and_never_what_others_created():
    still = {**HANDED_ON, "orgs": [{"id": ORG, "owner_id": FORMER, "treasury_agent_did": TREASURY}]}
    got = await al.scope_parties(_Session(**still), _grant("developer", str(FORMER)), SimpleNamespace(id=FORMER))
    assert got == sorted([A, B, TREASURY, LISTED])
    assert await al.scope_parties(_Session(**HANDED_ON), _grant("developer", str(OWNER_NOW)), SimpleNamespace(id=OWNER_NOW)) == []


async def test_the_account_and_transactions_reads_of_a_former_owner_leave_the_organizations_accounts_out(monkeypatch):
    from agentvault_registry.routers import developers

    async def export(current_developer, db):
        return {"profile": {"display_name": "F"}, "agents": [{"did": d} for d in (A, B, TREASURY, LISTED)], "webhooks": []}
    monkeypatch.setattr(developers, "export_my_account", export)
    db, issuer = _Session(**HANDED_ON), SimpleNamespace(id=FORMER, created_at=NOW - 10 * DAY)
    body = await ag._developer_account(db, _grant("developer", str(FORMER)), issuer)
    assert [a["did"] for a in body["agents"]] == [B]
    events = [_evt("t1", NOW - dt.timedelta(hours=1), TREASURY, Y, txid="x1"), _evt("t2", NOW - dt.timedelta(hours=2), B, Y, txid="x2"),
              _evt("t3", NOW - dt.timedelta(hours=3), A, Y, txid="x3")]
    ledger = _Ledger(events)
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    body = await ag._developer_transactions(db, _grant("developer", str(FORMER)), issuer)
    assert body["agents"] == [B] and [t["id"] for t in body["transactions"]] == ["t2"]
    assert _searches(ledger) and all(p["parties"] == B for p in _searches(ledger))


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")


# ---- 91-AO: an organization's grant covers each agent for its own time there ----------------------------------------------------------------

def _times(*rows):
    return [{"agent_did": did, "organization_id": org, "since": since, "until": until} for did, org, since, until in rows]


async def _organization_search(monkeypatch, events, times, **question):
    from agentvault_registry.services import org_treasury

    async def treasury(db, org_id):
        return TREASURY
    monkeypatch.setattr(org_treasury, "resolve_org_treasury_did", treasury)
    monkeypatch.setattr(tt, "_es_get", _Ledger(events).get)
    asked = {"start": (NOW - 30 * DAY).isoformat(), "end": NOW.isoformat(), **question}
    return await al.search(_Session(times=times), _grant("organization", ORG), ISSUER, al.validate("ledger_search", asked, NOW))


async def test_an_agent_that_joined_shows_nothing_of_before_in_no_answer_and_no_page(monkeypatch):
    events = [_evt("before", NOW - 20 * DAY, A, Y), _evt("also-before", NOW - 11 * DAY, Y, A), _evt("after", NOW - 9 * DAY, A, Y),
              _evt("treasury", NOW - 25 * DAY, TREASURY, Y)]
    times = _times((A, ORG, NOW - 10 * DAY, None))
    body = await _organization_search(monkeypatch, events, times)
    assert [e["id"] for e in body["events"]] == ["after", "treasury"], "the treasury is the organization's for the whole time"
    assert (body["count"], body["truncated"]) == (2, False)
    body = await _organization_search(monkeypatch, events, times, limit=2)
    assert [e["id"] for e in body["events"]] == ["after", "treasury"] and body["truncated"] is False, "no page is counted from before"


async def test_an_agent_that_left_counts_for_its_time_and_one_that_moved_until_and_from(monkeypatch):
    events = [_evt("in", NOW - 25 * DAY, A, Y), _evt("gone", NOW - 15 * DAY, A, Y),
              _evt("theirs-early", NOW - 25 * DAY, THEIRS, Y), _evt("theirs-late", NOW - 5 * DAY, THEIRS, Y)]
    times = _times((A, ORG, None, NOW - 20 * DAY), (A, "org-2", NOW - 20 * DAY, None),        # moved from here to another
                   (THEIRS, "org-2", None, NOW - 10 * DAY), (THEIRS, ORG, NOW - 10 * DAY, None))      # and one the other way
    body = await _organization_search(monkeypatch, events, times)
    assert [e["id"] for e in body["events"]] == ["theirs-late", "in"]


async def test_a_partner_that_is_not_yet_in_is_outside_at_that_moment(monkeypatch):
    events = [_evt("early", NOW - 15 * DAY, TREASURY, A), _evt("late", NOW - 5 * DAY, TREASURY, A)]
    body = await _organization_search(monkeypatch, events, _times((A, ORG, NOW - 10 * DAY, None)))
    late, early = body["events"]
    assert late["data"]["to"] == A and early["data"]["to"] == "outside party 1"


async def test_an_agent_outside_the_window_is_not_asked_for_and_not_to_be_named(monkeypatch):
    times = _times((A, ORG, None, NOW - 90 * DAY), (THEIRS, ORG, None, None))
    with pytest.raises(ag.AuditRefusal) as refused_:
        await _organization_search(monkeypatch, [], times, party=A)
    assert refused_.value.code == "party_outside_grant"
    assert (await al.scope_parties(_Session(times=times), _grant("developer", "1"), ISSUER)) == sorted([A, B])

