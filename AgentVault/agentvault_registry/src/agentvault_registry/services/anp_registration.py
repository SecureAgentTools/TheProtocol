"""V0688 ANP-KEY: the registration of a did:wba name, by a request signed with the name's key.

What a request must show, in this order (each step runs only when the one before it passed, and nothing before the fetch touches the network):

  1. the three signature headers read strictly (services/anp_request_proof);
  2. the name in the keyid is a did:wba name this registry enrolls (anp_enrollment.not_enrolled) and a name it reads (did_document_fetch);
  3. a row with that literal name (a did:wba name matches a did:wba row and no other: no did:theprotocol: or did:cos: row is ever its row):
       - the row keeps a key: the signature must verify with THAT key and the keyid must be the kept one; nothing is read from the network;
       - the row is not active: refused;
       - else the name is new, or its row has no kept key yet, and the document proves it:
  4. at most 10 reads an hour per source (an IPv6 source is its /64) and 20 an hour per name host, counted in this registry's own store (not the
     shared limiter, whose bypass does not reach it), then the DID document is read (services/did_document_fetch), checked (services/anp_did_document), the
     signature verified with the key it lists, an `e1_` name's proof and fingerprint checked;
  5. the nonce is taken (a request is taken once), and the row is written: a new row (card and ledger profile as before), or the four anp_* columns
     of the existing active row, set only where still empty.

The sentences a caller reads are fixed ones (anp_refusal): nothing the host sent is in them.
"""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Collection, List, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Agent, AgentCard
from .anp_did_document import b64url_decode, check_document, key_from_document, parse_document, verify_binding
from .anp_enrollment import KeptKey, NOT_A_WBA_NAME, auto_enroll_foreign_agent, not_enrolled
from .anp_refusal import AnpRefused
from .anp_request_proof import _redis, claim_nonce, parse_request_proof, signature_holds
from .did_document_fetch import FetchedDocument, WbaName, fetch_did_document, parse_wba_name, refuse_own_domain

FETCHES_PER_HOUR_PER_SOURCE = 10
FETCHES_PER_HOUR_PER_HOST = 20
COUNT_WINDOW_SECONDS = 3600
COUNT_PREFIX = "anp:register:reads:"
_CARD_HELD = "A card for this name is already held in this registry, so this name takes no new row."


@dataclass(frozen=True)
class RequestParts:
    method: str
    path: str
    query: str
    body: bytes
    signature_input: Tuple[str, ...]
    signature: Tuple[str, ...]
    digest: Tuple[str, ...]


@dataclass(frozen=True)
class Profile:
    name: Optional[str] = None
    description: Optional[str] = None
    capabilities: Optional[List[str]] = None


@dataclass(frozen=True)
class Registration:
    agent: Agent
    is_new: bool
    name: str
    message: str


Fetch = Callable[[WbaName], Awaitable[FetchedDocument]]
CountFetch = Callable[[str, str], Awaitable[None]]


# --------------------------------------------------------------------------------------------------------------------------------------
# This registry's own address
# --------------------------------------------------------------------------------------------------------------------------------------

def own_netlocs() -> List[str]:
    """The https addresses this registry names for itself in its configuration (never the request's Host header), without the default port."""
    from ..core.public_url import credential_home_url, public_base_url_static
    found: List[str] = []
    for raw in (public_base_url_static(), credential_home_url()):
        if not raw:
            continue
        part = urlsplit(raw)
        if part.scheme != "https" or not part.hostname:
            continue
        netloc = part.hostname.lower() + (f":{part.port}" if part.port not in (None, 443) else "")
        if netloc not in found:
            found.append(netloc)
    return found


def own_hostnames(netlocs: Collection[str]) -> List[str]:
    return sorted({n.rsplit(":", 1)[0] if n.rsplit(":", 1)[-1].isdigit() else n for n in netlocs})


def targets_for(netlocs: Collection[str], path: str, query: str) -> List[Tuple[str, str]]:
    suffix = path + (("?" + query) if query else "")
    return [(f"https://{n}{suffix}", n) for n in netlocs]


# --------------------------------------------------------------------------------------------------------------------------------------
# The count of reads per source
# --------------------------------------------------------------------------------------------------------------------------------------

def source_of(address: Optional[str]) -> str:
    """The source a read is counted against: an IPv4 address as it is, an IPv6 address as its /64 (a client holds a whole /64 and can take any
    address in it), an IPv4-mapped IPv6 address as the IPv4 address, anything else as one shared source."""
    try:
        ip = ipaddress.ip_address((address or "").strip())
    except ValueError:
        return "ip:unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return f"ip:{ip.ipv4_mapped}"
        return f"ip:{ipaddress.ip_network((ip, 64), strict=False)}"
    return f"ip:{ip}"


async def _within(store, scope: str, subject: str, limit: int, now: float) -> bool:
    """Count one read against (scope, subject) in the hour's window: True while the count is at or under the limit."""
    window = int(now // COUNT_WINDOW_SECONDS)
    key = COUNT_PREFIX + scope + ":" + hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32] + f":{window}"
    try:
        seen = await store.incr(key)
        await store.expire(key, 2 * COUNT_WINDOW_SECONDS)
    except Exception:
        raise AnpRefused(503, "This registry cannot count registrations now, so it reads no DID document now.") from None
    return seen <= limit


async def count_fetch(source: str, host: str, *, now: Optional[float] = None) -> None:
    """The reads of a DID document an hour: 10 per source and 20 per name host, in this registry's own store (the nonce store), one window a clock
    hour. Counted only where a read is about to happen: an answer from a kept key costs the source nothing. The shared limiter's bypass (the
    sandbox) does not reach this count, and a store that cannot be reached refuses."""
    store = await _redis()
    if store is None:
        raise AnpRefused(503, "This registry cannot count registrations now, so it reads no DID document now.")
    moment = time.time() if now is None else now
    if not await _within(store, "source", source, FETCHES_PER_HOUR_PER_SOURCE, moment):
        raise AnpRefused(429, "This source has registered its limit of new names this hour. Try again later.")
    if not await _within(store, "host", host, FETCHES_PER_HOUR_PER_HOST, moment):
        raise AnpRefused(429, "This registry has read its limit of DID documents from this host this hour. Try again later.")


# --------------------------------------------------------------------------------------------------------------------------------------
# The rows
# --------------------------------------------------------------------------------------------------------------------------------------

async def _row(db: AsyncSession, did: str) -> Optional[Agent]:
    """The row with exactly this name. Never a row of another method: did:wba:X is not did:theprotocol:X and is not did:cos:X."""
    # populate_existing: a look after a write by someone else shows the database, not the copy this session read earlier
    result = await db.execute(select(Agent).where(Agent.did == did).execution_options(populate_existing=True))
    return result.scalar_one_or_none()


async def _card_held(db: AsyncSession, did: str) -> bool:
    """True when a card (active or not) already holds this name: the unique name of the cards table says no second one, and the name's row may
    be gone while its card stays (an admin's hard delete keeps the card)."""
    hit = (await db.execute(select(AgentCard.id).where(AgentCard.agent_did == did).limit(1))).first()
    return hit is not None


def _keeps_key(row: Agent) -> bool:
    return bool(row.anp_key_id) and isinstance(row.anp_key_jwk, dict) and bool(row.anp_key_jwk.get("x"))


async def _card_name(db: AsyncSession, agent: Agent) -> str:
    card = (await db.execute(select(AgentCard).where(AgentCard.agent_did == agent.did))).scalar_one_or_none()
    return card.name if card else f"Agent {agent.did}"


def _same_key(row: Agent, key_id: str, jwk: dict) -> bool:
    return _keeps_key(row) and row.anp_key_id == key_id and row.anp_key_jwk.get("x") == jwk.get("x")


# --------------------------------------------------------------------------------------------------------------------------------------
# The registration
# --------------------------------------------------------------------------------------------------------------------------------------

async def register_did_wba(db: AsyncSession, parts: RequestParts, profile: Profile, *, netlocs: Collection[str], source: str,
                           fetch: Optional[Fetch] = None, count: Optional[CountFetch] = None, claim=None,
                           now: Optional[float] = None) -> Registration:
    """Register or find the row of the name a signed request proves. Raises AnpRefused (a status and a fixed sentence)."""
    proof = parse_request_proof(signature_input=parts.signature_input, signature=parts.signature, digest=parts.digest, body=parts.body, now=now)
    if not netlocs:
        raise AnpRefused(503, "This registry does not know its own public address, so it takes no signed registration now.")
    if not_enrolled(proof.did, True):
        raise AnpRefused(403, NOT_A_WBA_NAME)
    name = parse_wba_name(proof.did)
    for host in own_hostnames(netlocs):
        refuse_own_domain(name, host)
    targets = targets_for(netlocs, parts.path, parts.query)
    taking = claim or claim_nonce

    row = await _row(db, name.did)
    if row is not None and _keeps_key(row):
        if proof.key_id != row.anp_key_id:
            raise AnpRefused(401, "The key named in the signature is not the key kept for this name.")
        try:
            kept = b64url_decode(row.anp_key_jwk["x"])
        except ValueError:
            raise AnpRefused(401, "The signature does not verify with the key kept for this name, for this registry's own public address.") from None
        if not signature_holds(proof, kept, method=parts.method, targets=targets):
            raise AnpRefused(401, "The signature does not verify with the key kept for this name, for this registry's own public address.")
        await taking(proof.key_id, proof.nonce)
        return Registration(row, False, await _card_name(db, row), "Agent already registered in this registry")
    if row is not None and row.status != "active":
        raise AnpRefused(403, "The row of this name is not active, so it takes no key now.")
    if row is None and await _card_held(db, name.did):
        raise AnpRefused(409, _CARD_HELD)

    # A new name, or a row that keeps no key yet: the name's own DID document proves it. The read can take seconds: the transaction the lookup
    # opened ends first, so no database connection waits on a stranger's host.
    await db.rollback()
    await (count or count_fetch)(source, name.host)
    if fetch is None:
        hosts = own_hostnames(netlocs)

        async def fetch(wanted: WbaName) -> FetchedDocument:
            return await fetch_did_document(wanted, own_hosts=hosts)
    fetched = await fetch(name)
    doc = parse_document(fetched.body)
    check_document(doc, name)
    key = key_from_document(doc, name, proof.key_id)
    if not signature_holds(proof, key.public_bytes, method=parts.method, targets=targets):
        raise AnpRefused(401, "The signature does not verify with the key the DID document of this name lists, for this registry's own public address.")
    verify_binding(doc, name, key)
    await taking(proof.key_id, proof.nonce)

    read_at = datetime.datetime.now(datetime.timezone.utc)
    kept_key = KeptKey(jwk=key.jwk, key_id=key.key_id, doc_sha256=fetched.sha256, read_at=read_at)
    row = await _row(db, name.did)
    if row is None:
        try:
            agent = await auto_enroll_foreign_agent(db, name.did, None, profile.name, profile.description, profile.capabilities,
                                                    key_checked=True, kept_key=kept_key)
        except ValueError:
            row = await _row(db, name.did)
            if row is not None and _same_key(row, key.key_id, key.jwk):
                return Registration(row, False, await _card_name(db, row), "Agent already registered (concurrent enrollment)")
            if row is None:
                raise AnpRefused(409, _CARD_HELD) from None
            raise AnpRefused(401, "This name was registered with another key a moment ago.") from None
        agent_name = profile.name or f"External Agent ({name.did.split(':', 2)[-1]})"
        return Registration(agent, True, agent_name, "Agent auto-enrolled: the key of its did:wba name was proved")
    if _keeps_key(row):
        if _same_key(row, key.key_id, key.jwk):
            return Registration(row, False, await _card_name(db, row), "Agent already registered in this registry")
        raise AnpRefused(401, "This name was registered with another key a moment ago.")
    if row.status != "active":
        raise AnpRefused(403, "The row of this name is not active, so it takes no key now.")
    done = await db.execute(update(Agent).where(Agent.id == row.id, Agent.status == "active", Agent.anp_key_id.is_(None)).values(
        anp_key_jwk=kept_key.jwk, anp_key_id=kept_key.key_id, anp_doc_sha256=kept_key.doc_sha256, anp_doc_read_at=read_at
    ).execution_options(synchronize_session=False))
    await db.commit()
    row = await _row(db, name.did)
    if done.rowcount != 1 and not (row is not None and _same_key(row, key.key_id, key.jwk)):
        raise AnpRefused(401, "This name was registered with another key a moment ago.")
    return Registration(row, False, await _card_name(db, row), "The key of this did:wba name was proved and is kept now")
