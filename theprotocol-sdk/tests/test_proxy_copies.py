"""V0688 87-HK: the copies the proxy makes to another place, the evidence's mirror and the file writer's upload, when that place
stops answering at one step or another. The proxy goes on meanwhile (its other work, the next lines, a request to park), the copy
ends by itself, no half file stands under a name at the other side, and the next copy is whole. The SFTP server is paramiko's own,
in this process (sftp_fake.py); the S3 side is botocore against a socket of this test.

Needs paramiko (the proxy-sftp extra); the S3 tests need boto3 (proxy-s3)."""
import asyncio
import contextlib
import logging
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("paramiko")

import sftp_fake
import test_proxy_park as PK
from test_proxy_evidence_alg import a_file, ev, lines, problems, sink
from test_proxy_park import broker, fake_plugins  # noqa: F401 - the fixtures of the proxy that asks its machine to park
from theprotocol.proxy import _copies
from theprotocol.proxy import evidence as E
from theprotocol.proxy.plugins import Event, PluginError, Retry
from theprotocol.proxy.testing import FakeContext

BIG = 3 * 1024 * 1024                                  # more than the server takes before it has to read (2 MiB)


@pytest.fixture
def there(tmp_path):
    made = []

    def start(**kw):
        made.append(sftp_fake.SftpBox(tmp_path / "there", **kw))
        return made[-1]
    yield start
    for b in made:
        b.close()


@contextlib.asynccontextmanager
async def the_loop_goes_on(longest=1.0):
    """Nothing in this block holds the event loop for `longest` seconds."""
    gaps, on = [], True

    async def ticks():
        last = time.perf_counter()
        while on:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now
    t = asyncio.ensure_future(ticks())
    await asyncio.sleep(0.02)
    try:
        yield
    finally:
        on = False
        await t
    assert max(gaps) < longest, f"the event loop stood still for {max(gaps):.2f} s"


async def within(s, cond, what):
    end = time.monotonic() + s
    while not cond():
        assert time.monotonic() < end, f"{what}: not within {s} s"
        await asyncio.sleep(0.01)


def mirrored(tmp_path, box, **cfg):
    """An evidence sink with its mirror at this server, and what its context is asked for."""
    ctx = FakeContext(secrets={"env:PW": sftp_fake.PASSWORD, "env:KEY": box.login_text})
    m = {"type": "sftp", "host": "127.0.0.1", "port": box.port, "username": sftp_fake.USER, "password": "env:PW", "path": "/",
         "known_hosts": box.known_hosts(tmp_path / "known_hosts"), **cfg}
    return sink(tmp_path, a_file(tmp_path), ctx, mirror={k: v for k, v in m.items() if v is not None})


def holds(box, n):
    """The copy at the server is a whole export of n lines, checked as anyone would check it."""
    found, told = E.verify(str(box.root))
    assert (found, told.get("lines")) == ([], n)


def big(n, size=BIG):
    return Event(event_id=f"e{n}", event_type="t", aggregate_id="a", data={"n": n, "text": "x" * size})


# ── the evidence's mirror ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("renames, parts, direct", [("posix", True, False), ("plain", True, False), ("late", True, True),
                                                    ("none", False, True)])
async def test_the_mirror_holds_the_whole_export_after_every_line(tmp_path, there, renames, parts, direct):
    """A file goes up under its own name only where nothing can be renamed; an account that may only write gets no .part, which
    nobody could take away there."""
    box = there(renames=renames)
    s = mirrored(tmp_path, box)
    await s.start()
    for n in (1, 2, 3):
        await s.deliver(ev(n), key=f"k{n}", dry_run=False)
        holds(box, n)
    assert [n for n in box.names() if n.endswith(".part")] == []
    went_up = {n.endswith(".part") for n in box.opened}
    assert went_up == ({True} if parts else set()) | ({False} if direct else set())


async def test_a_login_with_a_key_works_and_a_server_that_is_not_known_is_refused(tmp_path, there):
    box = there()
    s = mirrored(tmp_path, box, password=None, private_key="env:KEY")
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)
    holds(box, 1)
    (tmp_path / "known_hosts").write_text("")
    with pytest.raises(Retry, match="not found in known_hosts"):
        await s.deliver(ev(2), key="k2", dry_run=False)
    holds(box, 1)


STOPS = ["greeting", "login", "subsystem", "the middle of a file", "the manifest", "name"]


def stops_at(box, where):
    """The server stops there; the line to send, big enough to have a middle where that is the place."""
    if where == "the middle of a file":
        box.hangs("read", after=200_000)
        return big(2)
    box.hangs("read", of="manifest.json.part") if where == "the manifest" else box.hangs(where)
    return ev(2)


@pytest.mark.parametrize("where", STOPS)
async def test_the_loop_the_next_line_and_an_anchor_do_not_wait_for_a_mirror_that_does_not_answer(tmp_path, there, where):
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)
    last = stops_at(box, where)
    async with the_loop_goes_on():
        copy = asyncio.ensure_future(s.deliver(last, key="k2", dry_run=False))
        await within(5, box.stuck.is_set, "the copy reached the server")
        other = asyncio.ensure_future(s.deliver(ev(3), key="k3", dry_run=False))
        anchor = await asyncio.wait_for(s.anchor(), 5)
        await within(5, lambda: len(lines(tmp_path)) == 3 and problems(tmp_path) == [], "the next line is written and signed")
        assert anchor["seq"] in (2, 3)
        assert not copy.done() and not other.done(), "a line counts as delivered once the mirror has it"
        box.works()
        await asyncio.wait_for(asyncio.gather(copy, other), 10)
    holds(box, 3)


@pytest.mark.parametrize("where", STOPS)
async def test_a_copy_that_nobody_answers_ends_and_the_next_one_is_whole(tmp_path, there, monkeypatch, where):
    monkeypatch.setattr(_copies, "STEP_S", 1.5)
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)
    last = stops_at(box, where)
    async with the_loop_goes_on():
        with pytest.raises(Retry, match="the sftp mirror could not be written: "):
            await asyncio.wait_for(s.deliver(last, key="k2", dry_run=False), 12)
    if where != "name":
        holds(box, 1)                                  # what stood there before stands there, whole and with its manifest
    box.works()
    await s.deliver(last, key="k2", dry_run=False)     # delivered again, as the proxy does after a Retry
    holds(box, 2)
    assert [n for n in box.names() if n.endswith(".part")] == []


async def test_a_network_that_swallows_the_connection_has_the_same_limit(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 1.5)
    with socket.create_server(("127.0.0.1", 0), backlog=0) as deaf, contextlib.ExitStack() as waiting:
        for _ in range(4):                             # nobody takes a connection here: its queue is full, and the next one hears nothing
            w = waiting.enter_context(socket.socket())
            w.setblocking(False)
            w.connect_ex(deaf.getsockname())
        s = mirrored(tmp_path, there(), port=deaf.getsockname()[1])
        await s.start()
        async with the_loop_goes_on():
            with pytest.raises(Retry, match="the sftp mirror could not be written: TimeoutError"):
                await asyncio.wait_for(s.deliver(ev(1), key="k1", dry_run=False), 12)


async def test_a_slow_mirror_is_not_taken_for_one_that_is_gone(tmp_path, there, monkeypatch):
    """The server takes far longer for a file than one step may last. It has room for 2 MiB that wait, so first the file goes out as
    it makes room, and then its answers come, one after the other: something moves all the time."""
    monkeypatch.setattr(_copies, "STEP_S", 1.2)
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    box.slow_s = 0.06
    began = time.monotonic()
    await s.deliver(big(1, 3_100_000), key="k1", dry_run=False)
    assert time.monotonic() - began > 4
    holds(box, 1)


async def test_a_session_that_wakes_up_late_does_not_write_into_the_copy_after_it(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 1.0)
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    box.hangs("read", of="manifest.json.part")
    with pytest.raises(Retry):
        await asyncio.wait_for(s.deliver(ev(1), key="k1", dry_run=False), 12)
    monkeypatch.setattr(_copies, "STEP_S", 20.0)
    box.hangs("name")                                  # the next copy: its files are there and have no names yet
    copy = asyncio.ensure_future(s.deliver(ev(2), key="k2", dry_run=False))
    await within(5, box.stuck.is_set, "the next copy is at its names")
    box.wakes()
    await within(5, lambda: box.late == ["manifest.json.part"], "the session before it wrote what it was sent")
    box.works()
    await asyncio.wait_for(copy, 10)
    holds(box, 2)


async def test_signs_of_life_outside_the_session_do_not_count_as_an_answer(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 0.6)
    box = there(keepalive_s=0.1)
    s = mirrored(tmp_path, box)
    await s.start()
    box.hangs("read")
    with pytest.raises(Retry, match="TimeoutError: nothing moved for 0.6 seconds"):
        await asyncio.wait_for(s.deliver(ev(1), key="k1", dry_run=False), 10)


async def test_a_copy_whose_task_was_cancelled_has_ended_when_its_caller_hears_of_it(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 30.0)
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    ended = []
    real = _copies.sftp

    @contextlib.contextmanager
    def noted(*a, **kw):
        try:
            with real(*a, **kw) as put:
                yield put
        finally:
            ended.append(True)
    monkeypatch.setattr(_copies, "sftp", noted)
    box.hangs("read")
    copy = asyncio.ensure_future(s.deliver(ev(1), key="k1", dry_run=False))
    await within(5, box.stuck.is_set, "the copy reached the server")
    copy.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(copy, 3)
    assert ended == [True] and {n for n in box.names() if not n.endswith(".part")} == set(), "cut off, and nothing has a name"
    box.works()
    await s.deliver(ev(1), key="k1", dry_run=False)
    holds(box, 1)


async def test_copies_go_one_at_a_time_and_in_their_order(monkeypatch):
    monkeypatch.setattr(_copies, "ENDS_S", 0.05)
    made, at_once, seen, ends = _copies.Copies(), [0], [], threading.Event()

    def copy(n, until=lambda: None):
        def run(off):
            at_once[0] += 1
            seen.append((n, at_once[0]))
            until()
            time.sleep(0.02)
            at_once[0] -= 1
        return run
    first = asyncio.ensure_future(made.make(copy(1, lambda: ends.wait(5))))      # cancelled, it needs longer than its caller waits
    await within(2, lambda: seen, "the first one runs")
    rest = [asyncio.ensure_future(made.make(copy(n))) for n in (2, 3, 4, 5)]
    await asyncio.sleep(0.02)
    rest[1].cancel()                                   # before its turn: it never begins
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.sleep(0.02)
    rest[0].cancel()                                   # its turn has come, and the one before it has not ended: it never begins
    await asyncio.sleep(0.02)
    ends.set()
    await asyncio.gather(*rest, return_exceptions=True)
    assert seen == [(1, 1), (4, 1), (5, 1)]


async def test_copies_that_wait_leave_the_loop_its_threads():
    """Many sinks whose places do not answer, more than the event loop has threads: the rest of the proxy still gets one."""
    go = threading.Event()
    waiting = [asyncio.ensure_future(_copies.Copies().make(lambda off: go.wait(10))) for _ in range(40)]
    try:
        await asyncio.sleep(0.05)
        assert await asyncio.wait_for(asyncio.to_thread(lambda: "done"), 3) == "done"
    finally:
        go.set()
        await asyncio.gather(*waiting)


async def test_a_second_step_of_the_login_is_refused_and_nobody_is_asked(tmp_path, there, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr("builtins.input", lambda *a: asked.append(a) or "")
    box = there(second_step=True)
    s = mirrored(tmp_path, box, password=None, private_key="env:KEY")
    await s.start()
    with pytest.raises(Retry, match="asks for a second step of the login"):
        await asyncio.wait_for(s.deliver(ev(1), key="k1", dry_run=False), 10)
    assert asked == [] and "one-time code" not in capsys.readouterr().out


async def test_after_an_outage_over_midnight_the_mirror_gets_the_days_it_missed(tmp_path, there, monkeypatch):
    day = ["2026-12-18"]
    monkeypatch.setattr(E, "file_for", lambda at: f"evidence-{day[0]}.jsonl")
    box = there()
    s = mirrored(tmp_path, box)
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)
    port, s.config["mirror"]["port"] = box.port, 9      # nothing answers there
    for n, d in ((2, "2026-12-18"), (3, "2026-12-19"), (4, "2026-12-20")):
        day[0] = d
        with pytest.raises(Retry):
            await s.deliver(ev(n), key=f"k{n}", dry_run=False)
    s.config["mirror"]["port"] = port
    again = sink(tmp_path, (tmp_path / "evidence.pem").read_text(), s.ctx, mirror=s.config["mirror"])      # the proxy was started anew
    await again.start()
    await again.deliver(ev(4), key="k4", dry_run=False)
    holds(box, 4)
    box.opened.clear()
    await again.deliver(ev(5), key="k5", dry_run=False)
    holds(box, 5)
    assert sorted(box.opened) == ["evidence-2026-12-20.jsonl.part", "manifest.json.part"], "a day the mirror holds is not sent again"


# ── the whole proxy ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["subsystem", "read"])
async def test_a_park_request_goes_out_while_the_mirror_does_not_answer(broker, tmp_path, there, monkeypatch, where):  # noqa: F811
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    monkeypatch.setattr(_copies, "STEP_S", 3.0)
    box = there()
    doc = PK._doc(tmp_path, evidence={"sink": "export", "record": ["delivered", "spec"]})
    (tmp_path / "sftp.pw").write_text(sftp_fake.PASSWORD)
    doc["sinks"]["export"]["config"]["mirror"] = {
        "type": "sftp", "host": "127.0.0.1", "port": box.port, "username": sftp_fake.USER, "password": "file:sftp.pw", "path": "/",
        "known_hosts": box.known_hosts(tmp_path / "known_hosts")}
    reg = PK.ParkRegistry()
    p = Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01, report_every_s=0.05, park_repeat_s=60.0)
    p.report_floor_s, p.evidence_probe_s = 0.02, (0.2, 0.2)
    box.hangs(where)
    async with the_loop_goes_on(longest=1.5):
        async with PK._running(p):
            await within(5, box.stuck.is_set, "the first copy reached the server")
            asked = len(PK._reports(reg))
            reg.open_requests = ["permit_revoked"]
            await within(2.5, lambda: PK._requests(broker), "the request to park went out")
            assert p.evidence_down is None and len(PK._reports(reg)) > asked, "the copy still waits, and the reports go on"
            await within(10, lambda: p.evidence_down is not None, "the copy ended by itself")
            assert "the sftp mirror could not be written" in p.evidence_down["why"]
            box.works()
            await within(10, lambda: p.evidence_down is None and not p._park_writes, "the next copy went through")
            await within(5, lambda: len(lines(tmp_path)) >= 2 and problems(tmp_path) == [], "what waited is written and signed")
            await within(5, lambda: E.verify(str(box.root))[0] == [], "the mirror holds a whole export")
    p.close()


async def test_a_proxy_whose_mirror_does_not_answer_still_stops(broker, tmp_path, there, monkeypatch):  # noqa: F811
    from theprotocol.proxy import runtime
    from theprotocol.proxy.spec import parse
    monkeypatch.setattr(runtime, "STOP_WAIT_S", 0.5)
    box = there()
    doc = PK._doc(tmp_path)
    (tmp_path / "sftp.pw").write_text(sftp_fake.PASSWORD)
    doc["sinks"]["export"]["config"]["mirror"] = {
        "type": "sftp", "host": "127.0.0.1", "port": box.port, "username": sftp_fake.USER, "password": "file:sftp.pw", "path": "/",
        "known_hosts": box.known_hosts(tmp_path / "known_hosts")}
    reg = PK.ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = runtime.Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01, report_every_s=0.05,
                      park_repeat_s=60.0)
    p.report_floor_s = 0.02
    box.hangs("subsystem")
    async with PK._running(p):
        await within(5, lambda: box.stuck.is_set() and p._park_writes, "the line about the request waits for the mirror")
        began = time.monotonic()
    assert time.monotonic() - began < 5, "the stop waited for the mirror"
    assert [ln["event"]["event_type"] for ln in lines(tmp_path)] == ["proxy.park_request"] and problems(tmp_path) == []


# ── the manifest reads a finished day once ───────────────────────────────────────────────────────────────────────────

async def test_manifests_and_anchors_are_made_beside_the_loop(tmp_path, monkeypatch):
    """After a start over a year of days the first manifest takes its time."""
    s = sink(tmp_path, a_file(tmp_path))
    await s.start()
    for name in ("sign_manifest", "make_anchor"):
        real = getattr(E, name)
        monkeypatch.setattr(E, name, lambda *a, _real=real, **kw: time.sleep(1.5) or _real(*a, **kw))
    async with the_loop_goes_on():
        await s.deliver(ev(1), key="k1", dry_run=False)
        assert (await s.anchor())["seq"] == 1
    assert problems(tmp_path) == []


async def test_a_line_reads_the_day_it_goes_into_and_no_day_before_it(tmp_path, monkeypatch):
    day, read = ["2026-12-18"], []
    monkeypatch.setattr(E, "file_for", lambda at: f"evidence-{day[0]}.jsonl")
    real = E._read_lines
    monkeypatch.setattr(E, "_read_lines", lambda p: read.append(p.name) or real(p))
    s = sink(tmp_path, a_file(tmp_path))
    await s.start()
    for n, d in ((1, "2026-12-18"), (2, "2026-12-19"), (3, "2026-12-20")):
        day[0] = d
        await s.deliver(ev(n), key=f"k{n}", dry_run=False)
    read.clear()
    await s.deliver(ev(4), key="k4", dry_run=False)
    assert read == ["evidence-2026-12-20.jsonl"] and problems(tmp_path) == []
    old = tmp_path / "export" / "evidence-2026-12-18.jsonl"
    old.write_text(old.read_text() + "\n")              # it did change: read again, and the manifest says what stands there
    read.clear()
    await s.deliver(ev(5), key="k5", dry_run=False)
    assert read == ["evidence-2026-12-18.jsonl", "evidence-2026-12-20.jsonl"] and problems(tmp_path) == []
    read.clear()
    again = sink(tmp_path, (tmp_path / "evidence.pem").read_text(), s.ctx)
    await again.start()
    await again.deliver(ev(6), key="k6", dry_run=False)
    assert read == ["evidence-2026-12-18.jsonl", "evidence-2026-12-19.jsonl", "evidence-2026-12-20.jsonl"], "a new start reads every day"
    assert problems(tmp_path) == []


# ── the mirror in a bucket ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def bucket():
    """A server that takes what is put into it and keeps the order; with `silent`, it reads a request and never answers."""
    got, silent, over = [], threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_PUT(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path.split("?")[0], body))
            if silent.is_set():
                over.wait(60)
                return
            self.send_response(200)
            self.send_header("ETag", '"e"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield type("Bucket", (), {"got": got, "silent": silent, "url": f"http://127.0.0.1:{server.server_port}"})
    over.set()
    server.shutdown()
    server.server_close()


def in_a_bucket(tmp_path, bucket):
    pytest.importorskip("boto3")
    ctx = FakeContext(secrets={"env:ID": "an-id", "env:SECRET": "a-secret"})
    return sink(tmp_path, a_file(tmp_path), ctx, mirror={"type": "s3", "bucket": "b", "prefix": "/evidence/", "endpoint": bucket.url,
                                                         "region": "eu-central-1", "access_key": "env:ID", "secret_key": "env:SECRET"})


async def test_a_bucket_gets_the_day_and_then_its_manifest(tmp_path, bucket):
    s = in_a_bucket(tmp_path, bucket)
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)
    [day] = (tmp_path / "export").glob("evidence-*.jsonl")
    assert bucket.got == [(f"/b/evidence/{day.name}", day.read_bytes()),
                          ("/b/evidence/manifest.json", (tmp_path / "export" / E.MANIFEST).read_bytes())]


async def test_the_loop_and_an_anchor_do_not_wait_for_a_bucket_that_never_answers(tmp_path, bucket, monkeypatch):
    s = in_a_bucket(tmp_path, bucket)
    await s.start()
    await s.deliver(ev(1), key="k1", dry_run=False)     # the client's own parts are loaded: what follows is the wait alone
    monkeypatch.setattr(_copies, "STEP_S", 1.0)
    bucket.silent.set()
    bucket.got.clear()
    async with the_loop_goes_on():
        copy = asyncio.ensure_future(s.deliver(ev(2), key="k2", dry_run=False))
        await within(5, lambda: bucket.got, "the copy reached the server")
        assert (await s.anchor())["seq"] == 2 and not copy.done()
        with pytest.raises(Retry, match="the s3 mirror could not be written: .*[Tt]imeout"):
            await asyncio.wait_for(copy, 12)
        assert len(bucket.got) == 2, "asked twice, each time with a limit"


def test_a_mirror_without_its_driver_says_which_extra_brings_it(tmp_path, monkeypatch):
    off = threading.Event()
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(PluginError, match=r"the s3 mirror needs boto3 \(pip install 'theprotocol-sdk\[proxy-s3\]'\)"):
        _copies.s3("the s3 mirror", "b", "", {}, off)
    monkeypatch.setitem(sys.modules, "paramiko", None)
    with pytest.raises(PluginError, match=r"the sftp mirror needs paramiko \(pip install 'theprotocol-sdk\[proxy-sftp\]'\)"):
        with _copies.sftp("the sftp mirror", "/", off, host="h"):
            pass


# ── the file writer's upload ─────────────────────────────────────────────────────────────────────────────────────────

def writer(tmp_path, box, **cfg):
    from theprotocol.proxy.sinks.file_out import FileOutSink
    ctx = FakeContext(secrets={"env:PW": sftp_fake.PASSWORD})
    return FileOutSink({"path": str(tmp_path / "out"), "columns": ["id", "text"], "rows_per_file": 1, "sftp": {
        "host": "127.0.0.1", "port": box.port, "user": sftp_fake.USER, "password": "env:PW", "path": "/",
        "known_hosts": box.known_hosts(tmp_path / "known_hosts")}, **cfg}, ctx)


def row(n, size=10):
    return Event(event_id=f"r{n}", event_type="t", aggregate_id="a", data={"id": n, "text": "x" * size})


@pytest.mark.parametrize("where", ["subsystem", "read"])
async def test_the_loop_does_not_wait_for_an_upload_that_stops_and_the_next_one_is_whole(tmp_path, there, monkeypatch, caplog, where):
    monkeypatch.setattr(_copies, "STEP_S", 1.5)
    box = there()
    s = writer(tmp_path, box)
    await s.start()
    box.hangs(where, after=200_000 if where == "read" else 0)
    async with the_loop_goes_on():
        with caplog.at_level(logging.WARNING):
            await asyncio.wait_for(s.deliver(row(1, BIG), key="k1", dry_run=False), 12)      # the row is in its file: that is done
    assert "the sftp upload of data-00001.csv failed (TimeoutError); it is tried again at the next closing" in caplog.text
    assert "data-00001.csv" not in box.names(), "a half file has the name the next system looks for"
    box.works()
    await s.deliver(row(2), key="k2", dry_run=False)
    assert box.names() == ["data-00001.csv", "data-00002.csv"]
    for name in box.names():
        assert (box.root / name).read_bytes() == (tmp_path / "out" / name).read_bytes()


async def test_a_file_that_has_arrived_is_not_sent_again_when_a_later_one_fails(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 1.5)
    box = there()
    s = writer(tmp_path, box)
    await s.start()
    port, s.config["sftp"]["port"] = box.port, 9
    for n, size in ((1, 10), (2, 400_000), (3, 10)):
        await s.deliver(row(n, size), key=f"k{n}", dry_run=False)
    s.config["sftp"]["port"] = port
    box.hangs("read", after=200_000)                   # it takes the first file and stops in the second
    await s.deliver(row(4), key="k4", dry_run=False)
    assert "data-00001.csv" in box.names() and "data-00002.csv" not in box.names()
    (box.root / "data-00001.csv").unlink()              # the next system has loaded it
    box.works()
    box.opened.clear()
    await s.stop()
    assert box.names() == ["data-00002.csv", "data-00003.csv", "data-00004.csv"] and "data-00001.csv.part" not in box.opened


async def test_what_has_arrived_when_the_proxy_stops_is_not_sent_again(tmp_path, there, monkeypatch):
    monkeypatch.setattr(_copies, "STEP_S", 30.0)
    box = there()
    s = writer(tmp_path, box)
    await s.start()
    port, s.config["sftp"]["port"] = box.port, 9
    for n in (1, 2):
        await s.deliver(row(n), key=f"k{n}", dry_run=False)
    s.config["sftp"]["port"] = port
    box.hangs("read", of="data-00002.csv.part")
    last = asyncio.ensure_future(s.deliver(row(3), key="k3", dry_run=False))
    await within(5, box.stuck.is_set, "the first file is there, the second on its way")
    last.cancel()                                      # as the proxy's stop does
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(last, 5)
    (box.root / "data-00001.csv").unlink()              # the next system has loaded it
    box.works()
    box.opened.clear()
    await s.stop()
    assert box.opened == ["data-00002.csv.part", "data-00003.csv.part"]


async def test_two_uploads_at_the_same_time_send_each_file_once(tmp_path, there):
    box = there()
    s = writer(tmp_path, box)
    await s.start()
    port, s.config["sftp"]["port"] = box.port, 9
    for n in (1, 2, 3):
        await s.deliver(row(n), key=f"k{n}", dry_run=False)
    s.config["sftp"]["port"] = port
    await asyncio.gather(s._upload_pending(), s._upload_pending(), s._upload_pending(quiet=True))
    assert box.opened == [f"data-0000{n}.csv.part" for n in (1, 2, 3)]


# ── the SFTP source opens its session the same way ───────────────────────────────────────────────────────────────────

async def test_a_source_whose_server_never_opens_the_session_is_told_so(tmp_path, there):
    from theprotocol.proxy.sources.sftp import SftpSource, _Paramiko
    box = there()
    src = SftpSource({"host": "127.0.0.1", "port": box.port, "username": sftp_fake.USER, "private_key": "env:KEY",
                      "known_hosts": box.known_hosts(tmp_path / "known_hosts"), "path": "/", "timeout_seconds": 1},
                     FakeContext(secrets={"env:KEY": box.login_text}))
    box.hangs("subsystem")
    with pytest.raises(ConnectionError, match="TimeoutError: nothing moved for 1 seconds"):
        await asyncio.wait_for(asyncio.to_thread(_Paramiko.open, src), 10)
    box.works()
    conn = await asyncio.to_thread(_Paramiko.open, src)
    conn.close()
