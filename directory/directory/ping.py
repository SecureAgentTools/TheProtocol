"""V0674 74-X4 (DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.4, decided 2026-11-21 21:37Z): a registry's signed "my card changed"
ping, and the index's re-read.

A registry whose card epoch changes POSTs {ping: {kind, registry_name, card_etag, signed_at}, signature: {alg, kid, value}} to /ping, signed
with its registry card key over the ping's canonical JSON (sort_keys, tight separators: the card's own convention). The index:
  - knows the registry already (a ping never creates a row: 404 otherwise);
  - refuses a stale ping (signed more than MAX_AGE_SECONDS ago, or from the future);
  - keeps ONE scheduled re-read a minute per registry: a later ping inside the minute is refused (429) and counted, and the re-read already
    scheduled stands;
  - checks the signature against the key at the registry's OWN origin: the origin its stored, signed card names (identity.public_url), the
    read path's rule, never an address the ping gives (403 otherwise, "this ping is not signed by <registry>'s card key");
  - then only schedules a re-read of that registry (ingest.schedule_reread). It never takes content from a ping: the re-read reads the card
    from the registry as the crawl does.
Every outcome is one row in the ping log (Store.log_ping, the one writer). The door: reader_gate opens /ping to any client certificate the
terminator verified, for a POST only.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import time
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

KIND = "tp.directory.card_ping.v1"
MIN_INTERVAL_SECONDS = int(os.environ.get("DIRECTORY_PING_MIN_INTERVAL_SECONDS", "60"))
MAX_AGE_SECONDS = 300
FUTURE_SKEW_SECONDS = 60
JWKS_PATH = "/.well-known/registry-jwks.json"
RATE_SENTENCE = "a ping a minute per registry; the next re-read is scheduled"
# one decision at a time per registry: the minute's check, the key read and the log are one step, so two pings arriving together are one
# scheduled re-read and one 429 (the app is one process: uvicorn without workers, directory/Dockerfile)
_LOCKS: Dict[str, asyncio.Lock] = {}


def _shape(body: Any) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    if not isinstance(body, dict):
        return None
    p, sig = body.get("ping"), body.get("signature")
    if not isinstance(p, dict) or p.get("kind") != KIND or not isinstance(p.get("registry_name"), str) or not p["registry_name"].strip():
        return None
    if not isinstance(p.get("signed_at"), str) or not (p.get("card_etag") is None or isinstance(p.get("card_etag"), str)):
        return None
    if set(p) != {"kind", "registry_name", "card_etag", "signed_at"}:
        return None
    return p, (sig if isinstance(sig, dict) else {})


def key_origin(reg: Dict[str, Any]) -> Optional[str]:
    """The registry's own origin: the one its stored, signed card names; else the address the crawl reads it at."""
    url = None
    try:
        card = json.loads(reg.get("card_json") or "null")
        url = ((card or {}).get("identity") or {}).get("public_url")
    except ValueError:
        url = None
    url = url or reg.get("public_url")
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return None
    if parts.scheme not in ("https", "http") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def verify_ping(p: Dict[str, Any], sig: Dict[str, Any], jwks: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    from agentvault_registry.services.registry_card_signer_impl import verify_with_jwk
    if not (sig.get("value") and sig.get("kid")):
        return False, "unsigned"
    if not jwks:
        return False, "the registry's key set could not be read"
    key = next((k for k in (jwks.get("keys") or []) if isinstance(k, dict) and k.get("kid") == sig.get("kid")), None)
    if key is None:
        return False, "the key id is not in the registry's key set"
    try:
        ok = verify_with_jwk(p, sig["value"], key)
    except Exception as e:  # noqa: BLE001 - a malformed signature is a refusal, never a crash
        return False, f"verify error {type(e).__name__}"
    return (True, "ok") if ok else (False, "signature invalid")


def _time(v: str) -> Optional[float]:
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


async def handle(store: Any, body: Any, *, fetch_jwks: Callable[[str], Awaitable[Optional[Dict[str, Any]]]],
                 schedule: Callable[[Dict[str, Any]], None], now: Optional[float] = None) -> Tuple[int, Dict[str, Any]]:
    """(status, body) for one ping. fetch_jwks(url) reads a key set; schedule(registry row) queues its re-read."""
    now = time.time() if now is None else now
    shaped = _shape(body)
    if shaped is None:
        return 422, {"detail": f"a ping is {{ping: {{kind: {KIND}, registry_name, card_etag, signed_at}}, signature: {{alg, kid, value}}}}"}
    p, sig = shaped
    name = p["registry_name"].strip()
    reg = store.get_registry(name)
    if reg is None:
        return 404, {"detail": f"this index holds no registry named {name}: a ping schedules a re-read, it never adds a registry"}
    name = reg["name"]
    async with _LOCKS.setdefault(name.lower(), asyncio.Lock()):
        return await _decide(store, reg, name, p, sig, fetch_jwks=fetch_jwks, schedule=schedule, now=now)


async def _decide(store: Any, reg: Dict[str, Any], name: str, p: Dict[str, Any], sig: Dict[str, Any], *,
                  fetch_jwks: Callable[[str], Awaitable[Optional[Dict[str, Any]]]], schedule: Callable[[Dict[str, Any]], None],
                  now: float) -> Tuple[int, Dict[str, Any]]:
    signed_at = _time(p["signed_at"])
    if signed_at is None or now - signed_at > MAX_AGE_SECONDS or signed_at - now > FUTURE_SKEW_SECONDS:
        store.log_ping(name, p.get("card_etag"), "refused", "stale", at=now)
        return 403, {"detail": f"this ping is stale (signed {p['signed_at']}; a ping is taken within {MAX_AGE_SECONDS} seconds)"}
    last = store.last_ping_at(name, "scheduled")
    if last is not None and now - last < MIN_INTERVAL_SECONDS:
        store.log_ping(name, p.get("card_etag"), "dropped", "inside the minute", at=now)
        return 429, {"detail": RATE_SENTENCE}
    origin = key_origin(reg)
    jwks = await fetch_jwks(origin + JWKS_PATH) if origin else None
    ok, reason = verify_ping(p, sig, jwks)
    if not ok:
        store.log_ping(name, p.get("card_etag"), "refused", reason, at=now)
        return 403, {"detail": f"this ping is not signed by {name}'s card key ({reason})"}
    schedule(reg)
    store.log_ping(name, p.get("card_etag"), "scheduled", None, at=now)
    return 202, {"scheduled": True, "registry": name}
