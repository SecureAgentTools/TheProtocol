"""87-ES2: the copy between networks keeps only the events somebody there reads (`CROSS_FRAME_COPY_MODE`), with no database.

  1. the switch: `all` is the default; an unknown word and an unreadable list both read as `all` and say so;
  2. the list's digest and the peer's answer: only the header of exactly this list makes a page a filtered one;
  3. the position rule (pure): a page that was not stored leaves it; a filtered page moves it to what the peer scanned through, never past the
     peer's settled seq, even when nothing in the page was kept; an unfiltered page moves it to its highest seq; never back;
  4. one turn of a peer copied by `read`, with a fake session: the peer filtered, an older peer that did not, a page with nothing kept, a page that
     could not be stored (and the same page again), a peer that refuses the list, a failed fetch;
  5. the loop: `all` calls the old fetch and not the filtered one, `read` the other way round, and `read` is never made without its copy point;
  6. the copy points: one row per change of setting, none for a store that was never switched;
  7. the export route: the filter, the window, the bound and the headers; and a caller that sends none of the new parameters gets what it always got.

Run:  python -m pytest tests/test_foreign_copy_87es2.py   or   python tests/test_foreign_copy_87es2.py
No database: the sessions are fakes. DATABASE_URL only has to be set for the import (nothing connects).
"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
PEER = "peer.invalid"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _fc():
    return _load("foreign_copy_pure", "src/services/foreign_copy.py")


def _replicator():
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import src.services.cross_frame_replicator as mod
    return mod


def _list_file(types):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump({"version": 1, "types": types}, f)
    f.close()
    return f.name


# ───────────────────────────── 1. the switch ─────────────────────────────

def test_the_default_is_all_and_an_unknown_word_reads_as_all_and_says_so():
    fc = _fc()
    assert fc.resolve_mode(None) == ("all", True)
    assert fc.resolve_mode("") == ("all", True)
    assert fc.resolve_mode("ALL") == ("all", True)
    assert fc.resolve_mode(" read ") == ("read", True)
    assert fc.resolve_mode("readonly") == ("all", False), "an unknown word is `all` and not recognised"
    mode, types, notes = fc.effective_copy("yes please", path=_list_file(["A"]))
    assert mode == "all" and types is None and notes and "neither 'all' nor 'read'" in notes[0]


def test_read_with_a_list_copies_by_it_and_all_ignores_the_list():
    fc = _fc()
    path = _list_file(["B", "A"])
    assert fc.effective_copy("read", path=path) == ("read", ("A", "B"), [])
    assert fc.effective_copy("all", path=path) == ("all", None, [])


def test_read_with_an_unreadable_or_invalid_list_copies_everything_and_says_so():
    fc = _fc()
    for path in ("/nonexistent/list.json", _list_file([]), _list_file(["bad name!"]), _list_file(["A", "A"])):
        mode, types, notes = fc.effective_copy("read", path=path)
        assert mode == "all" and types is None, path
        assert notes and "copying everything" in notes[0], path
    bad = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    bad.write("{not json")
    bad.close()
    assert fc.effective_copy("read", path=bad.name)[0] == "all"


# ───────────────────────── 2. the list's digest and the answer ─────────────────────────

def test_the_digest_is_the_same_for_the_same_set_in_any_order_and_differs_for_another():
    fc = _fc()
    assert fc.digest(["B", "A", "B"]) == fc.digest(["A", "B"])
    assert fc.digest(["A", "B"]) != fc.digest(["A", "B", "C"])
    assert fc.applied_header(["B", "A"]) == fc.applied_header(["A", "B"])
    assert fc.applied_header(["A", "B"]).endswith(";n=2")


def test_only_the_header_of_exactly_this_list_makes_an_answer_a_filtered_one():
    fc = _fc()
    types = ["A", "B"]
    assert fc.answer_applied_filter({fc.HEADER_APPLIED: fc.applied_header(types)}, types) is True
    assert fc.answer_applied_filter({}, types) is False, "an older peer sends no header"
    assert fc.answer_applied_filter({fc.HEADER_APPLIED: fc.applied_header(["A"])}, types) is False, "a peer that applied another list"
    assert fc.answer_applied_filter({fc.HEADER_APPLIED: ""}, types) is False


def test_the_types_parameter_is_parsed_strictly():
    fc = _fc()
    assert fc.parse_types_param("B,A,B") == ["A", "B"]
    assert fc.parse_types_param(None) == []
    for bad in ("", ",", "A,b c", "A;DROP", "x" * 101, ",".join(f"T{i}" for i in range(fc.MAX_TYPES + 1))):
        try:
            fc.parse_types_param(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad[:30]!r}")


def test_filter_events_keeps_only_the_listed_types_and_counts_the_rest():
    fc = _fc()
    page = [{"event_type": "A", "seq": 1}, {"event_type": "X", "seq": 2}, {"seq": 3}, "junk", {"event_type": "B", "seq": 4}]
    kept, dropped = fc.filter_events(page, ["A", "B"])
    assert [e["seq"] for e in kept] == [1, 4] and dropped == 3
    assert fc.filter_events(None, ["A"]) == ([], 0)


# ───────────────────────────── 3. the position rule ─────────────────────────────

def test_a_page_that_was_not_stored_leaves_the_position():
    fc = _fc()
    page = [{"seq": 9}]
    assert fc.next_position(5, page, stored=False, applied=True, scanned_through=900, settled=900) == 5
    assert fc.next_position(5, page, stored=False, applied=False, scanned_through=None, settled=None) == 5


def test_a_filtered_page_moves_to_what_the_peer_scanned_even_when_nothing_was_kept():
    fc = _fc()
    assert fc.next_position(5, [], stored=True, applied=True, scanned_through=50_005, settled=60_000) == 50_005


def test_the_position_never_passes_the_peers_settled_seq():
    fc = _fc()
    assert fc.next_position(5, [{"seq": 40}], stored=True, applied=True, scanned_through=900, settled=100) == 100, \
        "a seq at or below the settled seq can still be committed late, so the position stops there"
    assert fc.next_position(5, [], stored=True, applied=True, scanned_through=900, settled=None) == 900


def test_an_unfiltered_page_moves_to_its_highest_seq_as_before():
    fc = _fc()
    page = [{"seq": 7}, {"seq": 9}, {"seq": 8}]
    assert fc.next_position(5, page, stored=True, applied=False, scanned_through=None, settled=None) == 9
    assert fc.next_position(5, page, stored=True, applied=False, scanned_through=500, settled=600) == 9, \
        "a peer that did not apply the filter says nothing that may move the position past the page"
    assert fc.next_position(5, [], stored=True, applied=False, scanned_through=None, settled=None) == 5


def test_the_position_never_moves_back():
    fc = _fc()
    assert fc.next_position(500, [{"seq": 9}], stored=True, applied=True, scanned_through=100, settled=100) == 500
    assert fc.next_position(500, [{"seq": 9}], stored=True, applied=False, scanned_through=None, settled=None) == 500
    assert fc.next_position(None, [], stored=True, applied=False, scanned_through=None, settled=None) == 0


# ───────────────────────── 4. one turn of a peer copied by `read` ─────────────────────────

class _Row:
    status = "active"
    url = "https://peer.invalid"
    last_seq = 4
    last_timestamp = None


class _Result:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class _Fake:
    """A fake session and the module's collaborators, recording what the turn wrote."""

    def __init__(self, page=None, store_answer=0, plain_events=None, last_point=None, record_fails=False):
        self.page, self.store_answer, self.plain_events = page, store_answer, plain_events or []
        self.last_point, self.record_fails = last_point, record_fails
        self.updates, self.added, self.stored_batches = [], [], []
        self.page_calls, self.plain_calls, self.types_asked = 0, 0, []

    def session(self):
        fake = self

        class _S:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, stmt):
                from sqlalchemy.sql.dml import Update
                if isinstance(stmt, Update):
                    fake.updates.append(stmt.compile().params)
                    return None
                if "cross_frame_copy_points" in str(stmt):
                    if fake.record_fails:
                        raise RuntimeError("database is down")
                    return _Result(fake.last_point)
                return _Result(_Row())

            def add(self, obj):
                fake.added.append(obj)

            async def commit(self):
                return None

        return _S()

    async def fetch_page(self, url, since_seq, types, limit=1000):
        self.page_calls += 1
        self.types_asked.append((since_seq, tuple(types)))
        return self.page

    async def fetch_plain(self, url, since_seq=0):
        self.plain_calls += 1
        return self.plain_events

    async def store(self, frame_id, events):
        self.stored_batches.append([e.get("id") for e in events])
        return self.store_answer


def _install(mod, fake):
    saved = (mod.async_session_maker, mod._fetch_remote_page, mod._fetch_remote_events, mod._store_foreign_events_bulk)
    mod.async_session_maker = fake.session
    mod._fetch_remote_page = fake.fetch_page
    mod._fetch_remote_events = fake.fetch_plain
    mod._store_foreign_events_bulk = fake.store
    return saved


def _uninstall(mod, saved):
    mod.async_session_maker, mod._fetch_remote_page, mod._fetch_remote_events, mod._store_foreign_events_bulk = saved


def _turn(page, store_answer=0, types=("A", "B"), plain_events=None):
    mod = _replicator()
    fake = _Fake(page=page, store_answer=store_answer, plain_events=plain_events)
    saved = _install(mod, fake)
    try:
        out = asyncio.run(mod._read_turn(PEER, _Row(), "https://peer.invalid", 4, tuple(types)))
    finally:
        _uninstall(mod, saved)
    return out, fake, mod


def _event(i, etype="A", ts="2026-12-20T10:00:00Z"):
    return {"id": f"e{i}", "seq": i, "event_type": etype, "timestamp": ts}


def test_a_peer_that_filtered_and_sent_nothing_still_moves_the_position_to_what_it_scanned():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[], applied=True, scanned_through=50_004, settled=70_000)
    (position, newest, stored_at, failed, more), fake, _ = _turn(page)
    assert position == 50_004 and not failed and stored_at is None
    assert fake.stored_batches == [], "nothing was sent, so nothing is stored"
    assert len(fake.updates) == 1 and fake.updates[0]["last_seq"] == 50_004, fake.updates
    assert more is True, "the window ended below the peer's settled seq: the next turn goes on at once"


def test_a_filtered_page_is_stored_whole_and_the_position_follows_the_scan_not_the_last_event():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[_event(10), _event(20, "B")], applied=True, scanned_through=300, settled=300)
    (position, _n, stored_at, failed, more), fake, _ = _turn(page, store_answer=2)
    assert fake.stored_batches == [["e10", "e20"]] and position == 300 and stored_at is not None and not failed
    assert more is False, "the scan reached the settled seq of the peer"


def test_an_older_peer_that_ignored_the_filter_is_filtered_here_and_the_position_is_the_pages_top():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[_event(10, "A"), _event(11, "Z"), _event(12, "Z")], applied=False, scanned_through=None, settled=None)
    (position, *_), fake, _ = _turn(page, store_answer=1)
    assert fake.stored_batches == [["e10"]], "only the listed type is stored"
    assert position == 12, "the two dropped events were looked at: the position passes them"
    assert fake.updates[0]["last_seq"] == 12


def test_an_older_peer_page_with_nothing_on_the_list_moves_the_position_without_storing():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[_event(10, "Z"), _event(11, "Y")], applied=False)
    (position, *_), fake, _ = _turn(page)
    assert fake.stored_batches == [] and position == 11


def test_a_page_that_could_not_be_stored_leaves_the_position_and_the_same_page_is_stored_next_time():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[_event(10)], applied=True, scanned_through=300, settled=300)
    (position, _n, stored_at, failed, _more), fake, m = _turn(page, store_answer=None)
    assert position == 4 and failed and stored_at is None, "a restart mid page: the store failed, the position stays"
    assert fake.updates == [], "no position is written for a page that was not stored"
    assert m.replication_store_failures().get(PEER, 0) >= 1
    # the next turn gets the same page and the store works: idempotent on (frame, event id), so asking twice stores nothing twice
    (position2, *_), fake2, _ = _turn(page, store_answer=1)
    assert fake2.stored_batches == [["e10"]] and position2 == 300


def test_a_peer_that_refuses_the_list_gets_a_plain_fetch_and_everything_is_copied():
    mod = _replicator()
    refused = mod.FetchedPage(refused=True)
    plain = [_event(10, "Z"), _event(11, "A")]
    (position, *_), fake, _ = _turn(refused, store_answer=2, plain_events=plain)
    assert fake.plain_calls == 1 and fake.stored_batches == [["e10", "e11"]], "copy more, never less"
    assert position == 11


def test_a_failed_fetch_changes_nothing():
    mod = _replicator()
    (position, newest, stored_at, failed, more), fake, _ = _turn(mod.FetchedPage(ok=False))
    assert (position, stored_at, failed, more) == (4, None, False, False)
    assert fake.stored_batches == [] and fake.updates == []


# ───────────────────────────── 5. the loop and the copy point ─────────────────────────────

def _loop_once(mode_word, list_types, fake):
    """Run the first turn of _peer_poll_loop under CROSS_FRAME_COPY_MODE=mode_word, then stop it at its first sleep."""
    mod = _replicator()
    mod._copy_point_seen.clear()
    mod._copy_notes_logged.clear()
    saved = _install(mod, fake)
    saved_sleep = asyncio.sleep
    saved_env = os.environ.get("CROSS_FRAME_COPY_MODE"), os.environ.get("FOREIGN_COPY_TYPES_FILE")

    async def _stop(_s):
        raise asyncio.CancelledError()

    asyncio.sleep = _stop
    if mode_word is None:
        os.environ.pop("CROSS_FRAME_COPY_MODE", None)
    else:
        os.environ["CROSS_FRAME_COPY_MODE"] = mode_word
    if list_types is None:
        os.environ.pop("FOREIGN_COPY_TYPES_FILE", None)
    elif isinstance(list_types, str):
        os.environ["FOREIGN_COPY_TYPES_FILE"] = list_types
    else:
        os.environ["FOREIGN_COPY_TYPES_FILE"] = _list_file(list_types)
    try:
        async def _run():
            try:
                await mod._peer_poll_loop(PEER)
            except asyncio.CancelledError:
                pass
        asyncio.run(_run())
    finally:
        asyncio.sleep = saved_sleep
        _uninstall(mod, saved)
        for key, old in zip(("CROSS_FRAME_COPY_MODE", "FOREIGN_COPY_TYPES_FILE"), saved_env):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
    return mod


def test_all_calls_the_old_fetch_and_never_the_filtered_one():
    mod = _replicator()
    fake = _Fake(page=mod.FetchedPage(ok=True), plain_events=[_event(5, "Z")], store_answer=1)
    _loop_once(None, ["A"], fake)
    assert fake.plain_calls == 1 and fake.page_calls == 0
    assert fake.stored_batches == [["e5"]], "`all` stores every type, as before this order"
    assert fake.added == [], "a store that was never switched has no copy point"
    assert fake.updates and fake.updates[0]["last_seq"] == 5


def test_an_unknown_mode_word_and_an_unreadable_list_both_copy_everything():
    mod = _replicator()
    for word, types in (("reed", ["A"]), ("read", "/nonexistent/list.json")):
        fake = _Fake(page=mod.FetchedPage(ok=True), plain_events=[_event(5, "Z")], store_answer=1)
        _loop_once(word, types, fake)
        assert fake.page_calls == 0 and fake.plain_calls == 1, (word, "the old fetch, every type")
        assert fake.stored_batches == [["e5"]], word
        assert fake.added == [], (word, "a store that copies everything records no partial copy point")


def test_read_asks_by_type_after_its_copy_point_is_recorded():
    mod = _replicator()
    page = mod.FetchedPage(ok=True, events=[_event(10)], applied=True, scanned_through=100, settled=100)
    fake = _Fake(page=page, store_answer=1)
    mod2 = _loop_once("read", ["B", "A"], fake)
    assert fake.page_calls == 1 and fake.plain_calls == 0
    assert fake.types_asked == [(4, ("A", "B"))], "the list goes out sorted, with the position the turn started from"
    assert len(fake.added) == 1, "one copy point"
    point = fake.added[0]
    assert (point.frame_id, point.mode, point.from_seq, point.types) == (PEER, "read", 4, ["A", "B"])
    assert fake.updates and fake.updates[0]["last_seq"] == 100
    assert mod2._copy_point_seen[PEER][0] == "read"


def test_a_copy_point_that_cannot_be_recorded_makes_the_turn_copy_everything():
    mod = _replicator()
    fake = _Fake(page=mod.FetchedPage(ok=True, events=[_event(10)], applied=True, scanned_through=100, settled=100),
                 plain_events=[_event(5, "Z")], store_answer=1, record_fails=True)
    mod2 = _loop_once("read", ["A"], fake)
    assert fake.page_calls == 0 and fake.plain_calls == 1, "a partial copy is never made without the row that says from where it is partial"
    assert fake.stored_batches == [["e5"]] and fake.added == []
    assert PEER not in mod2._copy_point_seen, "a failed record is asked for again at the next turn"


# ───────────────────────────── 6. the copy points ─────────────────────────────

def test_a_copy_point_is_due_when_the_setting_differs_from_the_last_row():
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    from src.services import copy_points as cp
    from src.services import foreign_copy as fc
    sha_ab = fc.digest(["A", "B"])
    assert cp.setting_differs(None, None, "all", None) is False, "never switched, still `all`: nothing to record"
    assert cp.setting_differs(None, None, "read", ["A", "B"]) is True
    assert cp.setting_differs("read", sha_ab, "read", ["B", "A"]) is False, "the same set in another order"
    assert cp.setting_differs("read", sha_ab, "read", ["A", "B", "C"]) is True, "a type added: a new point"
    assert cp.setting_differs("read", sha_ab, "all", None) is True, "back to `all`"
    assert cp.setting_differs("all", None, "all", None) is False
    assert cp.setting_differs("all", None, "read", ["A"]) is True


def test_a_type_added_to_the_list_records_a_new_point_at_the_then_position():
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    from src.services import copy_points as cp
    from src.services import foreign_copy as fc

    class _Db:
        def __init__(self, last):
            self.last, self.added = last, []

        async def execute(self, stmt):
            return _Result(self.last)

        def add(self, obj):
            self.added.append(obj)

    last = SimpleNamespace(mode="read", types_sha=fc.digest(["A", "B"]))
    same, grown = _Db(last), _Db(last)
    assert asyncio.run(cp.record_if_changed(same, "f", "read", ["B", "A"], 900)) is False and same.added == []
    assert asyncio.run(cp.record_if_changed(grown, "f", "read", ["A", "B", "C"], 900)) is True
    (row,) = grown.added
    assert (row.mode, row.from_seq, row.types) == ("read", 900, ["A", "B", "C"]), "copied from then on, not backwards"
    assert row.types_sha == fc.digest(["A", "B", "C"])


def _facts_for(rows):
    """copy_points.facts over a fake session that returns these rows (oldest first), as the table would."""
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    from src.services import copy_points as cp

    class _Scalars:
        def all(self):
            return rows

    class _Res:
        def scalars(self):
            return _Scalars()

    class _Db:
        async def execute(self, stmt):
            return _Res()

    return asyncio.run(cp.facts(_Db()))


def _point(pid, mode, from_seq, types=None):
    from src.services import foreign_copy as fc
    return SimpleNamespace(id=pid, frame_id="f", mode=mode, from_seq=from_seq, at=None, types=types,
                           types_sha=fc.digest(types) if types else None)


def test_a_peer_stays_partial_from_its_first_read_row_on_also_after_a_return_to_all():
    """Between the two points only the listed types were copied: what else the peer wrote then is missing for good, so the flag does not clear."""
    assert _facts_for([]) == {}, "a peer with no row has no facts here (the replicator says partial False for it)"
    only_read = _facts_for([_point(1, "read", 980, ["A", "B"])])["f"]
    assert only_read["partial"] is True and only_read["mode"] == "read"
    back = _facts_for([_point(1, "read", 980, ["A", "B"]), _point(2, "all", 1500)])["f"]
    assert back["partial"] is True, "after a return to all the copy is still missing what was not on the list in between"
    assert back["mode"] == "all" and back["from_seq"] == 1500 and [h["mode"] for h in back["history"]] == ["all", "read"]
    again = _facts_for([_point(1, "read", 980, ["A"]), _point(2, "all", 1500), _point(3, "read", 2000, ["A", "B"])])["f"]
    assert again["partial"] is True and again["mode"] == "read" and again["from_seq"] == 2000
    whole = _facts_for([_point(1, "all", 100)])["f"]
    assert whole["partial"] is False, "a peer whose rows never say read was copied whole"


# ───────────────────────────── 7. the export route ─────────────────────────────

class _ExportDb:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    async def execute(self, stmt):
        self.sql.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))
        rows = self.rows

        class _R:
            def scalars(self):
                return SimpleNamespace(all=lambda: rows)

        return _R()


def _row(seq, etype="A"):
    return SimpleNamespace(id=f"00000000-0000-0000-0000-{seq:012d}", event_type=etype, aggregate_id="agg", aggregate_type="Agent", data={},
                           event_metadata={}, timestamp=__import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc),
                           version=1, source_service="t", idempotency_key=None, seq=seq)


def _export(rows=(), **kw):
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fastapi import Response
    import src.routers.events as ev
    args = dict(since=None, since_seq=100, limit=1000, event_type=None, event_types=None, window=None, settled=False, response=Response(),
                db=_ExportDb(list(rows)), auth={})
    args.update(kw)

    async def _bound(db, response, seq_name, header):
        response.headers[header] = "120000"
        return 120_000

    saved = ev._settled_bound
    ev._settled_bound = _bound
    try:
        out = asyncio.run(ev.export_events(**args))
    finally:
        ev._settled_bound = saved
    return out, args["response"], args["db"]


def test_a_filtered_export_names_the_types_and_the_window_in_its_query_and_answers_the_headers():
    out, resp, db = _export([_row(105), _row(110, "B")], event_types="B,A", settled=True)
    sql = db.sql[0]
    assert "events.event_type IN ('A', 'B')" in sql, sql
    assert "events.seq <= 50100" in sql, "the window: since_seq + 50000, below the settled bound"
    assert resp.headers["X-Event-Types-Applied"] == _fc().applied_header(["A", "B"])
    assert resp.headers["X-Scanned-Through-Seq"] == "50100", "fewer than `limit` events: the whole window was looked through"
    assert [e.seq for e in out] == [105, 110]


def test_the_scan_never_passes_the_settled_bound_and_a_full_page_ends_at_its_last_event():
    _, resp, db = _export([], event_types="A", settled=True, since_seq=119_990)
    assert "events.seq <= 120000" in db.sql[0], "settled bound 120000 is below since_seq + the window"
    assert resp.headers["X-Scanned-Through-Seq"] == "120000"
    out, resp2, _ = _export([_row(101), _row(102)], event_types="A", settled=True, limit=2)
    assert resp2.headers["X-Scanned-Through-Seq"] == "102", "a page cut by its limit has looked through only to its last event"


def test_without_the_settled_bound_the_peer_does_not_say_how_far_it_looked():
    _, resp, _ = _export([], event_types="A", settled=False)
    assert "X-Event-Types-Applied" in resp.headers and "X-Scanned-Through-Seq" not in resp.headers


def test_the_window_is_capped_by_the_peer():
    os.environ["EXPORT_SCAN_WINDOW"] = "2000"
    try:
        _, resp, db = _export([], event_types="A", settled=False, window=900_000)
    finally:
        os.environ.pop("EXPORT_SCAN_WINDOW", None)
    assert "events.seq <= 2100" in db.sql[0]


def test_the_filter_is_refused_with_400_when_it_is_malformed_or_cannot_be_applied():
    from fastapi import HTTPException
    for kw in (dict(event_types=""), dict(event_types="A,bad name"), dict(event_types="A", event_type="A"),
               dict(event_types="A", since_seq=None, since="2026-12-20T00:00:00Z")):
        try:
            _export([], **kw)
        except HTTPException as e:
            assert e.status_code == 400, (kw, e.status_code)
            continue
        raise AssertionError(f"accepted {kw}")


def test_a_caller_that_sends_none_of_the_new_parameters_gets_what_it_always_got():
    out, resp, db = _export([_row(101, "Z")], settled=False)
    assert "IN (" not in db.sql[0] and "X-Event-Types-Applied" not in resp.headers and "X-Scanned-Through-Seq" not in resp.headers
    assert [e.seq for e in out] == [101]
    _, resp2, db2 = _export([], event_type="Z", settled=True)
    assert "events.event_type = 'Z'" in db2.sql[0] and "X-Scanned-Through-Seq" not in resp2.headers


def test_the_shipped_list_file_loads_and_says_what_the_decision_says():
    """The file the image ships (made by scripts/foreign_copy_list.py): TokensTransferred is on it (the canary and the push notice read it) and
    TransactionFeeCollected is not (the canary needs no fee event); an event the ledger writes under two names is on it under both."""
    fc = _fc()
    shipped = Path(fc.DEFAULT_FILE)
    assert shipped.is_file(), shipped
    doc = json.loads(shipped.read_text(encoding="utf-8"))
    loaded = fc.load_types(shipped)
    assert list(loaded) == doc["types"] == sorted(set(doc["types"]))
    types = set(loaded)
    assert "TokensTransferred" in types and "UnitsTransferred" in types
    assert "TransactionFeeCollected" not in types and "LedgerBalanceChanged" not in types
    assert {"CrossFrameTransferSettled", "CrossFrameTransferInitiated", "CrossFrameTransferRefunded", "ReputationChanged"} <= types
    assert set(doc["readers"]) <= types and set(doc["retiring"]) <= types
    assert all(doc["readers"].get(t) for t in types if t not in doc["retiring"]), "a listed type with no reader and no retirement"
    assert doc["release"].startswith("V") and doc["version"] == 1


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # the runner prints every failure and exits non-zero
                failed += 1
                print("FAIL", name, "::", repr(e)[:400])
    sys.exit(1 if failed else 0)
