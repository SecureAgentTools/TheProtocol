"""V0674 74-X4 (order gwo_13bb8bdf93409bfdd597c031; DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.4, decided 2026-11-21 21:37Z): a
registry's signed "my card changed" ping, and the index's re-read.

Pinned (the order's list): a ping signed with the registry's card key, checked against the key at the registry's OWN origin, schedules a re-read
of that registry, which runs within the minute; an unsigned or wrongly signed ping is refused (403, "this ping is not signed by <registry>'s
card key"); one ping a minute per registry, more are refused (429) and counted. Beside them: a ping never carries content (only a re-read is
scheduled, the card is read from the registry as the crawl reads it); a registry the index does not hold is 404 (a ping never creates a row);
a stale ping is refused; every outcome is one row in the ping log (one writer). The door (/ping open to any client certificate the
terminator verified, for a POST only) is pinned in test_reader_gate_ping_v0674.py, which CI's reader-gate job runs without the registry.

REQUIRES_REGISTRY = True (the signature check is the registry's own verify_with_jwk, as the crawl's).
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from directory import ingest, ping
from directory.store import Store

NAME, ORIGIN = "Sandbox Beta", "https://sandbox-b.example.org"
KID = "spiffe://sandbox-b.example.org/registry/sandbox-beta#1"


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


KEY, FORGER = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
JWKS = {"keys": [{"kty": "OKP", "crv": "Ed25519", "kid": KID, "x": _b64(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}]}


def signed(*, key=KEY, name=NAME, etag="e2", at=None, kid=KID, drop=None):
    body = {"kind": ping.KIND, "registry_name": name, "card_etag": etag,
            "signed_at": (at or dt.datetime.now(dt.timezone.utc)).isoformat()}
    msg = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    env = {"ping": body, "signature": {"alg": "EdDSA", "kid": kid, "value": _b64(key.sign(msg))}}
    if drop:
        env.pop(drop)
    return env


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "d.db"))
    card = {"identity": {"registry_name": NAME, "public_url": ORIGIN}, "lifecycle": {"card_etag": "e1"}}
    s.upsert_registry(name=NAME, trust_domain="sandbox-b.example.org", tier="sandbox", public_url="https://nginx-federation-b:8443",
                      verified=1, reason="ok", reachable=1, card_epoch="e1", hop=0, agents_indexed=0, card_json=json.dumps(card))
    return s


class World:
    def __init__(self, store):
        self.store, self.asked, self.scheduled = store, [], []

    async def fetch_jwks(self, url):
        self.asked.append(url)
        return JWKS

    def schedule(self, reg):
        self.scheduled.append(reg["name"])

    def send(self, body, now=None):
        return asyncio.run(ping.handle(self.store, body, fetch_jwks=self.fetch_jwks, schedule=self.schedule, now=now))


def outcomes(store):
    return [(r["registry"], r["outcome"]) for r in store.list_pings()]


def test_a_signed_ping_schedules_a_reread_with_the_key_from_the_registrys_own_origin(store):
    w = World(store)
    status, body = w.send(signed())
    assert status == 202 and body == {"scheduled": True, "registry": NAME}
    assert w.scheduled == [NAME]
    assert w.asked == [ORIGIN + "/.well-known/registry-jwks.json"]       # the card's signed origin, not the crawl address
    assert outcomes(store) == [(NAME, "scheduled")]


@pytest.mark.parametrize("bad,why", [("signature", "unsigned"), ("ping", "malformed")])
def test_an_unsigned_or_shapeless_ping_is_refused(store, bad, why):
    w = World(store)
    status, body = w.send(signed(drop=bad))
    assert status in (403, 422) and w.scheduled == []
    if status == 403:
        assert "is not signed by Sandbox Beta's card key" in body["detail"]


def test_a_ping_signed_with_another_key_is_refused_and_nothing_is_read(store):
    w = World(store)
    status, body = w.send(signed(key=FORGER))
    assert status == 403 and body["detail"].startswith("this ping is not signed by Sandbox Beta's card key")
    assert w.scheduled == [] and outcomes(store) == [(NAME, "refused")]


def test_a_ping_for_a_registry_the_index_does_not_hold_creates_nothing(store):
    w = World(store)
    status, body = w.send(signed(name="Someone Else"))
    assert status == 404 and "Someone Else" in body["detail"] and w.scheduled == [] and w.asked == []
    assert store.get_registry("Someone Else") is None


def test_a_stale_ping_is_refused(store):
    w = World(store)
    status, body = w.send(signed(at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10)))
    assert status == 403 and "stale" in body["detail"] and w.scheduled == []


def test_one_ping_a_minute_per_registry_the_rest_are_refused_and_counted(store):
    w = World(store)
    t0 = dt.datetime.now(dt.timezone.utc).timestamp()
    assert w.send(signed(etag="e2"), now=t0)[0] == 202
    status, body = w.send(signed(etag="e3"), now=t0 + 30)
    assert status == 429 and body["detail"] == "a ping a minute per registry; the next re-read is scheduled"
    assert w.scheduled == [NAME]
    assert w.send(signed(etag="e4"), now=t0 + 61)[0] == 202                 # a minute later: scheduled again
    assert outcomes(store) == [(NAME, "scheduled"), (NAME, "dropped"), (NAME, "scheduled")]


def test_a_refused_ping_does_not_spend_the_minute(store):
    w = World(store)
    t0 = dt.datetime.now(dt.timezone.utc).timestamp()
    assert w.send(signed(key=FORGER), now=t0)[0] == 403
    assert w.send(signed(), now=t0 + 1)[0] == 202


def test_the_reread_runs_the_registrys_own_read_within_the_minute(store, monkeypatch):
    """A ping carries no content: the scheduled re-read reads the registry's card from the registry, as the crawl does."""
    read = []

    async def sync_registry(client, st, base, hop, fed_status):
        read.append(base)
        return {"name": NAME, "verified": True}
    monkeypatch.setattr(ingest, "sync_registry", sync_registry)
    ingest.PENDING.clear()
    ingest.schedule_reread(store.get_registry(NAME))
    ingest.schedule_reread(store.get_registry(NAME))                       # twice before the tick: one read
    n = asyncio.run(ingest.reread_pending(store))
    assert n == 1 and read == ["https://nginx-federation-b:8443"] and not ingest.PENDING
    assert ingest.REREAD_TICK_SECONDS <= 60



def test_two_pings_arriving_together_are_one_reread_and_one_429(store):
    """The minute's check, the key read and the log are one step per registry: a slow key read cannot let a second ping through."""
    w = World(store)
    gate = asyncio.Event()

    async def slow_jwks(url):
        w.asked.append(url)
        await gate.wait()
        return JWKS

    async def both():
        a = asyncio.create_task(ping.handle(store, signed(etag="e2"), fetch_jwks=slow_jwks, schedule=w.schedule))
        b = asyncio.create_task(ping.handle(store, signed(etag="e3"), fetch_jwks=slow_jwks, schedule=w.schedule))
        await asyncio.sleep(0.05)
        gate.set()
        return await a, await b
    (sa, _), (sb, bb) = asyncio.run(both())
    assert sorted([sa, sb]) == [202, 429] and w.scheduled == [NAME] and len(w.asked) == 1


def test_the_ping_log_keeps_a_week(store):
    t0 = dt.datetime.now(dt.timezone.utc).timestamp()
    store.log_ping(NAME, "e0", "refused", "old", at=t0 - 8 * 86400)
    store.log_ping(NAME, "e1", "refused", "recent", at=t0 - 6 * 86400)
    store.log_ping(NAME, "e2", "scheduled", None, at=t0)
    assert [r["card_etag"] for r in store.list_pings()] == ["e1", "e2"]
