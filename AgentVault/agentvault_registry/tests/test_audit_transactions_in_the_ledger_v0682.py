"""V0682 82-S3 (F11): an audit grant's transactions read asks the ledger for the owner's agents, and says what it covers.

The developer scope's "transactions" read (services/audit_grants.py _developer_transactions) asked the store for the
oldest 10,000 events of the whole frame (GET /api/v1/events/?limit=10000, the listing's chronological order) and kept
the owner's, so on a frame past 10,000 events an outside auditor was served none of the owner's later transactions,
under an answer that read as complete. It asks the store's forensic search now, by party (the parties the transaction
export reads: aggregate, data.from, data.to, data.agent_did), newest first, window by window (31 days, the search's
widest) from now back to the day before the owner's account or the first of its agents was created, at most 40 accounts
per read, pages of 1,000, each event once. The answer carries `window` (what it covers) and `complete` (false when the
read stopped at 10,000 transactions). A store that does not echo the parties filter (an older store answers it with every
account's events) is refused: 503, nothing served.

The read is called as serve_read calls it; the agents come from a stand-in session that answers the columns the
statement selects, and the store from a stand-in ledger that answers the listing as the store does (oldest first, capped)
and the forensic search as the store does (window, types, parties, order with the id as tiebreak, offset pages, the echo)
and refuses what the store refuses (a window over 31 days, an empty or oversized parties list, a page over 1,000).
RED on F8 (18ba4f309): a busy frame's later transactions are missing; the cap neither flags the answer incomplete nor
keeps the newest; an older store's unfiltered answer is served; no read asks by party. Controls: an unreachable ledger
is refused as before; an owner with no agents is answered empty without asking the ledger; an imported agent's history
from before its row was created is read (the floor is the account's creation, the earlier of the two).
A guard (82-S3 review): a store that echoes the parties filter but answers every account's events in the window has its
answer filtered again by the registry (its own in-scope check and its transaction types); red when either is removed.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import teg_transactions as tt
from agentvault_registry.services import audit_grants as ag

NOW = dt.datetime.now(dt.timezone.utc)
DAY = dt.timedelta(days=1)
MINE = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
OTHER = "did:theprotocol:eu.theprotocol.cloud:cccccccc-0000-4000-8000-00000000000c"


def _did(i: int) -> str:
    return f"did:theprotocol:eu.theprotocol.cloud:{i:08x}-0000-4000-8000-000000000000"


def _xfer(eid, ts, frm, to, etype="TokensTransferred"):
    return {"id": eid, "event_type": etype, "aggregate_id": frm, "ts": ts, "data": {"from": frm, "to": to, "amount": "1"}}


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    """The owner's agents, answered with exactly the columns the statement selects (none of them in an organization; no organization or
    listing table rows)."""

    def __init__(self, agents):
        self.agents = agents

    async def execute(self, stmt):
        cols = list(stmt.selected_columns)
        if cols[0].table.name != "agents":
            return _Rows([])
        return _Rows([tuple(a.get(c.name) for c in cols) for a in self.agents])


def _parties_of(e):
    return {v for v in (e["aggregate_id"], e["data"].get("from"), e["data"].get("to"), e["data"].get("agent_did")) if v}


def _ser(e):
    return {"id": e["id"], "event_type": e["event_type"], "aggregate_id": e["aggregate_id"], "data": e["data"],
            "timestamp": e["ts"].isoformat()}


class _Ledger:
    """The store as the registry meets it through teg_transactions._es_get (parsed JSON, or None when it does not answer)."""

    def __init__(self, events, *, knows_parties=True, answers=True, filters=True):
        # filters=False: the store echoes the filters it was asked for but answers every event in the window
        self.events, self.knows_parties, self.answers, self.filters, self.calls = events, knows_parties, answers, filters, []
        self.answered: list = []

    async def get(self, path, params=None):
        params = dict(params or {})
        self.calls.append((path, params))
        if not self.answers:
            return None
        if path == "/api/v1/events/":                 # the listing: chronological, the oldest first, at most `limit`
            rows = sorted(self.events, key=lambda e: (e["ts"], e["id"]))[: int(params.get("limit", 100))]
            return [_ser(e) for e in rows]
        assert path == "/api/v1/forensics/search", path
        start, end = dt.datetime.fromisoformat(params["start"]), dt.datetime.fromisoformat(params["end"])
        assert start < end and end - start <= dt.timedelta(days=31), ("the store refuses this window", params)
        assert 1 <= int(params["limit"]) <= 1000, params
        types = {t for t in str(params.get("event_type") or "").split(",") if t}
        rows = [e for e in self.events if start <= e["ts"] <= end and (not types or not self.filters or e["event_type"] in types)]
        applied = {"event_type": params.get("event_type")}
        if self.knows_parties and params.get("parties") is not None:
            names = {p.strip() for p in params["parties"].split(",") if p.strip()}
            assert 1 <= len(names) <= 100, ("the store refuses this parties list", len(names))
            if self.filters:
                rows = [e for e in rows if names & _parties_of(e)]
            applied["parties"] = params["parties"]
        desc = params.get("order", "desc") == "desc"
        rows.sort(key=lambda e: (e["ts"], e["id"]), reverse=desc)
        off, lim = int(params.get("offset", 0)), int(params["limit"])
        page = rows[off: off + lim]
        self.answered += [e["id"] for e in page]
        return {"events": [_ser(e) for e in page], "count": len(page), "truncated": len(page) == lim, "applied_filters": applied}


async def _read(monkeypatch, ledger, agents, owner_created=None):
    monkeypatch.setattr(tt, "_es_get", ledger.get)
    issuer = SimpleNamespace(id=1, created_at=owner_created)
    return await ag._developer_transactions(_Session(agents), SimpleNamespace(scope_kind="developer"), issuer)


def _searches(ledger):
    return [p for (path, p) in ledger.calls if path == "/api/v1/forensics/search"]


async def test_red_a_busy_frames_later_transactions_are_all_read_newest_first(monkeypatch):
    # 12,000 events between other accounts over 60 days (200 a day): the oldest 10,000 end ten days ago
    events = [_xfer(f"x{i:05d}", NOW - 60 * DAY + i * dt.timedelta(minutes=7.2), OTHER, _did(i % 50)) for i in range(12000)]
    events += [_xfer("m-old", NOW - 45 * DAY, MINE, OTHER), _xfer("m-week", NOW - 5 * DAY, OTHER, MINE),
               _xfer("m-hour", NOW - dt.timedelta(hours=1), MINE, OTHER),
               _xfer("m-card", NOW - 2 * DAY, MINE, OTHER, etype="AgentCardUpdated")]           # not a transaction
    ledger = _Ledger(events)
    body = await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 50 * DAY}], owner_created=NOW - 55 * DAY)
    assert [t["id"] for t in body["transactions"]] == ["m-hour", "m-week", "m-old"], body["transactions"]
    assert body["total"] == 3 and body["complete"] is True and body["agents"] == [MINE]
    assert body["window"]["start"] == (NOW - 56 * DAY).isoformat(), body["window"]       # the account's creation, less a day
    searches = _searches(ledger)
    assert searches and all(p["parties"] == MINE for p in searches), searches
    assert [path for (path, _p) in ledger.calls if path != "/api/v1/forensics/search"] == []
    # the windows are contiguous, at most 31 days, from now back to the floor
    spans = [(dt.datetime.fromisoformat(p["start"]), dt.datetime.fromisoformat(p["end"])) for p in searches]
    assert dt.datetime.fromisoformat(body["window"]["end"]) == spans[0][1] and spans[-1][0] == NOW - 56 * DAY
    assert all(a[0] == b[1] for a, b in zip(spans, spans[1:])), spans


async def test_red_many_agents_are_read_40_at_a_time_and_each_transaction_once(monkeypatch):
    agents = [{"did": _did(i), "created_at": NOW - 3 * DAY} for i in range(45)]
    events = [_xfer("between", NOW - DAY, _did(0), _did(44)),                # two of the owner's agents, in different reads
              _xfer("in", NOW - 2 * DAY, OTHER, _did(41)), _xfer("theirs", NOW - DAY, OTHER, OTHER)]
    ledger = _Ledger(events)
    body = await _read(monkeypatch, ledger, agents, owner_created=NOW - 3 * DAY)
    assert [t["id"] for t in body["transactions"]] == ["between", "in"], body["transactions"]
    names = [p["parties"].split(",") for p in _searches(ledger)]
    assert names and max(len(n) for n in names) == 40 and sorted({d for n in names for d in n}) == sorted(a["did"] for a in agents)


async def test_red_the_cap_keeps_the_newest_10000_and_says_the_answer_is_incomplete(monkeypatch):
    events = [_xfer(f"m{i:05d}", NOW - dt.timedelta(minutes=i + 1), MINE, OTHER) for i in range(10005)]
    ledger = _Ledger(events)
    body = await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 9 * DAY}], owner_created=NOW - 9 * DAY)
    assert body["total"] == 10000 and len(body["transactions"]) == 10000
    assert body["complete"] is False, {k: v for k, v in body.items() if k != "transactions"}
    assert body["transactions"][0]["id"] == "m00000" and body["transactions"][-1]["id"] == "m09999"


async def test_red_a_store_that_does_not_filter_by_party_is_refused_and_nothing_is_served(monkeypatch):
    ledger = _Ledger([_xfer("m1", NOW - DAY, MINE, OTHER), _xfer("t1", NOW - DAY, OTHER, OTHER)], knows_parties=False)
    with pytest.raises(ag.AuditRefusal) as e:
        await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 3 * DAY}], owner_created=NOW - 3 * DAY)
    assert (e.value.status, e.value.code) == (503, "ledger_unfiltered"), (e.value.status, e.value.code)


async def test_an_out_of_scope_event_in_an_echoed_answer_is_dropped_by_the_registry(monkeypatch):
    # the store echoes the parties filter and answers every account's events in the window (a broken filter, or an
    # answer changed on the way): the registry serves the owner's transactions alone
    events = [_xfer("mine", NOW - DAY, MINE, OTHER), _xfer("theirs", NOW - DAY, OTHER, _did(7)),
              _xfer("m-card", NOW - 2 * DAY, MINE, OTHER, etype="AgentCardUpdated")]
    ledger = _Ledger(events, filters=False)
    body = await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 3 * DAY}], owner_created=NOW - 3 * DAY)
    assert {"theirs", "m-card"} <= set(ledger.answered), ledger.answered       # the store did hand them over
    assert [t["id"] for t in body["transactions"]] == ["mine"], body["transactions"]
    assert body["total"] == 1 and body["complete"] is True


async def test_control_a_ledger_that_does_not_answer_is_refused(monkeypatch):
    ledger = _Ledger([], answers=False)
    with pytest.raises(ag.AuditRefusal) as e:
        await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 3 * DAY}], owner_created=NOW - 3 * DAY)
    assert (e.value.status, e.value.code) == (503, "ledger_unreachable")


async def test_control_an_owner_without_agents_is_answered_empty_without_asking_the_ledger(monkeypatch):
    ledger = _Ledger([_xfer("t1", NOW - DAY, OTHER, OTHER)])
    body = await _read(monkeypatch, ledger, [], owner_created=NOW - 3 * DAY)
    assert (body["agents"], body["transactions"], body["total"]) == ([], [], 0) and ledger.calls == []


async def test_control_an_imported_agents_history_from_before_its_row_is_read(monkeypatch):
    # the agent was imported ten days ago (its row is new; its DID and its ledger history are not): the account is older
    ledger = _Ledger([_xfer("before-import", NOW - 150 * DAY, MINE, OTHER), _xfer("after", NOW - 2 * DAY, OTHER, MINE)])
    body = await _read(monkeypatch, ledger, [{"did": MINE, "created_at": NOW - 10 * DAY}], owner_created=NOW - 200 * DAY)
    assert sorted(t["id"] for t in body["transactions"]) == ["after", "before-import"], body["transactions"]
