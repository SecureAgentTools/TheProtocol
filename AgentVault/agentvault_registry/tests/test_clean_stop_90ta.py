"""90-TA (DESIGN_90TA, order gwo_ecb6e5f5e1f0452b315e3ac4): a registry that stops finishes what it has begun.

The mark that endless streams and long waits sleep on; the worker that sets it and still runs the app's ending; the
ending's groups and limits; a send that is cut writes its own event into the outbox under its own key; the payments'
flush under way ends by itself. No database, no network."""
import ast
import asyncio
import importlib.util
import inspect
import json
import pathlib
import time
import types

import pytest
from uvicorn import Server
from uvicorn_worker import UvicornWorker

import agentvault_registry
from agentvault_registry import ending, event_emitter, stopping
from agentvault_registry.gunicorn_worker import GRACEFUL_REQUEST_S, RegistryServer, RegistryWorker

SRC = pathlib.Path(agentvault_registry.__file__).parent


@pytest.fixture(autouse=True)
def _a_fresh_mark():
    stopping.reset_for_tests()
    yield
    stopping.reset_for_tests()


# ── the worker ───────────────────────────────────────────────────────────────────────────────────────────────────

def _body(fn):
    lines = [line.strip() for line in inspect.getsource(fn).split("\n")]
    return [line for line in lines if line and not line.startswith("#")][1:]


def test_the_serve_override_is_the_packages_own_but_for_the_server():
    assert [line.replace("RegistryServer(", "Server(") for line in _body(RegistryWorker._serve)] == _body(UvicornWorker._serve)


def test_the_server_sets_the_mark_before_uvicorns_shutdown(monkeypatch):
    seen = []

    async def _theirs(self, sockets=None):
        seen.append(stopping.is_stopping())
    monkeypatch.setattr(Server, "shutdown", _theirs)
    asyncio.run(RegistryServer.__new__(RegistryServer).shutdown())
    assert seen == [True]


def _conf():
    """The arbiter's config file: beside tests/ in a checkout, /app/gunicorn_conf.py in the image (CI stages no copy)."""
    for p in (pathlib.Path(__file__).resolve().parents[1] / "gunicorn_conf.py", pathlib.Path("/app/gunicorn_conf.py")):
        if p.is_file():
            spec = importlib.util.spec_from_file_location("registry_gunicorn_conf_90ta", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError("gunicorn_conf.py: neither beside tests/ nor at /app")


def test_what_still_runs_is_cut_and_the_ending_fits_before_gunicorn_kills():
    gunicorn_conf = _conf()
    assert RegistryWorker.CONFIG_KWARGS["timeout_graceful_shutdown"] == GRACEFUL_REQUEST_S == 20
    assert GRACEFUL_REQUEST_S + ending.TOTAL_S < gunicorn_conf.graceful_timeout
    # the payments get 2.5 s even after jobs that used all of theirs, and the flusher's own grace lies inside the most
    from agentvault_registry.services import teg_stream_proxy
    assert ending.JOBS_S + 2.5 + ending.SENDS_S + ending.LAST_S <= ending.TOTAL_S
    assert teg_stream_proxy.STREAM_STOP_GRACE_S < ending.PAYMENTS_S


# ── the mark ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_sleep_ends_at_the_mark_and_an_awaited_thing_times_out_there():
    started = time.monotonic()
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, stopping.set_stopping)
    assert await stopping.sleep(30) is True
    never = loop.create_future()
    with pytest.raises(asyncio.TimeoutError):
        await stopping.or_stop(never, 30)
    assert never.cancelled() and time.monotonic() - started < 5


async def test_without_the_mark_they_are_the_plain_waits():
    assert await stopping.sleep(0.01) is False
    done = asyncio.get_running_loop().create_future()
    done.set_result(7)
    assert await stopping.or_stop(done, 1) == 7
    with pytest.raises(asyncio.TimeoutError):
        await stopping.or_stop(asyncio.sleep(5), 0.01)


# ── no endless stream that does not ask ──────────────────────────────────────────────────────────────────────────

def _own_nodes(fn):
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _over_a_second(value):
    return not (isinstance(value, ast.Constant) and isinstance(value.value, (int, float)) and value.value <= 1)


def _streams_that_do_not_ask(source):
    """(function, why) for every async generator with a loop that a stop could not end."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        nodes = list(_own_nodes(fn))
        loops = [n for n in nodes if isinstance(n, ast.While)]
        if not loops or not any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in nodes):
            continue
        for call in (n for loop in loops for n in ast.walk(loop) if isinstance(n, ast.Call)):
            func = call.func
            if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name) or func.value.id not in ("asyncio", "_asyncio"):
                continue
            if func.attr == "sleep" and (not call.args or _over_a_second(call.args[0])):
                found.append((fn.name, "sleeps without the mark"))
            if func.attr == "wait_for":
                limit = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "timeout"), None)
                if limit is None or _over_a_second(limit):
                    found.append((fn.name, "waits without the mark"))
        if not any(isinstance(n, ast.Name) and n.id == "stopping" for n in nodes):
            found.append((fn.name, "never asks the mark"))
    return found


def _served_files():
    return [SRC / "main.py", *sorted((SRC / "routers").rglob("*.py")), *sorted((SRC / "mcp").rglob("*.py"))]


def test_no_served_stream_loops_past_a_stop():
    red = {str(p.relative_to(SRC)): got for p in _served_files() if (got := _streams_that_do_not_ask(p.read_text()))}
    assert red == {}


def test_the_check_finds_the_old_shapes():
    old = '''
async def pings():
    while True:
        await asyncio.sleep(30)
        yield 1

async def pipe(queue):
    while True:
        yield await asyncio.wait_for(queue.get(), timeout=15.0)
'''
    assert {why for _fn, why in _streams_that_do_not_ask(old)} == {"sleeps without the mark", "waits without the mark", "never asks the mark"}


async def test_the_two_mcp_keepalive_streams_end_at_the_mark():
    from agentvault_registry.mcp import server, server_admin
    for open_stream in (server.mcp_streamable_get, server_admin.admin_streamable_get):
        response = await open_stream(types.SimpleNamespace())
        got = []

        async def _read():
            async for chunk in response.body_iterator:
                got.append(chunk)
        reader = asyncio.create_task(_read())
        await asyncio.sleep(0.05)
        assert not reader.done()
        stopping.set_stopping()
        await asyncio.wait_for(reader, 2)
        assert len(got) == 1 and "serverInfo" in got[0]
        stopping.reset_for_tests()


# ── the other long waits answer what they answer at their own limit ──────────────────────────────────────────────

async def test_an_approval_wait_answers_the_pending_record_at_the_mark(monkeypatch):
    from agentvault_registry.services import chat_approvals as ca
    row = types.SimpleNamespace(status="pending", expires_at=None)

    async def _fetch(db, approval_id, fresh=False):
        return row

    async def _now(db):
        return None
    monkeypatch.setattr(ca, "fetch", _fetch)
    monkeypatch.setattr(ca, "db_now", _now)
    monkeypatch.setattr(ca, "effective_status", lambda status, expires_at, now: status)

    class _Db:
        async def rollback(self):
            pass
    asyncio.get_running_loop().call_later(0.05, stopping.set_stopping)
    started = time.monotonic()
    assert await ca.wait_until_decided(_Db(), "apr_x", 20) is row and time.monotonic() - started < 2


async def test_a_binding_wait_that_is_cut_is_not_ready_and_never_carries_on(monkeypatch):
    from agentvault_registry.core import mtls_auth
    from agentvault_registry.services import partner_binding as pb
    monkeypatch.setattr(mtls_auth, "binding_stale_seconds", lambda: 25.0)
    carried_on = []

    async def _refresh(force=False):
        carried_on.append(True)
        return set()
    monkeypatch.setattr(mtls_auth, "refresh_binding_holds", _refresh)

    async def _keep(td, **kw):
        return {"new": True, "committed_at": 100.0, "held_at": 100.0}

    async def _teg(method, body=None):
        return {"held": {"partner.example": 1}, "ready_in": 0}
    asyncio.get_running_loop().call_later(0.05, stopping.set_stopping)
    with pytest.raises(pb.BindingNotReady) as refused:
        await pb.ensure([("partner.example", None)], site="test", wait_max=30.0, keep=_keep, teg=_teg, now=lambda: 100.0)
    assert refused.value.retry_after == 26 and carried_on == []


# ── the ending ───────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_step_that_hangs_or_raises_stops_no_other_and_the_groups_run_in_turn(monkeypatch):
    monkeypatch.setattr(ending, "JOBS_S", 0.3)
    monkeypatch.setattr(ending, "PAYMENTS_S", 0.3)
    ran = []

    async def _hangs():
        await asyncio.sleep(30)

    def _raises():
        raise RuntimeError("no")

    def _mark(name):
        return lambda: ran.append(name)
    started = time.monotonic()
    await ending.run_ending([("hangs", _hangs), ("raises", _raises), ("job", _mark("job"))],
                            [("stuck payment", _hangs), ("payment", _mark("payment"))], [("client", _mark("client"))])
    assert ran == ["job", "payment", "client"] and time.monotonic() - started < 3


async def test_every_job_of_the_job_folders_is_ended_without_being_listed():
    folder = str(SRC / "background_tasks" / "a_job_nobody_listed.py")
    space = {"asyncio": asyncio}
    exec(compile("async def forever():\n    await asyncio.sleep(30)\n", folder, "exec"), space)
    job = asyncio.create_task(space["forever"]())
    bystander = asyncio.create_task(asyncio.sleep(30))
    await asyncio.sleep(0)
    assert job in ending.background_jobs() and bystander not in ending.background_jobs()
    await ending.side_by_side([], 1.0)
    assert job.cancelled() and not bystander.done()
    bystander.cancel()


# ── a send that is cut keeps its event ───────────────────────────────────────────────────────────────────────────

class _Answer:
    def __init__(self, status, slow_body=False):
        self.status, self.slow_body = status, slow_body

    async def json(self):
        if self.slow_body:
            await asyncio.sleep(30)
        return {"id": 1}

    async def text(self):
        return "no"


class _Store:
    """The event store as the emitter sees it: it keeps one event per key and answers when it is told to."""
    closed = False

    def __init__(self, status=None, slow_body=False, takes=True):
        self.status, self.slow_body, self.takes = status, slow_body, takes
        self.events, self.posts = {}, 0

    def post(self, url, data=None, headers=None):
        store = self

        class _Call:
            async def __aenter__(self):
                store.posts += 1
                key = json.loads(data)["idempotency_key"]
                duplicate = key in store.events
                if store.takes:
                    store.events.setdefault(key, data)
                if store.status is None:
                    await asyncio.sleep(30)          # the answer never comes
                return _Answer(409 if duplicate else store.status, store.slow_body)

            async def __aexit__(self, *exc):
                return False
        return _Call()


@pytest.fixture()
def send(monkeypatch):
    rows, together = [], []

    async def _enqueue(payload, key, last_error):
        await asyncio.sleep(0.02)
        rows.append((key, payload))
        return True

    async def _enqueue_all(payloads, last_error):
        together.append(len(payloads))
        rows.extend((payload["idempotency_key"], payload) for payload in payloads)
        return True
    monkeypatch.setattr(event_emitter, "_outbox_enqueue_all", _enqueue_all)

    async def _nothing(*a, **k):
        return None
    monkeypatch.setattr(event_emitter, "_outbox_enqueue", _enqueue)
    monkeypatch.setattr(event_emitter, "_outbox_enabled", lambda: True)
    monkeypatch.setattr(event_emitter, "_get_emission_policy", lambda event_type, source: event_type != "Refused")
    monkeypatch.setattr(event_emitter, "_emission_policy_cache_ts", time.monotonic())
    monkeypatch.setattr(event_emitter.EventEmitter, "_refresh_ssl_if_needed", _nothing)
    monkeypatch.setattr(event_emitter.EventEmitter, "_broadcast_to_ws", _nothing)

    def _emitter(store):
        emitter = event_emitter.EventEmitter("http://store.invalid", "k", "registry")
        emitter.session = store
        return emitter
    return types.SimpleNamespace(rows=rows, together=together, emitter=_emitter)


async def _cut(coro, after=0.05):
    task = asyncio.create_task(coro)
    await asyncio.sleep(after)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return task


async def test_a_cut_send_writes_one_row_under_the_key_it_was_sent_with_and_stands_in_the_store_once(send):
    store = _Store()                                   # the store takes the event, its answer never arrives
    emitter = send.emitter(store)
    await _cut(emitter.emit("TokensTransferred", "did:x", {"amount": "1"}))        # no key from the caller
    assert len(send.rows) == 1 and list(store.events) == [send.rows[0][0]]
    key, payload = send.rows[0]
    store.status = 201                                 # the drainer's send of that row, later
    stored = await emitter.emit(payload["event_type"], payload["aggregate_id"], payload["data"], idempotency_key=key, defer=False)
    assert stored and list(store.events) == [key] and store.posts == 2 and len(send.rows) == 1


async def test_control_without_the_wrapper_a_cut_send_leaves_nothing(send):
    emitter = send.emitter(_Store())
    await _cut(event_emitter.EventEmitter.emit.__wrapped__(emitter, "TokensTransferred", "did:x", {}))
    assert send.rows == []


@pytest.mark.parametrize("store, kwargs", [
    (_Store(status=201, slow_body=True), {}),                       # the answer had come
    (_Store(), {"defer": False}),                                  # the drainer's own send: its row is there
])
async def test_no_row_for_an_answered_send_or_the_drainers_own(send, store, kwargs):
    await _cut(send.emitter(store).emit("TokensTransferred", "did:x", {}, **kwargs))
    assert store.posts == 1 and send.rows == []


async def test_no_row_for_a_send_the_policy_refuses(send):
    refused = await send.emitter(_Store(status=201)).emit("Refused", "did:x", {})
    assert refused and send.rows == []


async def test_a_second_cut_does_not_stop_the_row(send):
    task = asyncio.create_task(send.emitter(_Store()).emit("TokensTransferred", "did:x", {}))
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.sleep(0.005)          # inside the write of the row
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(send.rows) == 1


async def test_the_ending_waits_for_the_open_sends_and_cuts_the_rest_into_the_outbox(send):
    quick, slow = send.emitter(_Store(status=201)), send.emitter(_Store())
    quick.emit_background("TokensTransferred", "did:quick", {})          # created, not yet started
    slow.emit_background("TokensTransferred", "did:slow", {})
    assert await event_emitter.finish_open_sends(0.3, 1.0) == (1, 0)
    assert [payload["aggregate_id"] for _key, payload in send.rows] == ["did:slow"]
    assert quick.session.posts == 1 and not event_emitter._OPEN_SENDS


async def test_the_ending_writes_every_owed_row_in_one_statement(send):
    slow = send.emitter(_Store())
    for n in range(200):
        slow.emit_background("TokensTransferred", f"did:{n}", {}, idempotency_key=f"xfer-{n}")
    slow.emit_background("Refused", "did:refused", {})                                   # no row: the policy refuses it
    drainer = asyncio.create_task(slow.emit("TokensTransferred", "did:drainer", {}, defer=False))   # no row: it is there
    send.emitter(_Store(status=201, slow_body=True)).emit_background("TokensTransferred", "did:answered", {})   # stored
    assert await event_emitter.finish_open_sends(0.1, 1.0) == (202, 0)          # the refused one has ended by itself
    assert send.together == [200] and len(send.rows) == 200 and not event_emitter._OPEN_SENDS and drainer.done()
    assert {key for key, _payload in send.rows} == {f"xfer-{n}" for n in range(200)}


async def test_where_the_one_statement_fails_each_send_writes_its_own(send, monkeypatch):
    async def _refused(payloads, last_error):
        return False
    monkeypatch.setattr(event_emitter, "_outbox_enqueue_all", _refused)
    slow = send.emitter(_Store())
    for n in range(3):
        slow.emit_background("TokensTransferred", f"did:{n}", {})
    assert await event_emitter.finish_open_sends(0.1, 1.0) == (3, 0)
    assert sorted(p["aggregate_id"] for _key, p in send.rows) == ["did:0", "did:1", "did:2"] and not event_emitter._OPEN_SENDS


async def test_a_row_still_being_written_when_its_time_is_over_is_counted(send, monkeypatch):
    held = asyncio.Event()

    async def _enqueue(payload, key, last_error):          # a full pool: the row waits
        await held.wait()
        send.rows.append((key, payload))
        return True

    async def _enqueue_all(payloads, last_error):
        await held.wait()
        return False
    monkeypatch.setattr(event_emitter, "_outbox_enqueue_all", _enqueue_all)
    monkeypatch.setattr(event_emitter, "_outbox_enqueue", _enqueue)
    send.emitter(_Store()).emit_background("TokensTransferred", "did:slow", {})
    assert await event_emitter.finish_open_sends(0.1, 0.1) == (1, 1)
    assert send.rows == []
    held.set()                                             # the row is written after all: nothing stays open
    await asyncio.sleep(0.05)
    assert len(send.rows) == 1 and not event_emitter._OPEN_SENDS


# ── the payments' flush ──────────────────────────────────────────────────────────────────────────────────────────

async def test_the_flush_under_way_ends_by_itself_and_only_a_late_one_is_cut(monkeypatch):
    from agentvault_registry.routers.teg_integration import TEGBulkProxy
    for seconds, grace, ends in ((0.2, 2.0, True), (30, 0.2, False)):
        proxy, finished = TEGBulkProxy(flush_interval_ms=5.0), []

        async def _flush(seconds=seconds, proxy=proxy, finished=finished):
            proxy._buffer.clear()
            await asyncio.sleep(seconds)
            finished.append(True)
        monkeypatch.setattr(proxy, "_flush", _flush)
        await proxy.start()
        proxy._buffer.append({"sender_did": "a"})
        await asyncio.sleep(0.05)                 # the flush is under way
        started = time.monotonic()
        await proxy.stop(grace_s=grace)
        assert bool(finished) is ends and time.monotonic() - started < 2


@pytest.mark.parametrize("jobs_hang, takes, ran_want", [(False, 0.8, ["payment", "client"]), (True, 0.8, ["payment", "client"]),
                                                         (True, 30, ["client"])])
async def test_the_payments_have_their_own_limit_and_never_the_time_of_what_follows(monkeypatch, jobs_hang, takes, ran_want):
    for name, value in (("TOTAL_S", 2.0), ("JOBS_S", 1.0), ("PAYMENTS_S", 1.2), ("SENDS_S", 0.3), ("LAST_S", 0.2)):
        monkeypatch.setattr(ending, name, value)
    ran = []

    async def _a_payment():
        await asyncio.sleep(takes)
        ran.append("payment")

    async def _hangs():
        await asyncio.sleep(30)
    await ending.run_ending([("job", _hangs)] if jobs_hang else [], [("payment", _a_payment)],
                            [("client", lambda: ran.append("client"))])
    assert ran == ran_want


# ── the stream's flusher ─────────────────────────────────────────────────────────────────────────────────────────

class _Stream:
    """Redis as the flusher and submit() see it: entries queue; a read returns what is there, or nothing after `block` ms."""

    def __init__(self):
        self.queue, self.reads, self.added = [], [], []

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        key, cursor = next(iter(streams.items()))
        if cursor == "0":
            return []
        self.reads.append(block)
        if not self.queue and block:
            await asyncio.sleep(block / 1000)
        took, self.queue = self.queue[:count], self.queue[count:]
        return [(key, took)] if took else []

    async def xlen(self, key):
        return len(self.queue)

    async def xadd(self, *args, **kwargs):
        self.added.append(args)


@pytest.fixture()
def flusher(monkeypatch):
    from agentvault_registry.background_tasks import vitals
    from agentvault_registry.services import teg_stream_proxy as module
    state = types.SimpleNamespace(module=module, stream=_Stream(), done=[], takes=0.2)

    async def _redis():
        return state.stream

    async def _yes(*args, **kwargs):
        return True

    async def _batch(self, entries, r):
        await asyncio.sleep(state.takes)                       # with the ledger
        state.done.extend(entry_id for entry_id, _fields in entries)
    for name, value in (("get_redis", _redis), ("try_acquire_leadership", _yes), ("renew_leadership", _yes),
                        ("release_leadership", _yes), ("STREAM_LINGER_MS", 0)):
        monkeypatch.setattr(module, name, value)
    monkeypatch.setattr(vitals, "register", _yes)
    monkeypatch.setattr(vitals, "stamp", _yes)
    monkeypatch.setattr(module.TEGStreamFlusher, "_process_batch", _batch)
    return state


async def _running_flusher(state, entries):
    running = state.module.TEGStreamFlusher()
    state.stream.queue = [(entry, {}) for entry in entries]
    await running.start()
    await asyncio.sleep(0.05)
    return running


async def test_the_batch_with_the_ledger_ends_and_what_is_queued_is_sent(flusher):
    running = await _running_flusher(flusher, ["1"])
    flusher.stream.queue += [("2", {}), ("3", {})]             # queued by other workers before the signal
    await running.stop()
    assert flusher.done == ["1", "2", "3"] and flusher.stream.queue == []


async def test_a_batch_that_outlasts_the_grace_is_cut(flusher):
    flusher.takes = 30
    running = await _running_flusher(flusher, ["1"])
    started = time.monotonic()
    await running.stop(grace_s=0.1)
    assert flusher.done == [] and running._task.done() and time.monotonic() - started < 1.5


async def test_a_flusher_waiting_for_the_lead_ends_at_once(flusher, monkeypatch):
    async def _no(*args, **kwargs):
        return False
    monkeypatch.setattr(flusher.module, "try_acquire_leadership", _no)
    running = await _running_flusher(flusher, [])
    started = time.monotonic()
    await running.stop()
    assert running._task.done() and time.monotonic() - started < 0.5


async def test_a_small_batch_is_not_read_again_without_end(flusher, monkeypatch):
    monkeypatch.setattr(flusher.module, "STREAM_LINGER_MS", 10)     # one entry, fewer than the smallest batch wanted
    monkeypatch.setattr(flusher.module, "STREAM_LINGER_MIN_BATCH", 20)
    running = await _running_flusher(flusher, ["1"])
    await asyncio.sleep(0.3)
    await running.stop()
    assert flusher.done == ["1"] and 0 not in flusher.stream.reads    # to Redis, BLOCK 0 is "wait for ever"


async def test_no_transfer_is_queued_after_the_stop_signal(flusher):
    proxy = flusher.module.TEGStreamProxy()
    proxy._started = True
    stopping.set_stopping()
    with pytest.raises(flusher.module.StreamUnavailableError) as refused:
        await proxy.submit("did:a", "did:b", "1", "0", None, "token")
    assert refused.value.enqueued is False and flusher.stream.added == []   # so the caller takes its own path


async def test_the_events_of_a_completed_transfer_are_scheduled_before_its_caller_is_answered(monkeypatch):
    from agentvault_registry.services import teg_stream_proxy as module
    order = []

    class _Ledger:
        async def post(self, url, **kwargs):
            return types.SimpleNamespace(status_code=200, text="",
                                         json=lambda: {"results": [{"status": "completed", "transaction_id": "t1"}]})

    class _Redis(_Stream):
        async def set(self, *args, **kwargs):
            return True

        async def xack(self, *args):
            return 1

        async def publish(self, channel, data):
            order.append("answer")
    monkeypatch.setattr(module, "_get_teg_client", lambda: _Ledger())
    monkeypatch.setattr(module.TEGStreamFlusher, "_emit_events_safe", lambda self, fields, result: order.append("events"))
    entry = ("1", {"req_id": "r1", "reply_to": "w", "sender_did": "did:a", "receiver_did": "did:b", "amount": "1"})
    await module.TEGStreamFlusher()._process_batch([entry], _Redis())
    assert order == ["events", "answer"]



# ── after the independent read (T1 to T8) ─────────────────────────────────────────────────────────────────────────

def _job(file, name, body="    await asyncio.sleep(seconds)\n    done.append(name)\n"):
    """A coroutine function called `name` that lies in `file` of the job folders."""
    space = {"asyncio": asyncio}
    exec(compile(f"async def {name}(seconds, done, name={name!r}):\n{body}", str(SRC / "background_tasks" / file), "exec"), space)
    return space[name]


async def test_a_piece_gets_the_time_and_a_loop_is_cut_at_once():
    done = []
    piece = asyncio.create_task(_job("reactor_base.py", "_dispatch")(0.2, done))
    endless = asyncio.create_task(_job("reactor_base.py", "_dispatch")(30, done))
    loop_ = asyncio.create_task(_job("reactor_base.py", "_ws_loop")(0.2, done))
    started = time.monotonic()
    await ending.side_by_side([], 1.0)
    assert done == ["_dispatch"] and loop_.cancelled() and not piece.cancelled() and endless.cancelled()
    assert 0.6 < time.monotonic() - started < 1.2               # the endless piece was cut near the limit, not at once


async def test_a_piece_that_a_piece_starts_is_waited_for():
    done, later = [], []

    async def _start(seconds):
        await asyncio.sleep(seconds)
        later.append(asyncio.create_task(_job("push_notify.py", "notify")(0.2, done)))
    space = {"asyncio": asyncio, "start": _start}
    exec(compile("async def _dispatch():\n    await start(0.1)\n", str(SRC / "background_tasks" / "reactor_base.py"), "exec"), space)
    first = asyncio.create_task(space["_dispatch"]())
    await ending.side_by_side([], 2.0)
    assert first.done() and done == ["notify"] and later[0].done() and not later[0].cancelled()


async def test_what_a_starter_holds_in_its_set_is_a_piece_wherever_its_code_lies():
    from agentvault_registry.background_tasks import push_notify
    done = []

    async def _a_notice():
        await asyncio.sleep(0.2)
        done.append("told")
    push_notify.spawn_notice(_a_notice())
    await ending.side_by_side([], 1.0)
    assert done == ["told"]


LOOPS = {
    ("_worker_base.py", "_run_loop"), ("account_deletion_worker.py", "run_forever"), ("agent_request_rollup.py", "run_forever"),
    ("attestation_expiry.py", "run_forever"), ("attestation_schedule_cron.py", "run_forever"), ("audit_retention_worker.py", "run_forever"),
    ("auditor_worker.py", "run_audits"), ("auto_tally.py", "run_forever"), ("canary_runner.py", "_force_fire_subscriber"),
    ("canary_runner.py", "_run_loop"), ("compliance_poller.py", "run_forever"), ("contract_reaper.py", "_loop"),
    ("eigentrust_worker.py", "run_forever"), ("eval_runner.py", "_run_loop"), ("exchange_settlement.py", "run_forever"),
    ("fiat_provider_reconciler.py", "_run_loop"), ("fiat_routed_local_reconciler.py", "_run_loop"), ("fiat_routed_reconciler.py", "_run_loop"),
    ("guild_order_reaper.py", "_loop"), ("license_drift_monitor.py", "_run_loop"), ("phone_session_reaper.py", "_loop"),
    ("reactor_base.py", "_polling_backstop_loop"), ("reactor_base.py", "_ws_loop"), ("reactor_cross_frame_initiated.py", "_periodic_flush"),
    ("reactor_cross_frame_initiated.py", "_refresh_loop"), ("reactor_helpers.py", "_note_later"), ("reactor_poller.py", "_loop"),
    ("recent_events_ring.py", "_loop"), ("revocation_drill.py", "revocation_drill_loop"), ("session_offline_watch.py", "_loop"),
    ("staking_distributor.py", "run_forever"), ("teg_partner_keeper.py", "_loop"), ("velocity_snapshot.py", "run_forever"),
    ("webhook_retry_worker.py", "_retry_loop"),
}


def _job_folder_coroutines():
    found = {}
    for folder in ("background_tasks", "tasks"):
        for path in (SRC / folder).glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.AsyncFunctionDef):
                    found.setdefault(node.name, set()).add((path.name, node.name))
    return found


def _started_by_name(path):
    """The names of the coroutines this file hands to create_task or ensure_future; main.py's startup aside."""
    tree = ast.parse(path.read_text())
    skip = set()
    if path.name == "main.py":
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "startup_event":
                skip.update(ast.walk(node))
    for node in ast.walk(tree):
        if node in skip or not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Call):
            continue
        if getattr(node.func, "attr", getattr(node.func, "id", "")) in ("create_task", "ensure_future"):
            func = node.args[0].func
            yield getattr(func, "attr", getattr(func, "id", ""))


def test_every_task_of_the_job_folders_is_a_known_piece_or_a_known_loop():
    jobs = _job_folder_coroutines()
    unknown = {}
    for path in SRC.rglob("*.py"):
        if "api_tests" in path.parts or path.name == "ending.py":
            continue
        own = set() if path.parent.name in ("background_tasks", "tasks") else {
            n.name for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.AsyncFunctionDef)}
        for name in _started_by_name(path):
            if name in own:                 # the module's own function of that name, not a job's
                continue
            for key in jobs.get(name, ()):
                if key not in ending.PIECES and key not in LOOPS:
                    unknown[key] = str(path.relative_to(SRC))
    assert unknown == {}, "started with create_task and neither in ending.PIECES nor in this test's LOOPS"
    assert not ending.PIECES & LOOPS


def test_every_named_piece_and_every_held_set_exists():
    import importlib
    everywhere = _job_folder_coroutines()
    outside = {("a2a_payment.py", "_process_settlement_async"): "routers/a2a_payment.py",
               ("fiat_onramp.py", "_process_webhook_event"): "routers/fiat_onramp.py"}
    for file, name in ending.PIECES:
        if (file, name) in outside:
            assert f"async def {name}(" in (SRC / outside[(file, name)]).read_text(), name
        elif (file, name) == ("reactor_base.py", "_dispatch"):
            assert "        async def _dispatch():" in (SRC / "background_tasks" / file).read_text()
        else:
            assert (file, name) in everywhere.get(name, set()), (file, name)
    for module, held in ending.HELD:
        assert isinstance(getattr(importlib.import_module(module), held), set), (module, held)


async def test_the_jobs_and_the_payments_end_side_by_side_and_the_rest_is_the_sends(monkeypatch):
    for name, value in (("TOTAL_S", 3.0), ("JOBS_S", 0.6), ("PAYMENTS_S", 1.0), ("SENDS_S", 1.5), ("LAST_S", 0.5)):
        monkeypatch.setattr(ending, name, value)
    asked, ran = [], []

    async def _finish(wait_s, row_s):
        asked.append((wait_s, row_s))
        return 0, 0
    monkeypatch.setattr(event_emitter, "finish_open_sends", _finish)

    async def _hangs():
        await asyncio.sleep(30)

    async def _payment():
        await asyncio.sleep(0.8)
        ran.append("paid")
    started = time.monotonic()
    await ending.run_ending([("job", _hangs)], [("payment", _payment)], [])
    assert ran == ["paid"] and time.monotonic() - started < 1.3          # beside the job, not after it
    wait_s, row_s = asked[0]                                            # about 1.7 s are left: half waits, half writes
    assert 0.6 < wait_s <= 0.9 and abs(wait_s - row_s) < 0.01
    asked.clear()
    await ending.run_ending([], [], [])                                  # nothing to do: 2.5 s are left
    wait_s, row_s = asked[0]
    assert wait_s == pytest.approx(1.25, abs=0.05) and row_s == pytest.approx(1.25, abs=0.05)
    monkeypatch.setattr(ending, "TOTAL_S", 8.0)
    asked.clear()
    await ending.run_ending([], [], [])                                  # the rows have no cap of their own
    wait_s, row_s = asked[0]
    assert wait_s == 1.5 and row_s > 5.0


async def test_a_try_of_a_send_ends_after_ten_seconds_and_leaves_its_row(send, monkeypatch):
    assert event_emitter.SEND_TRY_S == 10
    emitter = event_emitter.EventEmitter("http://127.0.0.1:1", "k", "registry")
    await emitter._ensure_session()
    assert emitter.session.timeout.total == 10
    await emitter.close()
    held = []

    async def _silent(reader, writer):
        held.append(writer)
    server = await asyncio.start_server(_silent, "127.0.0.1", 0)
    monkeypatch.setattr(event_emitter, "SEND_TRY_S", 0.3)
    emitter = event_emitter.EventEmitter(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "k", "registry")
    await emitter._ensure_session()
    started = time.monotonic()
    result = await asyncio.wait_for(emitter.emit("TokensTransferred", "did:x", {}, max_retries=1), 5)
    assert time.monotonic() - started < 2 and len(send.rows) == 1, (result, send.rows)
    await emitter.close()
    for writer in held:
        writer.close()
    server.close()


async def test_a_cut_try_after_a_4xx_keeps_its_row(send):
    class _ThenSilent(_Store):
        def post(self, url, data=None, headers=None):
            self.status = 401 if self.posts == 0 else None
            return super().post(url, data, headers)
    emitter = send.emitter(_ThenSilent(takes=False))
    await _cut(emitter.emit("TokensTransferred", "did:x", {}), after=1.3)     # the second try begins after 1 s
    assert emitter.session.posts == 2 and len(send.rows) == 1


async def test_a_wait_for_me_and_a_task_result_answer_their_own_time_limit_at_the_mark(monkeypatch):
    from agentvault_registry.mcp import mcp_tasks, tools_agent

    async def _sync(auth, cursor=None, wait_seconds=0, for_me=False):
        return {"messages": [], "next_cursor": "c7"}
    monkeypatch.setattr(tools_agent, "chat_sync", _sync)
    asyncio.get_running_loop().call_later(0.1, stopping.set_stopping)
    started = time.monotonic()
    out = await asyncio.wait_for(tools_agent.chat_wait_for_me(None, cursor="c1", max_wait_seconds=60), 3)
    assert out["woke"] is False and out["next_cursor"] == "c7" and time.monotonic() - started < 1
    stopping.reset_for_tests()

    async def _working(task_id, ctx):
        return {"status": "working"}
    monkeypatch.setattr(mcp_tasks, "get_task", _working)
    asyncio.get_running_loop().call_later(0.1, stopping.set_stopping)
    started = time.monotonic()
    rec, words = await asyncio.wait_for(mcp_tasks.wait_result("t", "c"), 3)
    assert rec is None and words.startswith("Task still executing") and time.monotonic() - started < 1


# A plain function that naps in a loop and never asks the mark, and why each of these may
NAPS_WITHOUT_THE_MARK = {
    ("main.py", "_run_topology_bfs"): "a walk over the peers, as long as the peers it has",
    ("routers/agent_locations.py", "_run_bfs_and_union"): "a walk over the peers, as long as the peers it has",
    ("routers/admin_simulation.py", "_deadman_loop"): "a loop of its own, not a caller's wait",
    ("routers/agent_mtls.py", "_fire_probe_core"): "the canary probe: the one wait a stop cuts at its own 20 s",
    ("routers/beta_access.py", "beta_access_worker"): "a loop of its own, not a caller's wait",
    ("routers/frame_invitations.py", "_refresh_trust_view"): "bounded by its caller, at most the binding wait",
    ("routers/mcp_tester.py", "_collect_emissions"): "the tester's own run",
    ("routers/mcp_tester.py", "_heartbeat"): "the tester's own run",
    ("routers/mcp_tester.py", "_pump"): "the tester's own run",
    ("routers/teg_integration.py", "_periodic_flush"): "the queue's loop, stopped by the payments' own step",
    ("routers/websocket.py", "_pubsub_listener"): "a loop of its own, not a caller's wait",
    ("routers/websocket.py", "broadcast_docker_stats"): "a socket the server closes at a stop",
    ("routers/websocket.py", "metrics_updater"): "a socket the server closes at a stop",
    ("routers/websocket.py", "send_metrics"): "a socket the server closes at a stop",
}


def _naps_without_the_mark(source):
    """Plain async functions (no stream) that sleep in a loop and never name the mark."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        nodes = list(_own_nodes(fn))
        if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in nodes) or any(isinstance(n, ast.Name) and n.id == "stopping" for n in nodes):
            continue
        calls = (c for n in nodes if isinstance(n, ast.While) for c in ast.walk(n) if isinstance(c, ast.Call))
        if any(getattr(c.func, "attr", getattr(c.func, "id", "")).endswith("sleep") for c in calls):
            found.append(fn.name)
    return found


def test_no_served_wait_in_a_plain_function_goes_without_the_mark():
    red = {(str(p.relative_to(SRC)), name) for p in _served_files() for name in _naps_without_the_mark(p.read_text())}
    assert red == set(NAPS_WITHOUT_THE_MARK)


def test_the_plain_check_finds_the_two_old_shapes():
    old = ("async def a():\n    while True:\n        await asyncio.sleep(0.5)\n\n"
           "async def b(_sleep=None):\n    sleep = _sleep or asyncio.sleep\n    while True:\n        await sleep(20)\n")
    assert _naps_without_the_mark(old) == ["a", "b"]


async def test_the_rows_of_the_one_statement_are_in_the_order_of_their_keys(monkeypatch):
    seen = []

    async def _insert(rows):
        seen.extend(row["idempotency_key"] for row in rows)
    monkeypatch.setattr(event_emitter, "_outbox_insert", _insert)
    payloads = [{"event_type": "T", "aggregate_id": "a", "idempotency_key": k} for k in ("k3", "k1", "k2")]
    assert await event_emitter._outbox_enqueue_all(payloads, "x") and seen == ["k1", "k2", "k3"]


async def test_the_two_sends_made_before_their_commit_have_a_fixed_key(monkeypatch):
    from agentvault_registry.background_tasks import contract_reaper as reaper
    seen = []

    async def _nothing(*a, **k):
        return 1
    monkeypatch.setattr(reaper.cs, "emit", lambda *a, **k: seen.append(k.get("key")))
    monkeypatch.setattr(reaper.cs, "audit", _nothing)
    monkeypatch.setattr(reaper.cs, "next_seq", _nothing)

    class _Db:
        async def execute(self, *a, **k):
            return types.SimpleNamespace(fetchall=lambda: [("ct_1", "did:x")])

        async def commit(self):
            pass
    assert await reaper._sweep_expired_offers(_Db()) == 1 and seen == ["ContractExpired:ct_1"]
    governance = (SRC / "crud" / "crud_governance.py").read_text()
    assert 'idempotency_key=f"GovernancePolicyChangeFailed:{proposal_id}"' in governance


async def test_a_stop_cuts_the_loop_and_not_the_batch_it_is_with(monkeypatch):
    from agentvault_registry.background_tasks import reactor_cross_frame_initiated as rx
    queue = next(value for value in vars(rx).values() if isinstance(value, type) and hasattr(value, "_periodic_flush")
                 and hasattr(value, "submit"))()
    sent = []

    async def _flush(force):
        batch, queue._buf = queue._buf, []
        await asyncio.sleep(0.2)
        for payload, future in batch:
            sent.append(payload["transfer_id"])
            future.set_result(payload)
    monkeypatch.setattr(queue, "_flush", _flush)
    monkeypatch.setattr(rx, "_BULK_FLUSH_MS", 10)
    queue._running = True
    timer = asyncio.create_task(queue._periodic_flush())
    first = asyncio.create_task(queue.submit({"transfer_id": "a"}))
    await asyncio.sleep(0.05)                        # the timer's batch is with the ledger
    second = asyncio.create_task(queue.submit({"transfer_id": "b"}))
    await asyncio.sleep(0.01)                        # and one payment waits for the next tick
    stopping.set_stopping()
    timer.cancel()
    third = asyncio.create_task(queue.submit({"transfer_id": "c"}))
    await asyncio.wait_for(asyncio.gather(first, second, third), 2)
    assert sorted(sent) == ["a", "b", "c"] and timer.cancelled()
