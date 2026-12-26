"""V0688 87-CR: every worker learns at once that the peer rows changed (core/crawl_rows.announce, the websocket manager's Redis channel).

The registry runs several workers and each holds its own copy of the crawl-row hosts. Before this, a row written on one worker was known to the
others only at their next refresh (up to REFRESH_SECONDS), and in that time they dialled its host as an administrator's. Pinned here, with two
managers over one fake Redis (the second manager and this module's state stand for the second worker):

  * a second worker hears the word and decides the new row's host as a crawl's on its next decision (the control: without the word the old copy
    stands until its age);
  * announce invalidates here, publishes ONE word on the topic, never raises, takes the writer at most ANNOUNCE_TIMEOUT_SECONDS and is counted
    by its outcome (sent, failed, no_redis);
  * a worker subscribes in the background at its first production read, reads again after a fresh subscription (a row written before it
    listened), subscribes again after its listener died, and a worker with no Redis loses nothing it had;
  * a read that was under way when the rows changed is dropped, and never overwrites a newer one;
  * the topic is no socket's: topic_allowed refuses it and a manager hands it to nobody.
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from agentvault_registry.background_tasks import leader
from agentvault_registry.core import crawl_rows
from agentvault_registry.routers import websocket as WS

CRAWL_ROW = type("Row", (), {"base_url": "https://new.example.com:8443", "admin_contact_email": "admin@local"})()
TOPIC = "crawl:rows"


class _FakePubSub:
    def __init__(self):
        self.channels, self.queue = set(), asyncio.Queue()

    async def subscribe(self, *channels):
        self.channels.update(channels)

    async def get_message(self, ignore_subscribe_messages=True, timeout=1.0):
        try:
            return await asyncio.wait_for(self.queue.get(), min(timeout, 0.05))
        except asyncio.TimeoutError:
            return None

    async def unsubscribe(self, *a):
        pass

    async def close(self):
        pass


class _FakeRedis:
    """One Redis two workers share: a publish reaches every pubsub subscribed to its channel; every publish is kept."""

    def __init__(self, fail=False, hang=False):
        self.pubsubs, self.published, self.fail, self.hang = [], [], fail, hang

    def pubsub(self):
        ps = _FakePubSub()
        self.pubsubs.append(ps)
        return ps

    async def publish(self, channel, data):
        if self.hang:
            await asyncio.sleep(30)
        if self.fail:
            raise ConnectionError("redis is gone")
        self.published.append((channel, data))
        for ps in self.pubsubs:
            if channel in ps.channels:
                ps.queue.put_nowait({"type": "message", "channel": channel, "data": data})
        return 1


def _redis(monkeypatch, fake):
    async def get_redis():
        return fake
    monkeypatch.setattr(leader, "get_redis", get_redis)


def _announced(result):
    return crawl_rows.CRAWL_ROWS_ANNOUNCE_TOTAL.labels(result=result)._value.get()


async def _until(predicate, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


@pytest.fixture(autouse=True)
def _state(monkeypatch):
    monkeypatch.setattr(crawl_rows, "_subscribe_task", None)
    yield


def _channel(manager):
    return f"{manager.REDIS_TOPIC_PREFIX}{manager.CRAWL_ROWS_TOPIC}"


# ───────────────────────── a second worker hears the word ─────────────────────────

async def test_a_second_worker_decides_the_new_rows_host_as_a_crawls_on_its_next_decision(monkeypatch):
    r = _FakeRedis()
    _redis(monkeypatch, r)
    writer, second = WS.ConnectionManager(), WS.ConnectionManager()
    monkeypatch.setattr(WS, "manager", second)                       # this module's copy is the second worker's
    rows = []

    async def fetch():
        return list(rows)
    await crawl_rows._subscribe()                                    # the second worker listens (and reads once more: nothing yet)
    assert await crawl_rows.decide("new.example.com", fetch=fetch) == crawl_rows.OWN
    rows.append(CRAWL_ROW)                                           # the writer's worker commits a crawl row and tells everyone
    assert await crawl_rows.decide("new.example.com", fetch=fetch) == crawl_rows.OWN        # CONTROL: no word yet, the copy is young
    assert await writer.announce_crawl_rows() is True
    assert await _until(lambda: crawl_rows._read_at == float("-inf")), "the second worker never heard the word"
    assert await crawl_rows.decide("new.example.com", fetch=fetch) == crawl_rows.CRAWL
    assert _channel(second) in second._subscribed_channels and _channel(writer) not in writer._subscribed_channels   # the writer listens to nothing
    assert [c for c, _ in r.published] == [_channel(writer)]


async def test_the_word_is_one_short_message_on_the_topics_own_channel(monkeypatch):
    r = _FakeRedis()
    _redis(monkeypatch, r)
    monkeypatch.setattr(WS, "manager", WS.ConnectionManager())
    await crawl_rows.announce()
    [(channel, data)] = r.published
    assert channel == f"{WS.manager.REDIS_TOPIC_PREFIX}{TOPIC}" and json.loads(data) == {"payload": {}}


# ───────────────────────────── announce ─────────────────────────────

async def test_announce_invalidates_here_first_and_counts_the_word_it_sent(monkeypatch):
    _redis(monkeypatch, _FakeRedis())
    monkeypatch.setattr(WS, "manager", WS.ConnectionManager())
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    gen, sent = crawl_rows._generation, _announced("sent")
    await crawl_rows.announce()
    assert crawl_rows._read_at == float("-inf") and crawl_rows._generation == gen + 1 and _announced("sent") == sent + 1


async def test_a_publish_that_fails_does_not_raise_is_counted_and_the_local_copy_is_still_invalidated(monkeypatch):
    _redis(monkeypatch, _FakeRedis(fail=True))
    monkeypatch.setattr(WS, "manager", WS.ConnectionManager())
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    failed = _announced("failed")
    await crawl_rows.announce()
    assert crawl_rows._read_at == float("-inf") and _announced("failed") == failed + 1


async def test_a_publish_that_hangs_costs_the_writer_the_timeout_and_nothing_more(monkeypatch):
    _redis(monkeypatch, _FakeRedis(hang=True))
    monkeypatch.setattr(WS, "manager", WS.ConnectionManager())
    monkeypatch.setattr(crawl_rows, "ANNOUNCE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    failed, t0 = _announced("failed"), time.monotonic()
    await crawl_rows.announce()
    assert time.monotonic() - t0 < 2.0 and crawl_rows._read_at == float("-inf") and _announced("failed") == failed + 1


async def test_a_worker_with_no_redis_is_counted_apart_and_keeps_its_own_invalidation(monkeypatch):
    async def none():
        return None
    monkeypatch.setattr(leader, "get_redis", none)
    monkeypatch.setattr(WS, "manager", WS.ConnectionManager())
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    alone, failed = _announced("no_redis"), _announced("failed")
    await crawl_rows.announce()
    assert crawl_rows._read_at == float("-inf") and _announced("no_redis") == alone + 1 and _announced("failed") == failed


# ───────────────────────────── subscribing ─────────────────────────────

async def test_the_manager_subscribes_once_again_after_its_listener_died_and_never_without_redis(monkeypatch):
    r = _FakeRedis()
    _redis(monkeypatch, r)
    m = WS.ConnectionManager()
    assert await m.crawl_rows_subscribe() is True and _channel(m) in m._subscribed_channels
    assert await m.crawl_rows_subscribe() is False                  # already listening
    m._subscribed_channels.clear()                                  # what the listener's end does
    m._pubsub_task.cancel()
    assert await m.crawl_rows_subscribe() is True                   # a fresh subscription again

    async def none():
        return None
    monkeypatch.setattr(leader, "get_redis", none)
    assert await WS.ConnectionManager().crawl_rows_subscribe() is False


async def test_a_worker_subscribes_at_its_first_production_read_and_reads_again_after_a_fresh_subscription(monkeypatch):
    reads, subscribed = [], []

    class Manager:
        async def crawl_rows_subscribe(self):
            subscribed.append(1)
            return len(subscribed) == 1                              # the first subscription is a fresh one, the next are not

    async def fetch_rows():
        reads.append(1)
        return []
    monkeypatch.setattr(WS, "manager", Manager())
    monkeypatch.setattr(crawl_rows, "_fetch_rows", fetch_rows)
    monkeypatch.setattr(crawl_rows, "_ever_read", False)
    monkeypatch.setattr(crawl_rows, "_next_try_at", 0.0)
    await crawl_rows.hosts()
    await crawl_rows._subscribe_task
    assert subscribed == [1] and reads == [1] and crawl_rows._read_at == float("-inf")   # a row written before it listened is read now
    await crawl_rows.hosts()
    assert reads == [1, 1]
    await crawl_rows._subscribe_task
    assert crawl_rows._read_at != float("-inf")                      # the second subscription found the channel already heard


async def test_a_read_with_a_fetch_double_subscribes_nothing(monkeypatch):
    calls = []

    class Manager:
        async def crawl_rows_subscribe(self):
            calls.append(1)
    monkeypatch.setattr(WS, "manager", Manager())
    monkeypatch.setattr(crawl_rows, "_ever_read", False)
    monkeypatch.setattr(crawl_rows, "_next_try_at", 0.0)

    async def fetch():
        return []
    await crawl_rows.hosts(fetch=fetch)
    assert crawl_rows._subscribe_task is None and calls == []


async def test_a_subscription_that_fails_leaves_the_age_in_charge(monkeypatch):
    class Manager:
        async def crawl_rows_subscribe(self):
            raise ConnectionError("no redis")
    monkeypatch.setattr(WS, "manager", Manager())
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    await crawl_rows._subscribe()
    assert crawl_rows._read_at == float("inf")                       # nothing invalidated, nothing raised


# ───────────────────── a read under way when the rows change ─────────────────────

async def test_a_read_that_began_before_the_rows_changed_is_dropped_and_the_next_decision_reads_again(monkeypatch):
    gate, old_rows, new_rows, reads = asyncio.Event(), [], [CRAWL_ROW], []
    monkeypatch.setattr(crawl_rows, "_ever_read", True)
    monkeypatch.setattr(crawl_rows, "_hosts", frozenset())
    monkeypatch.setattr(crawl_rows, "_read_at", float("-inf"))

    async def fetch():
        reads.append(1)
        if len(reads) == 1:
            await gate.wait()                                         # the first read is under way, and will return the OLD rows
            return list(old_rows)
        return list(new_rows)
    task = asyncio.ensure_future(crawl_rows.hosts(fetch=fetch))
    await asyncio.sleep(0.05)
    crawl_rows.invalidate()                                          # the rows change while it reads
    gate.set()
    await task
    assert crawl_rows._hosts == frozenset() and crawl_rows._read_at == float("-inf")       # the old answer is not kept as current
    assert await crawl_rows.decide("new.example.com", fetch=fetch) == crawl_rows.CRAWL and len(reads) == 2


async def test_a_stale_read_that_ends_last_never_overwrites_the_newer_one(monkeypatch):
    first_gate, reads = asyncio.Event(), []
    monkeypatch.setattr(crawl_rows, "_ever_read", True)
    monkeypatch.setattr(crawl_rows, "_hosts", frozenset())
    monkeypatch.setattr(crawl_rows, "_read_at", float("-inf"))

    async def fetch():
        reads.append(1)
        if len(reads) == 1:
            await first_gate.wait()
            return []                                                # the stale answer
        return [CRAWL_ROW]
    stale = asyncio.ensure_future(crawl_rows.hosts(fetch=fetch))
    await asyncio.sleep(0.05)
    crawl_rows.invalidate()
    fresh = await crawl_rows.hosts(fetch=fetch)                      # the newer read finishes first
    assert fresh == frozenset({"new.example.com"})
    first_gate.set()
    await stale
    assert crawl_rows._hosts == frozenset({"new.example.com"})


# ───────────────────────────── the topic is no socket's ─────────────────────────────

def test_no_socket_may_subscribe_to_the_topic():
    assert WS.topic_allowed({"id": "5"}, TOPIC) is False and WS.topic_allowed({"id": "5", "is_admin": True}, TOPIC) is False


async def test_a_manager_hands_the_word_to_no_socket_and_invalidates(monkeypatch):
    sent = []

    class Socket:
        async def send_json(self, message):
            sent.append(message)
    m = WS.ConnectionManager()
    ws = Socket()
    m.active_connections["u1"] = ws
    m._sockets["u1"] = {id(ws): ws}
    m.subscriptions["u1"] = {TOPIC}
    monkeypatch.setattr(crawl_rows, "_read_at", float("inf"))
    await m._local_broadcast_to_subscribers(TOPIC, {})
    assert sent == [] and crawl_rows._read_at == float("-inf")
