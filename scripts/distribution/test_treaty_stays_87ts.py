"""87-TS: the stays check (treaty_stays.py) against a scripted database: no docker, no network.

The fake `run` stands in for the container's psql: it understands exactly the statements the module sends (the table list, the per-table counts with
`ILIKE ANY`, the per-kind and per-column counts, the column list) over an in-memory set of tables, so a row left in a table, a value standing whole in a
column and a table that cannot be read are all real cases here."""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_stays as ts  # noqa: E402
from treaty_walk import Refused  # noqa: E402


class FakeDb:
    """tables = {name: [ {column: value, ...}, ... ]}; `broken` = tables whose count raises."""

    def __init__(self, tables, broken=()):
        self.tables, self.broken, self.calls = tables, set(broken), 0

    @staticmethod
    def _matches(text, pats):
        for p in pats:
            core = p[1:-1] if p.startswith("%") and p.endswith("%") else p
            core = core.replace("\\_", "_").replace("\\%", "%").replace("\\\\", "\\")
            if core.lower() in text.lower():
                return True
        return False

    def __call__(self, container, sql, timeout=300, statement_ms=None):
        self.slow_calls = getattr(self, 'slow_calls', 0) + (1 if statement_ms else 0)
        self.calls += 1
        if sql.startswith("SELECT tablename"):
            return [[t] for t in self.tables]
        if sql.startswith("SELECT agent_did, name FROM agent_cards"):
            rows = [r for r in self.tables.get("agent_cards", []) if r.get("agent_did") and 8 <= len(r.get("name", "")) <= 100]
            return [[rows[0]["agent_did"], rows[0]["name"]]] if rows else []
        m = re.match(r"SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='([^']+)'", sql)
        if m:
            rows = self.tables[m.group(1)]
            return [[c] for c in (rows[0] if rows else {})]
        out = []
        for part in sql.split(" UNION ALL "):
            m = re.match(r"SELECT (?:'([^']+)', )?count\(\*\) FROM \"([^\"]+)\"(?: WHERE (.+))?$", part)
            assert m, part
            label, table, where = m.group(1), m.group(2), m.group(3)
            if table in self.broken:
                raise RuntimeError(f'relation "{table}" cannot be read')
            pats = re.findall(r"'((?:[^']|'')*)'", where.split("ILIKE", 1)[1])
            pats = [p.replace("''", "'") for p in pats]
            col = re.match(r'"[^"]+"\."([^"]+)"::text', where)
            n = 0
            for row in self.tables[table]:
                text = str(row.get(col.group(1), "")) if col else "(" + ",".join(str(v) for v in row.values()) + ")"
                if self._matches(text, pats):
                    n += 1
            out.append([label, str(n)] if label else [str(n)])
        return out


NEEDLES = ["sandbox-a.theprotocol.cloud"]


def world():
    return {"agent_cards": [{"id": 1, "name": "own agent", "card": "{}"}],
            "security_audit_logs": [{"id": 1, "msg": "boot"}],
            "events": [{"id": 1, "kind": "x"}]}


def test_a_snapshot_counts_the_rows_that_mention_a_needle_in_every_table():
    w = world()
    w["security_audit_logs"].append({"id": 2, "msg": "call from sandbox-a.theprotocol.cloud"})
    snap = ts.count_tables("p-db", NEEDLES, FakeDb(w))
    assert snap == {"agent_cards": 0, "security_audit_logs": 1, "events": 0}


def test_a_table_that_gained_rows_off_the_list_is_failed_and_on_the_list_it_is_not():
    before = {"registry": {"agent_cards": 0, "security_audit_logs": 1}}
    after = {"registry": {"agent_cards": 2, "security_audit_logs": 4}}
    rows = ts.judge(before, after, {("registry", "security_audit_logs"): "audit rows name the other network's agent"})
    by = {r["table"]: r for r in rows}
    assert by["agent_cards"]["verdict"] == ts.FAILED and "not on the list" in by["agent_cards"]["why"]
    assert by["security_audit_logs"]["verdict"] == ts.PASS
    assert ts.exit_code(rows) == 1
    assert ts.exit_code([r for r in rows if r["verdict"] == ts.PASS]) == 0


def test_control_a_row_left_in_a_table_not_on_the_list_is_found_by_the_snapshot_and_failed_by_the_judge():
    w = world()
    before = {"registry": ts.count_tables("p-db", NEEDLES, FakeDb(w))}
    w["agent_cards"].append({"id": 2, "name": "left behind", "card": "home sandbox-a.theprotocol.cloud"})
    after = {"registry": ts.count_tables("p-db", NEEDLES, FakeDb(w))}
    rows = ts.judge(before, after, ts.load_allowed())
    assert [(r["table"], r["verdict"]) for r in rows] == [("agent_cards", ts.FAILED)]
    assert ts.exit_code(rows) == 1


def test_an_unreadable_table_is_not_measured_and_hides_no_other_table():
    w = world()
    w["events"].append({"id": 2, "kind": "sandbox-a.theprotocol.cloud"})
    snap = ts.count_tables("p-es-db", NEEDLES, FakeDb(w, broken=["agent_cards"]))
    assert snap["agent_cards"] is None and snap["events"] == 1 and snap["security_audit_logs"] == 0
    rows = ts.judge({"store": {"agent_cards": 0, "events": 0, "security_audit_logs": 0}}, {"store": snap}, {})
    assert {r["table"]: r["verdict"] for r in rows} == {"agent_cards": ts.NOT_MEASURED, "events": ts.FAILED}
    assert ts.exit_code(rows) == 1


def test_a_snapshot_that_holds_the_table_only_once_is_not_measured_never_a_pass():
    rows = ts.judge({"registry": {"a": 0}}, {"registry": {"a": 0, "b": 5}}, {})
    assert rows == [dict(db="registry", table="b", before=None, after=5, verdict=ts.NOT_MEASURED, why="the table is in one snapshot only")]


def test_fewer_rows_than_before_is_not_a_failure():
    assert ts.judge({"registry": {"t": 3}}, {"registry": {"t": 1}}, {}) == []


def test_the_list_file_is_well_formed_and_does_not_hold_the_chat_tables():
    allowed = ts.load_allowed()
    assert allowed, "the list is empty"
    assert {db for db, _ in allowed} <= {"registry", "ledger", "store"}
    # session-lead, 2026-12-20: on V0687 the sender refuses a chat to the other network before anything is stored, so these three must stay untouched
    for t in ("conversations", "conversation_participants", "chat_federation_outbox"):
        assert ("registry", t) not in allowed, t
    raw = json.load(open(ts.DEFAULT_ALLOWED))
    assert len({(r["db"], r["table"]) for r in raw}) == len(raw), "a table is on the list twice"
    assert all(len(r["reason"]) >= 20 for r in raw)


def test_a_table_on_the_list_without_a_reason_is_refused(tmp_path):
    p = tmp_path / "l.json"
    p.write_text(json.dumps([{"db": "registry", "table": "t", "reason": "x"}]))
    with pytest.raises(ValueError):
        ts.load_allowed(str(p))


def test_only_sandbox_containers_are_read():
    for name in ("eu-db", "asia-registry-db", "theprotocol-db", "amsterdam-db"):
        with pytest.raises(Refused):
            ts.psql(name, "SELECT 1")
    assert ts.like("sandbox-a.theprotocol.cloud") == "%sandbox-a.theprotocol.cloud%"
    with pytest.raises(ValueError):
        ts.like("a'; drop table x; --")


def test_render_says_the_counts_first():
    before = {"registry": {"a": 0, "b": 0}, "ledger": {"c": 0}}
    rows = ts.judge(before, {"registry": {"a": 1, "b": 0}, "ledger": {"c": 2}}, {("ledger", "c"): "the ledger keeps the move of a payment across"})
    text = ts.render(rows, before)
    assert text.splitlines()[0].startswith("WHAT STAYS: 3 tables") and "1 FAILED" in text.splitlines()[0] and "1 table(s) left rows on the list" in text


# ── WHAT stays: the fixtures' own values, whole, in every column ──────────────────────────────────────────────

VALUES = {"account_email": "ts-account-1a2b3c4d@treatysuite.example", "agent_name": "treatysuite-a-1a2b3c4d",
          "org_text": "Treaty suite organization free text 1a2b3c4d", "agent_display": "Treaty Suite Agent 1a2b3c4d"}


def test_values_that_cannot_be_searched_whole_are_named_not_dropped():
    good, bad = ts.check_values({"account_id": "5003", "agent_name": "treatysuite-a-1a2b3c4d", "org_name": "", "agent_text": 'say "hi" to everyone'})
    assert good == {"agent_name": "treatysuite-a-1a2b3c4d"}
    assert set(bad) == {"account_id", "org_name", "agent_text"} and "amount" in bad["account_id"]
    with pytest.raises(ValueError):
        ts.check_values({"nickname": "whatever it is"})


def test_the_search_names_table_column_and_kind_and_reads_a_json_column():
    w = world()
    w["agent_cards"].append({"id": 7, "name": VALUES["agent_name"], "card": json.dumps({"description": VALUES["org_text"], "x": 1})})
    w["security_audit_logs"].append({"id": 9, "msg": "contact " + VALUES["account_email"]})
    hits = ts.search_values("p-db", VALUES, FakeDb(w))
    got = {(h["table"], h["column"], h["kind"]): h["count"] for h in hits}
    assert got == {("agent_cards", "name", "agent_name"): 1, ("agent_cards", "card", "org_text"): 1,
                   ("security_audit_logs", "msg", "account_email"): 1}, got


def test_two_values_where_one_holds_the_other_are_refused_because_one_hit_would_read_as_two():
    with pytest.raises(ValueError, match="holds"):
        ts.check_values({"agent_name": "treatysuite-a-1a2b3c4d", "account_email": "treatysuite-a-1a2b3c4d@treatysuite.example"})
    assert ts.check_values(VALUES)[0] == VALUES        # the real set of values stands apart


def test_a_value_is_found_whole_only_a_part_of_it_is_not_a_hit():
    w = world()
    w["agent_cards"].append({"id": 7, "name": "treatysuite-a-1a2b3c4", "card": "{}"})      # one character short of the agent name
    assert ts.search_values("p-db", VALUES, FakeDb(w)) == []


def test_control_the_planted_values_are_found_on_their_own_network_by_the_same_search():
    own = world()
    own["agent_cards"].append({"id": 1, "name": VALUES["agent_name"], "card": json.dumps({"description": VALUES["org_text"]})})
    hits = ts.search_values("sbx-alpha-db", VALUES, FakeDb(own))
    assert ts.control_found(hits, "agent_name", "agent_cards", "name")
    assert ts.control_found(hits, "org_text", "agent_cards", "card")
    assert not ts.control_found(hits, "account_email", "agent_cards", "email")
    assert not ts.control_found(ts.search_values("sbx-alpha-db", VALUES, FakeDb(world())), "agent_name", "agent_cards", "name"), \
        "a search that finds nothing must not pass the control"


def test_a_hit_not_on_the_list_is_failed_one_on_the_list_is_not_and_an_unreadable_database_is_not_measured():
    hits = [{"table": "agent_cards", "column": "name", "kind": "agent_name", "count": 1},
            {"table": "conversations", "column": "title", "kind": "agent_display", "count": 2}]
    allowed = {("registry", "agent_cards", "name", "agent_name"): "the peer registry lists the agent it was told about, by name"}
    rows = ts.judge_values({"registry": hits, "ledger": None, "store": []}, {"account_id": "too short"}, allowed)
    verdicts = {(r["db"], r["table"], r["kind"]): r["verdict"] for r in rows}
    assert verdicts[("registry", "agent_cards", "agent_name")] == ts.PASS
    assert verdicts[("registry", "conversations", "agent_display")] == ts.FAILED
    assert verdicts[("ledger", "", "")] == ts.NOT_MEASURED and verdicts[("", "", "account_id")] == ts.NOT_MEASURED
    assert ts.exit_code(rows) == 1
    failed = [r for r in rows if r["verdict"] == ts.FAILED][0]
    assert "registry.conversations.title" in failed["why"] and "agent_display" in failed["why"]
    assert ts.render_values(rows, 4).splitlines()[0].startswith("WHAT OF OURS STAYS: 4 fixture value(s)")


def test_nothing_found_and_nothing_unsearched_exits_zero():
    rows = ts.judge_values({"registry": [], "ledger": [], "store": []}, {}, {})
    assert rows == [] and ts.exit_code(rows) == 0


def test_the_hits_list_file_is_well_formed(tmp_path):
    assert ts.load_hits_allowed() is not None
    p = tmp_path / "h.json"
    row = {"db": "registry", "table": "t", "column": "c", "kind": "agent_name", "reason": "the peer lists the agent by the name it was told"}
    p.write_text(json.dumps([row, row]))
    with pytest.raises(ValueError):
        ts.load_hits_allowed(str(p))
    p.write_text(json.dumps([dict(row, kind="nickname")]))
    with pytest.raises(ValueError):
        ts.load_hits_allowed(str(p))
    p.write_text(json.dumps([dict(row, reason="short")]))
    with pytest.raises(ValueError):
        ts.load_hits_allowed(str(p))


def test_the_control_finds_a_known_name_in_a_plain_column_and_a_json_column_or_says_it_did_not():
    w = world()
    w["agent_cards"] = [{"id": 1, "agent_did": "did:theprotocol:x1", "name": "known agent name", "card_data": json.dumps({"name": "known agent name"})}]
    ok, why, hits = ts.control_search("sbx-beta", FakeDb(w))
    assert ok and "plain column and in a JSON column" in why and {h["column"] for h in hits if h["kind"] == "agent_name"} == {"name", "card_data"}
    # a search that cannot see the JSON column does not pass its control
    w["agent_cards"][0]["card_data"] = json.dumps({"id": 7})
    ok, why, _ = ts.control_search("sbx-beta", FakeDb(w))
    assert not ok and "card_data" in why
    # a registry with no usable card has no control
    ok, why, _ = ts.control_search("sbx-beta", FakeDb({"agent_cards": []}))
    assert not ok and "no agent card" in why


class SlowDb(FakeDb):
    """A database whose batch statement times out, and whose table `events` times out even alone."""

    def __call__(self, container, sql, timeout=300, statement_ms=None):
        if sql.count("count(*)") > 1 and statement_ms is None:
            raise RuntimeError("canceling statement due to statement timeout")
        if statement_ms and '"events"' in sql:
            raise RuntimeError("canceling statement due to statement timeout")
        return super().__call__(container, sql, timeout, statement_ms)


def test_a_batch_that_times_out_is_asked_again_per_table_and_a_table_that_still_cannot_be_read_is_not_measured_never_zero_hits():
    w = world()
    w["agent_cards"].append({"id": 7, "name": VALUES["agent_name"], "card": "{}"})
    w["events"].append({"id": 5, "kind": VALUES["agent_name"]})              # the value stands in the table that cannot be read
    unread = []
    hits = ts.search_values("p-es-db", VALUES, SlowDb(w), unread=unread)
    assert unread == ["events"], unread
    assert {(h["table"], h["column"]) for h in hits} == {("agent_cards", "name")}, "the other tables were read and their hit is kept"
    rows = ts.judge_values({"store": hits}, {}, {}, {"store": unread})
    assert [r["verdict"] for r in rows if r["table"] == "events"] == [ts.NOT_MEASURED] and "could not be read in the time given" in rows[-1]["why"]
    assert ts.exit_code(rows) == 1
    # the same search over a database that answers in time reads every table, so the unread list stays empty and the hit in `events` is found
    unread2 = []
    hits2 = ts.search_values("p-es-db", VALUES, FakeDb(w), unread=unread2)
    assert unread2 == [] and {(h["table"], h["column"]) for h in hits2} == {("agent_cards", "name"), ("events", "kind")}


def test_a_table_that_holds_a_value_but_cannot_say_which_is_a_hit_never_a_pass():
    class AttrDb(FakeDb):
        def __call__(self, container, sql, timeout=300, statement_ms=None):
            if statement_ms and sql.startswith("SELECT 'account_email'"):        # the second pass (which kinds) cannot finish
                raise RuntimeError("canceling statement due to statement timeout")
            return super().__call__(container, sql, timeout, statement_ms)
    w = world()
    w["agent_cards"].append({"id": 7, "name": VALUES["agent_name"], "card": "{}"})
    hits = ts.search_values("p-db", VALUES, AttrDb(w))
    assert [(h["table"], h["kind"]) for h in hits] == [("agent_cards", "unattributed")] and "could not be read again in time" in hits[0]["column"]
    rows = ts.judge_values({"registry": hits}, {}, {})
    assert rows[0]["verdict"] == ts.FAILED and ts.exit_code(rows) == 1


def _control_world():
    w = world()
    w["agent_cards"] = [{"id": 1, "agent_did": "did:theprotocol:x1", "name": "known agent name", "card_data": json.dumps({"name": "known agent name"})}]
    return w


def test_a_network_artifact_judges_the_hits_names_the_values_not_made_and_carries_the_control():
    w = _control_world()
    w["agent_cards"].append({"id": 2, "agent_did": "did:theprotocol:x2", "name": VALUES["agent_name"], "card_data": "{}"})
    art = ts.values_artifact("sbx-beta", VALUES, {"org_id": "the organization could not be made"}, {}, FakeDb(w))
    assert art["control"][0] is True and art["searched"] == len(VALUES)
    by = {(r["verdict"], r.get("table"), r.get("kind")): r for r in art["rows"]}
    assert ("failed", "agent_cards", "agent_name") in by, "a value of the run standing in the other network's registry is red"
    assert any(r["verdict"] == "not_measured" and "not made on the other side" in r["why"] for r in art["rows"]), "a value never made is named, never clean"


def test_a_network_artifact_whose_control_finds_nothing_says_so():
    w = world()                       # no agent card with a name the search rules accept: the control has nothing to find
    art = ts.values_artifact("sbx-beta", VALUES, {}, {}, FakeDb(w))
    assert art["control"][0] is False and "no agent card" in art["control"][1]


def test_a_database_that_cannot_be_read_at_all_is_not_measured_never_clean():
    class Down(FakeDb):
        def __call__(self, container, sql, timeout=300, statement_ms=None):
            if container.endswith("-es-db"):
                raise RuntimeError("could not connect to server")
            return super().__call__(container, sql, timeout, statement_ms)
    art = ts.values_artifact("sbx-beta", VALUES, {}, {}, Down(_control_world()))
    assert any(r["verdict"] == "not_measured" and "store" in str(r.get("db")) for r in art["rows"]), art["rows"]


def test_the_chat_table_keeps_the_systems_notices_only_and_a_persons_line_stays_red():
    """chat is not carried by the treaty: the Guild's own notices stay in chat_messages, a line of a person or an agent left there does not."""
    count = {"all": 1, "person": 0}

    def run(container, sql, **kw):
        if "pg_tables" in sql:
            return [["chat_messages"]]
        if "NOT coalesce((kind = 'system'), false)" in sql:
            return [[str(count["person"])]]
        return [["chat_messages", str(count["all"])]]

    only = ts.load_only()
    assert only == {"registry": {"chat_messages": "kind = 'system'"}}
    before = {"registry": ts.count_tables("p-db", NEEDLES, run, only["registry"])}
    count.update(all=3, person=0)      # two notices of the system arrived
    notices = ts.judge(before, {"registry": ts.count_tables("p-db", NEEDLES, run, only["registry"])}, ts.load_allowed())
    assert [(r["table"], r["verdict"]) for r in notices] == [("chat_messages", ts.PASS)]
    count.update(all=4, person=1)      # and one line of a person
    rows = ts.judge(before, {"registry": ts.count_tables("p-db", NEEDLES, run, only["registry"])}, ts.load_allowed())
    assert [(r["table"], r["verdict"]) for r in rows] == [("chat_messages", ts.PASS), ("chat_messages (rows without: kind = 'system')", ts.FAILED)]
    assert ts.exit_code(rows) == 1
