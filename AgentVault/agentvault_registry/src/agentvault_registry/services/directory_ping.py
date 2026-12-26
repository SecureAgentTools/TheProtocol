"""V0674 74-X4 (DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.4, decided 2026-11-21 21:37Z): the registry's half of the signed
"my card changed" ping. The index's half (the /ping route, its door, the re-read, one ping a minute per registry) is the Directory's
(directory/ping.py in the stack).

When this registry's card epoch (`lifecycle.card_etag`, the etag the card builder's cheap path computes, compute_serve_etag) changes, it posts
{ping: {kind, registry_name, card_etag, signed_at}, signature: {alg, kid, value}} to `<index>/ping` of each configured index
(DIRECTORY_MTLS_URLS, else DIRECTORY_MTLS_URL: services/directory_registries.index_urls), over the same mTLS client the read path uses (this
registry's SVID). The signature is the card's own: the card key (registry_card_keystore), kid "<spiffe_id>#<rotation_seq>", over the ping's
canonical JSON, so the index checks it against the key set at this registry's own origin, as it checks the card.

The rules here:
  - DIRECTORY_CARD_PING_ENABLED (default off; only a yes word turns it on). Off reads nothing and sends nothing.
  - The first epoch a process sees is its baseline: a boot is covered by the index's own crawl. A changed epoch is posted to every index once.
  - One ping a minute per index (the index's own limit): a change inside the minute waits, and the newest epoch goes when the minute is up.
  - An index that fails (unreachable, or a refusal) is named in the cycle's result and the log, and that epoch is not re-sent to it: the
    index's cadence re-reads this registry. A 429 means a re-read is already scheduled there.
  - A registry with no card key yet sends nothing; this module never mints a key.
The state (the last epoch and time per index) lives in the leader's process: a leadership move takes a fresh baseline, and the cadence
covers a change made during the move.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

KIND = "tp.directory.card_ping.v1"          # the Directory's directory/ping.KIND
MIN_INTERVAL_SECONDS = 60                   # the Directory's one ping a minute per registry
POST_TIMEOUT_SEC = 10.0
_YES = ("1", "true", "yes", "on")
_BASELINE = "_baseline"


def enabled() -> bool:
    return (os.getenv("DIRECTORY_CARD_PING_ENABLED", "") or "").strip().lower() in _YES


def ping_body(*, registry_name: str, card_etag: Optional[str], signed_at: str) -> Dict[str, Any]:
    return {"kind": KIND, "registry_name": registry_name, "card_etag": card_etag, "signed_at": signed_at}


async def signed_ping(db: Any, *, registry_name: str, spiffe_id: str, card_etag: Optional[str]) -> Optional[Dict[str, Any]]:
    """The ping, signed with the card key; None when this registry holds no card key yet (the card is signed, and its key minted, on its
    first serve)."""
    from .registry_card_keystore import _current_key_row
    from .registry_card_signer_impl import sign_with_keypair
    row = await _current_key_row(db, spiffe_id)
    if row is None:
        return None
    body = ping_body(registry_name=registry_name, card_etag=card_etag, signed_at=dt.datetime.now(dt.timezone.utc).isoformat())
    return {"ping": body, "signature": {"alg": "EdDSA", "kid": f"{spiffe_id}#{row.rotation_seq}", "value": sign_with_keypair(body, row)}}


async def card_facts(db: Any) -> Dict[str, Any]:
    """This registry's name and SPIFFE ID as its card states them, and its card epoch, from the card builder's cheap path (the singleton row
    and the active policy; no economic reads, no sign): the etag the full build embeds in lifecycle.card_etag."""
    from sqlalchemy import select
    from .. import models
    from .registry_card_builder import _build_identity_block, _founded_at_fallback, compute_serve_etag
    row = (await db.execute(select(models.RegistryCard).where(models.RegistryCard.id == 1))).scalar_one_or_none()
    operator_card = row.card_json if (row and isinstance(row.card_json, dict)) else {}
    identity = _build_identity_block(operator_card, founded_fallback=await _founded_at_fallback(db))
    return {"registry_name": identity.get("registry_name"), "spiffe_id": identity.get("spiffe_id"),
            "card_etag": await compute_serve_etag(db)}


async def post_ping(url: str, envelope: Dict[str, Any]) -> Tuple[Optional[int], Any]:
    """POST the ping to `<url>/ping` with the read path's mTLS client. (status, the index's detail) or (None, why it was not delivered)."""
    from ..core import peer_reader
    from ..routers.public_directory import _client_kwargs
    kwargs = _client_kwargs(url)
    kwargs["timeout"] = POST_TIMEOUT_SEC
    try:
        async with peer_reader.client("directory_ping", cls="A1", mode="operator", **kwargs) as client:
            r = await client.post(f"{url.rstrip('/')}/ping", json=envelope)
    except Exception as e:  # noqa: BLE001 - one index's failure is named, never raised
        return None, f"unreachable: {type(e).__name__}"
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, (body.get("detail") if isinstance(body, dict) and "detail" in body else body)


async def run_cycle(db: Any, *, state: Dict[str, Any], now: float, urls: Optional[List[str]] = None,
                    facts: Optional[Callable[[Any], Awaitable[Dict[str, Any]]]] = None,
                    sign: Optional[Callable[..., Awaitable[Optional[Dict[str, Any]]]]] = None,
                    post: Optional[Callable[[str, Dict[str, Any]], Awaitable[Tuple[Optional[int], Any]]]] = None) -> Dict[str, Any]:
    """One check: ping every index this registry's card epoch has changed for. `state` carries the last epoch and time per index across
    cycles (the worker keeps it). The wire, the card's facts and the signer are replaceable for tests."""
    if not enabled():
        return {"enabled": False}
    from .directory_registries import index_label, index_urls
    urls = index_urls() if urls is None else urls
    if not urls:
        return {"enabled": True, "indexes": 0}
    f = await (facts or card_facts)(db)
    etag = f.get("card_etag")
    out: Dict[str, Any] = {"enabled": True, "card_etag": etag, "baseline": False, "sent": [], "held": [], "failed": [],
                           "no_card_key": False}
    if _BASELINE not in state:
        state[_BASELINE] = etag
        for url in urls:
            state[url] = {"etag": etag, "at": None}
        out["baseline"] = True
        return out
    envelope = None
    for url in urls:
        last = state.get(url) or {"etag": state[_BASELINE], "at": None}
        if last.get("etag") == etag:
            continue
        if last.get("at") is not None and now - last["at"] < MIN_INTERVAL_SECONDS:
            out["held"].append(index_label(url))
            continue
        if envelope is None:
            envelope = await (sign or signed_ping)(db, registry_name=f.get("registry_name"), spiffe_id=f.get("spiffe_id"), card_etag=etag)
            if envelope is None:
                out["no_card_key"] = True
                logger.warning("[directory-ping] no card key yet: no ping for epoch %s", etag)
                return out
        status, detail = await (post or post_ping)(url, envelope)
        state[url] = {"etag": etag, "at": now}
        if status in (202, 429):
            out["sent"].append(index_label(url))
        else:
            out["failed"].append({"index": index_label(url), "status": status, "detail": detail})
            logger.warning("[directory-ping] %s did not take the ping for epoch %s (%s): %s; its cadence re-reads this registry",
                           index_label(url), etag, status, detail)
    return out
