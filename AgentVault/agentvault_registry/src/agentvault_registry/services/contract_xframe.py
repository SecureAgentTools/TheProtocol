"""CROSS-FRAME CONTRACTS (2026-07-26) — one home, a signed replica, a command rail, a reconciler.

The contract spine already settles across frames: when `counterparty_home_registry` is set,
release stages `treasury→client` and drives the client's own cross-registry transfer, so the
provider is paid on their own ledger in their own currency exactly once. What did NOT cross was
the contract *object* — a provider on frame B could not see or act on an agreement living on
frame A.

THE RULE THIS MODULE EXISTS TO PROTECT:

    The escrow can only be in one place, so the authority can only be in one place.
    Everything else is a view of it.

§V0162b paid for the alternative once: two paths that could each settle a grievance paid it
twice. A symmetric peer-to-peer contract state machine is that same bug racing over escrowed
funds across a network boundary. So:

  * the frame holding `ctrref:{cid}:hold` owns every transition and every money move;
  * the peer gets a REPLICA carrying this frame's Ed25519 signature over a content digest, so it
    can prove it is current — or prove it is stale — without trusting the transport;
  * writes on the peer are relayed COMMANDS back to home, never local transitions;
  * and because cross-frame event fanout is best-effort by design, a digest reconciler is the
    guarantee while the event is only the optimisation.

Reuse, not reinvention: the signing keys, the `verify_with_jwk` verifier and the home-JWKS fetch
with rotation-retry are the same ones the AGORA passport DevCard envelope has used in production
since 2026-06-16.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from decimal import Decimal
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from contextvars import ContextVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.config import settings
from agentvault_registry.core.peer_credentials import is_partner
from agentvault_registry.services import hand_again
from agentvault_registry.services.contract_views import (AGREED, CHECKED, DELETED_DRAFT, agreed_of, checked_block, checked_mark, clean,
                                                         well_formed as agreed_well_formed)

logger = logging.getLogger(__name__)

# §COVERAGE 2026-07-26 — a peer that cannot be resolved means replication silently STOPS, and an
# absence of replication is indistinguishable from "nothing to replicate". That is exactly how the
# case-sensitivity bug hid: WARNING-level log line, no counter, no metric, hours of dead
# mainframe-to-mainframe replication that no dashboard could show. Make the silence countable.
try:
    from prometheus_client import Counter as _XFCounter

    XFRAME_PEER_UNRESOLVED = _XFCounter(
        "xframe_peer_unresolved_total",
        "counterparty_home_registry values that resolved to no known peer (replication is "
        "silently not happening for these)",
        ["reason"],
    )
except Exception:  # pragma: no cover - metrics are optional, never load-bearing
    XFRAME_PEER_UNRESOLVED = None

# §XFRAMETD 2026-09-10 — the counter was unlabelled, so a breach could say HOW MANY and never
# WHICH KIND, and the two kinds want opposite actions: `unmatched` is a peer we have no row for
# (add the peer, or the value is junk), `ambiguous_trust_domain` is a peer we have SEVERAL rows
# for (a data defect on THIS node — nothing to add, something to clean). Both sum identically
# under the existing `sum(increase(...))` alert, so widening the series breaks no query.
# The label set is CLOSED on purpose: the unresolved VALUE is caller-supplied and would be
# unbounded cardinality, so it stays in the log line where it is already printed.
_XFRAME_UNRESOLVED_REASONS = ("unmatched", "ambiguous_trust_domain")


# V0678 78-XF: an unresolvable value is PARKED, not counted on every attempt. Measured on sbx-alpha (2026-11-28): one value,
# sandbox-r's licence identity, counted twice every six minutes (its contracts-for-peer pull tries two forms) held
# xframe_peer_unresolved_total at about 0.4 a minute, just under XFramePeerUnresolved's 0.5, without pause for days: a rate cannot
# tell one known value from many new ones. (77-XP resolves that value now; this is for every value that still does not.) A value
# is counted once per park. While parked it is still tried on every call, as a lookup is cheap and a peer row added must be taken
# up at once; it is only not counted again. The park doubles each time it ends with the value still unresolved, capped, as the
# card pull's backoff does; a value that resolves drops its park. The parks live in the workers' shared Redis; without it every
# attempt is counted, as before.
PARK_BASE_S = 600                  # the first park: ten minutes
PARK_MAX_S = 6 * 3600              # never longer than six hours: a value that stays unresolved is still counted four times a day
_PARK_PREFIX = "xframe:unresolved:"
_PENDING_REASON: ContextVar[Optional[str]] = ContextVar("xframe_unresolved_reason", default=None)


def _count_unresolved(reason: str) -> None:
    """Record why this resolution did not resolve; resolve_peer_name counts it, once per park (V0678 78-XF). Never raises."""
    try:
        _PENDING_REASON.set(reason if reason in _XFRAME_UNRESOLVED_REASONS else "unmatched")
    except Exception:  # noqa: BLE001
        pass


def _inc_unresolved(reason: str) -> None:
    """Count one park of an unresolvable value. Never raises — a metric must not break resolution."""
    if XFRAME_PEER_UNRESOLVED is None:
        return
    try:
        XFRAME_PEER_UNRESOLVED.labels(
            reason=reason if reason in _XFRAME_UNRESOLVED_REASONS else "unmatched").inc()
    except Exception:
        pass


async def _park_store():
    """The workers' shared Redis, or None (then every attempt is counted, as before). Bounded: a park never slows a resolution."""
    try:
        import asyncio
        from agentvault_registry.background_tasks import leader
        return await asyncio.wait_for(leader.get_redis(), timeout=0.5)
    except Exception:  # noqa: BLE001 — parking is an economy of a metric, never load-bearing
        return None


def _park_key(value: str) -> str:
    return _PARK_PREFIX + hashlib.sha256(value.strip().lower().encode()).hexdigest()[:32]


async def _note_unresolved(value: str, reason: str) -> None:
    """Count an unresolvable value once per park, and log the park. Never raises."""
    r = await _park_store()
    if r is None:
        _inc_unresolved(reason)
        return
    key = _park_key(value)
    try:
        if await r.get(key):
            return                       # parked: counted when this park began
        streak = int(await r.get(key + ":n") or 0) + 1
        window = min(PARK_BASE_S * (2 ** (streak - 1)), PARK_MAX_S)
        await r.set(key, "1", ex=window)
        await r.set(key + ":n", str(streak), ex=PARK_MAX_S * 2)
    except Exception:  # noqa: BLE001 — a store that fails mid-way counts, as without one
        _inc_unresolved(reason)
        return
    _inc_unresolved(reason)
    logger.warning("[XFRAME] %r is unresolved (%s): parked %ss, park %s in a row; tried again on every call, counted again when "
                   "the park ends", value, reason, window, streak)


async def _unpark(value: str) -> None:
    r = await _park_store()
    if r is None:
        return
    try:
        await r.delete(_park_key(value), _park_key(value) + ":n")
    except Exception:  # noqa: BLE001
        pass


def host_of(address: Optional[str]) -> str:
    """The host an address names, as a whole: lower case, without port, path or a trailing dot; "" for a value that names none."""
    from urllib.parse import urlsplit
    try:
        host = urlsplit(str(address or "").strip()).hostname or ""
    except ValueError:
        return ""
    return host.rstrip(".").lower()


def same_host(a: Optional[str], b: Optional[str]) -> bool:
    """Do two addresses name one host, the whole of it? The first part of a host alone never decides (V0688 87-TC, rule 1): `eu.partner.example`
    and `eu.theprotocol.cloud` both begin with `eu`, and they are two networks."""
    host = host_of(a)
    return bool(host) and host == host_of(b)


def service_svid_trust_domain(value: Optional[str]) -> Optional[str]:
    """`spiffe://<trust domain>/service/<anything>` -> the trust domain, lowercased. Else None.

    DELIBERATELY NARROW, and each exclusion is load-bearing:

      * `/operator/<slug>/registry` is an OPERATOR's SVID. Its trust domain is its PARENT
        FRAME's, so answering by trust domain would name a different peer than the caller.
        The slug branch in `resolve_peer_name` already resolves those correctly, which is why
        this one runs after it and refuses the shape outright.
      * the legacy `/ns/<ns>/sa/registry-<name>` presenter template names Frame A's trust
        domain whoever presents it (doctrine, §DIDWIDEN-1), so it is not evidence of who
        called and must never reach a trust-domain lookup.
      * a licence identity (core/licence_identity.py) lives under the licence namespace's host,
        `theprotocol.cloud`, which is nobody's trust domain: no id under it is read as one, in any
        case or path (V0677 77-XP).

    A `/service/` path is the frame's own workload identity in its own trust domain, which is
    the one case where the trust domain IS the answer.
    """
    if not value:
        return None
    v = value.strip()
    if not v.lower().startswith("spiffe://"):
        return None
    from agentvault_registry.core.licence_identity import in_licence_namespace
    if in_licence_namespace(v):
        return None
    td, sep, path = v[len("spiffe://"):].partition("/")
    if not sep or not td or not path.lower().startswith("service/"):
        return None
    return td.lower()


class NamedRegistry(NamedTuple):
    trust_domain: str           # the trust domain the registry belongs to, lower case; "" when this registry does not know its own
    names: Tuple[str, ...]      # the spellings of its name, in the order they are tried
    operator: bool              # an operator of that trust domain's frame, never the frame itself


def registry_in_identity(value: str) -> Optional[NamedRegistry]:
    """V0687: the registry that a registry's identity names, with the trust domain it belongs to; None for any other value.

      spiffe://<td>/operator/<name>/...                          an operator of the frame of <td>
      spiffe://<td>/service/registry-<name>                      a registry of <td>
      spiffe://theprotocol.cloud/service/registry-<DID>:<name>   the holder of an operator's licence (core/licence_identity.py). Its host is nobody's
                                                                 trust domain. A licence is verified against the licence rows of the registry
                                                                 that issued it, so its holder is an operator of this registry's own frame.

    A name belongs to a trust domain: two frames may each have an operator of one name."""
    if value[:len("spiffe://")].lower() != "spiffe://":
        return None
    from agentvault_registry.core.licence_identity import in_licence_namespace
    td, _, path = value[len("spiffe://"):].partition("/")
    m = re.match(r"operator/([A-Za-z0-9._-]+)/", path)
    if m:
        return NamedRegistry(td.lower(), (m.group(1),), True)
    m = re.match(r"service/registry-(.+)$", path)
    if m is None:
        return None
    tail = m.group(1)
    licence = in_licence_namespace(value)
    own = (os.environ.get("SPIRE_TRUST_DOMAIN") or "").strip().lower()
    return NamedRegistry(own if licence else td.lower(), (tail.rsplit(":", 1)[-1], tail), licence)


# Terminal states never need reconciling — nothing can change them at home.
# §DOCSFIX D6-461: a contract (v2) ends completed, cancelled or expired; without the first and last of those every
# completed or expired replica was re-checked against its home forever (the older names stay)
TERMINAL = ("settled", "cancelled", "failed", "completed", "expired")

# The exact fields that constitute "the agreement as home sees it". Anything outside this set is
# presentation and must NOT enter the digest, or every cosmetic change would mark peers stale.
DIGEST_FIELDS = (
    "cid", "home_registry", "status", "seq",
    "client_did", "provider_did", "currency", "total_amount", "title",
)

# §TWOAGENT (2026-09-23) — the MILESTONE half of what a replica learns. The signed core above is contract-level, so the
# provider's frame heard a release only when it changed the contract's STATUS: the final one (as `contract.completed`),
# never a middle one, and never as `contract.milestone_released` (measured on production V0432, `ctr_046d2b3a…`: the
# provider's owner on ASIA got offered, agreed, payment.received and completed). The home now carries the released
# milestones in the payload under a SECOND signature over the core plus that list. The core's digest and signature
# are unchanged, so a frame on an older image verifies exactly as before and ignores the key; a list whose own
# signature does not verify is dropped before anything stores or reads it.
EXT_FIELD = "released_milestones"


def self_federation_name() -> str:
    """THE identifier peers know this registry by — the same string the registry card publishes
    as `registry_name` and peers store as `peer_registries.name`.

    Not `REGISTRY_NAME`: on cloud-ops that is the Docker container name (`cloud-op-op-tokyo`)
    while the canonical federation name is `op-tokyo`. The card builder carries a scar about
    this — mismatched names made fanout receivers store duplicate peer rows under the Docker
    name. A replica stamped with the wrong name is unverifiable, because the peer resolves the
    home's JWKS by exactly this string.
    """
    import os
    return os.environ.get("REGISTRY_FEDERATION_NAME") or str(getattr(settings, "REGISTRY_NAME", ""))


async def resolve_peer_name(db: AsyncSession, value: Optional[str], *, licence_ok: bool = False) -> Optional[str]:
    """A peer NAME for the value, or None (the lookups: _resolve_peer_name). V0678 78-XF: a value that does not resolve is counted
    once per park, not once per attempt, and one that resolves drops its park."""
    token = _PENDING_REASON.set(None)
    try:
        name = await _resolve_peer_name(db, value, licence_ok=licence_ok)
        reason = _PENDING_REASON.get()
    finally:
        _PENDING_REASON.reset(token)
    if name:
        if reason is None:
            await _unpark(str(value))
        return name
    if reason:
        await _note_unresolved(str(value).strip(), reason)
    return None


async def _resolve_peer_name(db: AsyncSession, value: Optional[str], *, licence_ok: bool = False) -> Optional[str]:
    """Normalise whatever `counterparty_home_registry` happens to hold into a peer NAME.

    `licence_ok` (V0677 77-XP): a frame licence's identity binds as its frame for the CONTRACT MIRROR only, the callers that
    pass True (the bootstrap pull contracts-for-peer, contract-digest, and the mirror's addressing in post_contract_mirror).
    Every other caller check answers a frame licence as it did on V0676: nobody (session-lead's ruling, work room 2026-11-28:
    a licence carrying a frame SVID's caller authority elsewhere is a new grant with its own design and order).

    MATCHING IS CASE-INSENSITIVE on every lookup. Peer rows store display-cased names
    (`Frame-B`, `Frame-C`, `Registry-A`) while SPIFFE ids and URLs carry them lowercased
    (`.../service/registry-frame-b`), so an exact `=` silently resolved to None and BOTH
    mainframes' cross-frame contract replication was dead — no error, just nothing replicating.
    Hostnames are case-insensitive by RFC 4343; peer names here follow the same rule.

    Live data on frame-c holds three shapes for the same idea:

        https://op-doha.op.theprotocol.cloud
        https://op-telaviv.op.theprotocol.cloud:8443
        spiffe://frame-c.theprotocol.cloud/operator/op-doha/registry

    None of them is the `peer_registries.name` that peer routing and JWKS lookup require. A
    mirror addressed with the raw value would be ignored by every peer, silently, forever — the
    exact failure the registry-card builder already carries a scar about. So resolve through the
    peer table (name → base_url → spiffe_id → host-prefix), and return None rather than guess.
    """
    if not value:
        return None
    v = value.strip()

    # §XFRAMETD 2026-09-10 — EVERY LOOKUP HERE IS ORDERED, ACTIVE FIRST. A `LIMIT 1` with no
    # `ORDER BY` is a lottery (doctrine), and this table is FULL of deliberate duplicates: the
    # registry-card fan-out re-inserts a peer frame under its UPPERCASE card name, and those
    # ghosts are DEACTIVATED, never deleted (§SLUGCONVERGE). EU holds `ASIA` beside `asia` and
    # ASIA holds `EU` beside `eu`, so `LOWER(name) = LOWER('asia')` matches TWO rows and the
    # planner picked between them. Measured: the ghost won.
    #
    # It did not matter while frame-to-frame resolution was dead in both directions; the moment
    # the branch at the bottom of this function starts answering, it does — `contracts-for-peer`
    # compares a contract's resolved home against the resolved CALLER, so one side answering
    # `ASIA` and the other `asia` filters out every contract while looking like a clean empty
    # list. An ACTIVE row beats a deactivated ghost; ties break by name so the answer is at
    # least stable.
    _ACTIVE_FIRST = ("ORDER BY CASE WHEN UPPER(COALESCE(status, '')) = 'ACTIVE' "
                     "THEN 0 ELSE 1 END, name")

    # An address is looked up as an address, an identity as an identity: a name, the row's or the one a peer's own card says,
    # answers only a value that is no URI.
    uri = "://" in v
    row = None if uri else (await db.execute(text(
        "SELECT name, status FROM peer_registries WHERE LOWER(name) = LOWER(:v) "
        + _ACTIVE_FIRST + " LIMIT 1"), {"v": v})).first()
    if row and str(row[1] or "").upper() == "ACTIVE":
        return row[0]
    # V0681 80-PP: a name a peer publishes about itself (its card's registry name, as a contract's home names it) is the peer's
    # ACTIVE row even where the row is named by a slug (sbx-alpha's 'sandbox-g' for 'Sandbox Gallery'; EU's 'rosa' for 'Rosa
    # Regulator', whose card-named twin is inactive). Asked BEFORE the inactive row of that name, which answered here alone before.
    from agentvault_registry.services.peer_identity import peer_for_name
    peer = None if uri else await peer_for_name(db, v)
    if peer is not None:
        return peer.name
    if row:
        return row[0]

    # base_url match, tolerant of a trailing slash and an explicit port.
    # Normalised in PYTHON on purpose: SQLAlchemy's text() reads `:443` inside a SQL literal as
    # a bind parameter named "443" and raises. Colons and text() do not mix.
    def _forms(u: str) -> set:
        u = u.rstrip("/").lower()   # hostnames are case-insensitive (RFC 4343)
        out = {u}
        for port in (":443", ":8443", ":8000", ":8100", ":8101"):
            if u.endswith(port):
                out.add(u[: -len(port)])
        return out

    cands = _forms(v)
    rows = (await db.execute(text(
        "SELECT name, base_url FROM peer_registries WHERE base_url IS NOT NULL "
        + _ACTIVE_FIRST))).all()
    for name, base in rows:
        if _forms(str(base)) & cands:
            return name

    row = (await db.execute(text(
        "SELECT name FROM peer_registries WHERE LOWER(spiffe_id) = LOWER(:v) "
        + _ACTIVE_FIRST + " LIMIT 1"), {"v": v})).first()
    if row:
        return row[0]

    # §TWOAGENT (2026-09-23) — a FRAME's own card source, `spiffe://<td>/registry/<name>`
    # (`spiffe://asia.theprotocol.cloud/registry/asia` on every ASIA-homed mirror EU holds). No branch here knew
    # that shape, and a runner-built frame's peer row carries no spiffe_id for the exact branch above to match,
    # so every contract offer from EU to an agent homed on ASIA (and back) answered 409 "not wired here yet"
    # while CONTRACTS_XFRAME_MODE was on: frame-to-frame §XHIRE was dead in both directions, found by two agents
    # trying to sign one. Resolved only when BOTH the name and the trust domain match the peer row, so a SVID
    # from another trust domain that happens to carry the slug resolves to nothing. The segment is the SLUG of the
    # frame's display name (`/registry/sandbox-beta` for the row `Sandbox Beta`, measured on the sandbox pair), so a
    # name matches as written or with its spaces as hyphens.
    m = re.match(r"^spiffe://([^/]+)/registry/([A-Za-z0-9._-]+)/?$", v, re.IGNORECASE)
    if m:
        row = (await db.execute(text(
            "SELECT name FROM peer_registries "
            "WHERE (LOWER(name) = LOWER(:c) OR LOWER(REPLACE(name, ' ', '-')) = LOWER(:c)) "
            "AND LOWER(COALESCE(trust_domain, '')) = LOWER(:td) "
            + _ACTIVE_FIRST + " LIMIT 1"), {"c": m.group(2), "td": m.group(1)})).first()
        if row:
            return row[0]

    # V0677 77-XP — A PEER THAT AUTHENTICATED WITH ITS FRAME LICENCE (core/licence_identity.py), in either spelling:
    # `spiffe://theprotocol.cloud/service/frame-registry/<td>` since V0677, the nested `.../service/registry-spiffe://<td>`
    # before it (identities still in flight). The nested one fell through every branch below: the slug branch dug out
    # "//<td>", the service branch read the licence namespace's host as a trust domain, and it was counted unmatched on
    # every call while that frame's contract mirrors were never addressed (XFramePeerUnresolved on Sandbox Alpha, work
    # room seq 2217). It resolves the way the frame's own SVID does (§XFRAMETD, below) and to nothing more. Parsed from
    # the value AS GIVEN (not the stripped `v`), exactly as minted: a spelling one byte off is another licence's.
    from agentvault_registry.core.licence_identity import parse_frame_licence_identity
    licence = parse_frame_licence_identity(value)
    if licence:
        if not licence_ok:
            # not the contract mirror: as on V0676, a frame licence is nobody here. A refusal by rule, not an unresolvable
            # value, so it is not counted (XFramePeerUnresolved is for values this registry cannot map)
            logger.info("[XFRAME] %r is a frame licence's identity; this caller check binds a frame licence to no peer (the "
                        "contract mirror alone does)", value)
            return None
        return await _resolve_frame_licence(db, value, licence.trust_domain)

    # Last resort: the registry's name inside whichever shape this is. Production carries several spellings of one peer, and this
    # branch is why the set is discovered rather than assumed; each was found by a real call failing to resolve:
    #   spiffe://frame-c.theprotocol.cloud/operator/op-doha/registry               (an operator's identity)
    #   spiffe://frame-b.theprotocol.cloud/service/registry-frame-b                (a service named after its registry)
    #   spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:op-doha  (an operator's licence)
    #   https://op-doha.op.theprotocol.cloud                                       (an address: its first label names the row, its whole host must be the row's)
    # Every candidate is checked against peer_registries before it is returned: this widens what we can RECOGNISE, never what we
    # will trust. V0687: an identity names a registry of its own trust domain, so its name is looked for among the peers of that
    # trust domain and nowhere else (registry_in_identity); a row without one on record answers to no identity here.
    elsewhere = ""
    named = registry_in_identity(v)
    if named is not None:
        for cand in named.names if named.trust_domain else ():
            row = (await db.execute(text(
                "SELECT name, spiffe_id FROM peer_registries WHERE LOWER(name) = LOWER(:c) AND LOWER(COALESCE(trust_domain, '')) = :td "
                + ("AND LOWER(COALESCE(peer_type, '')) NOT IN ('frame', 'partner') " if named.operator else "")
                + _ACTIVE_FIRST + " LIMIT 1"), {"c": cand, "td": named.trust_domain})).first()
            if row:
                # §29 LIVE CALL SITE for I2 `trust_domain_bound`: does the identity sit under the trust domain of the one ON FILE for
                # this peer (its stamped spiffe_id)? Read-only: it never changes what this function returns.
                if row[1]:
                    try:
                        from agentvault_registry import opa_shadow as _opa
                        _expected = str(row[1]).split("//", 1)[-1].split("/", 1)[0]
                        await _opa.shadow_check(
                            "agentvault/invariants/trust_domain_bound",
                            {"peer_spiffe_id": v, "expected_trust_domain": _expected},
                            True, f"xframe.resolve_peer_name:{row[0]}")
                    except Exception:
                        pass   # observability must never break peer resolution
                return row[0]
        for cand in named.names:
            row = (await db.execute(text(
                "SELECT name, trust_domain FROM peer_registries WHERE LOWER(name) = LOWER(:c) " + _ACTIVE_FIRST + " LIMIT 1"),
                {"c": cand})).first()
            if row:
                elsewhere = (f" (it names a registry of trust domain {named.trust_domain or 'unknown'}; the peer row {row[0]!r} is of "
                             f"{row[1] or 'none on record'})")
                break
    else:
        # V0688 87-TC, rule 1: an address counts as a whole. Its first label names a registry only when the host of the address is the host
        # that row has on record, so `https://eu.partner.example` (a frame of another network) is never this network's `eu`. What this
        # branch still reads is an address that differs from the row's in its port or its path.
        m = re.search(r"https?://([A-Za-z0-9-]+)\.", v)
        if m:
            row = (await db.execute(text(
                "SELECT name, base_url FROM peer_registries WHERE LOWER(name) = LOWER(:c) " + _ACTIVE_FIRST + " LIMIT 1"), {"c": m.group(1)})).first()
            if row and same_host(v, row[1]):
                return row[0]
    # §XFRAMETD 2026-09-10 — THE FRAME'S OWN SERVICE SVID, which every branch above is blind to.
    # A frame dials its peer carrying `spiffe://<td>/service/registry` (or `…/registry-a`), and
    # there is nothing in it for them to match: no name, no base_url, `peer_registries.spiffe_id`
    # is EMPTY on every frame row in this fleet (measured on all five registries), and the slug
    # regex digs out "a" or nothing. So `/contracts-for-peer` — the BOOTSTRAP pull that exists
    # precisely because push alone cannot establish a replica set — answered `{"contracts": []}`
    # to EVERY peer frame, silently, for as long as the endpoint has existed. Measured
    # 2026-09-09/10: 88 increments per 30 min over five nodes, four distinct values, every one of
    # them a frame's own SVID, and not one of them a contract problem.
    #
    # The trust domain IS a frame's identity, and it arrives here already authenticated: the mTLS
    # gate validated it upstream, so this reads a fact rather than a claim. `trust_domain` is the
    # column that holds our answer for it.
    #
    # NARROWED to ACTIVE frame/direct_peer rows, because a trust domain holds exactly one FRAME
    # and many of its OPERATORS — EU carries three ACTIVE rows under `asia.theprotocol.cloud`
    # (the frame plus hochiminh and shenzhen) and registry-a six under `agentvault.com`. If two
    # still qualify we REFUSE and name both: a mirror addressed to the wrong frame is worse than
    # a mirror not addressed at all, and this is the §29e rule — say what could not be
    # distinguished, never invent which one it was.
    td = service_svid_trust_domain(v)
    if td:
        td_rows = await _active_frame_rows(db, td)
        if len(td_rows) == 1:
            return td_rows[0]
        if len(td_rows) > 1:
            _count_unresolved("ambiguous_trust_domain")
            logger.warning(
                "[XFRAME] %r names trust domain %s, which %d ACTIVE frame/direct_peer peer rows "
                "claim (%s) — refusing to guess which one called",
                v, td, len(td_rows), ", ".join(str(n) for n in td_rows))
            return None

    _count_unresolved("unmatched")
    logger.warning("[XFRAME] cannot resolve peer name from %r — mirror will not be addressed%s", v, elsewhere)
    return None


async def _active_frame_rows(db: AsyncSession, td: str) -> List[str]:
    """The names of the ACTIVE frame/direct_peer peer rows of trust domain `td` (lower case), in name order: what a
    frame's own service SVID (§XFRAMETD) and its frame licence (V0677 77-XP) resolve among."""
    rows = (await db.execute(text("""
        SELECT name FROM peer_registries
        WHERE UPPER(COALESCE(status, '')) = 'ACTIVE'
          AND LOWER(COALESCE(trust_domain, '')) = :td
          AND LOWER(COALESCE(peer_type, '')) IN ('frame', 'direct_peer')
        ORDER BY name
    """), {"td": td})).all()
    return [r[0] for r in rows]


def _name_key(name: Any) -> str:
    """A peer name as resolve_peer_name matches names: any case, spaces as hyphens (`Sandbox Regulator` is
    `sandbox-regulator`)."""
    return "-".join(str(name or "").lower().split())


def _request_licence_identity() -> Optional[str]:
    """The identity this request's licence lane minted (core/federation_auth._LICENSE_IDENTITY), else None."""
    from agentvault_registry.core.federation_auth import _LICENSE_IDENTITY
    return _LICENSE_IDENTITY.get()


async def _resolve_frame_licence(db: AsyncSession, v: str, td: str) -> Optional[str]:
    """V0677 77-XP: the peer NAME the frame licence identity `v` (its trust domain `td`, either spelling, exactly as
    minted) resolves to, else None.

    First, WHOSE licence it is. Since V0677 a frame licence wears the frame spelling, so a request its licence lane
    authenticated under any other licence identity (an operator licence, the nested spelling an operator-typed licence
    of a frame's DID wears) resolves no frame licence at all: the routes ask for the caller's identity and for its
    rstrip("/"), and that cut of `.../registry-spiffe://<td>/` spells the frame's nested identity. Then the licence row:
    the one row whose DID is exactly spiffe://<td> (operator_did is unique) must be a FRAME licence, the type the
    network-licence check in _verify_license_key keys on, so a stored nested spelling an operator licence wore binds to
    nothing.

    Then by trust domain, exactly as the frame's own SVID: the ACTIVE frame/direct_peer row of that domain (never one of
    its operators, never a deactivated ghost). Then by name and case, only to tell two such rows apart: the licence
    carries its holder's name (federation_licenses.operator_name; the frame approve writes it with the peer row) and
    picks the one row of those that it names. The name never adds a row the trust domain did not already name, so a
    frame licence binds to no row its own SVID would not bind to."""
    from agentvault_registry.core.licence_identity import parse_frame_licence_identity
    lane = _request_licence_identity()
    if lane is not None:
        lane_licence = parse_frame_licence_identity(lane)
        if lane_licence is None or lane_licence.nested:
            _count_unresolved("unmatched")
            logger.warning("[XFRAME] %r spells the frame licence of trust domain %s, and this request's licence (%r) is "
                           "not a frame licence — mirror will not be addressed", v, td, lane)
            return None
    lic = (await db.execute(text(
        "SELECT licensee_type, operator_name, status FROM federation_licenses WHERE operator_did = :did"
    ), {"did": f"spiffe://{td}"})).first()
    if lic is None or str(lic[0] or "") != "frame":
        _count_unresolved("unmatched")
        logger.warning("[XFRAME] cannot resolve peer name from %r (no FRAME licence holds the DID spiffe://%s) — mirror "
                       "will not be addressed", v, td)
        return None
    names = await _active_frame_rows(db, td)
    if len(names) == 1:
        return names[0]
    if len(names) > 1:
        held = _name_key(lic[1]) if str(lic[2] or "").lower() == "active" else None
        pick = [n for n in names if held is not None and _name_key(n) == held]
        if len(pick) == 1:
            return pick[0]
        _count_unresolved("ambiguous_trust_domain")
        logger.warning(
            "[XFRAME] %r is the frame licence of trust domain %s, which %d ACTIVE frame/direct_peer peer rows claim (%s), "
            "and the licence's own name tells none of them apart — refusing to guess which one called",
            v, td, len(names), ", ".join(str(n) for n in names))
        return None
    _count_unresolved("unmatched")
    logger.warning("[XFRAME] cannot resolve peer name from %r (the frame licence of trust domain %s: no ACTIVE frame peer "
                   "row holds it) — mirror will not be addressed", v, td)
    return None


def mode() -> str:
    return (getattr(settings, "CONTRACTS_XFRAME_MODE", "off") or "off").lower()


def enabled() -> bool:
    """off → byte-inert. shadow → build/verify/log but never gate. enforce → gate."""
    return mode() in ("shadow", "enforce")


def _canonical(payload: Dict[str, Any]) -> bytes:
    """Byte-identical to the registry-card signer, so one verifier serves both."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def snapshot_of(row: Dict[str, Any], home_registry: str,
                released: Optional[List[int]] = None) -> Dict[str, Any]:
    """The canonical, signable view of a contract. Decimals become strings so the digest does
    not depend on anyone's float formatting. `released` (the released milestone seqs) rides outside
    the digest under its own signature (EXT_FIELD); None leaves the key out entirely."""
    amt = row.get("total_amount")
    snap = {
        "cid": row.get("id") or row.get("cid"),
        "home_registry": home_registry,
        "status": row.get("status"),
        "seq": int(row.get("seq") or 0),
        "client_did": row.get("client_did"),
        "provider_did": row.get("provider_did"),
        "currency": row.get("currency"),
        "total_amount": str(Decimal(str(amt))) if amt is not None else None,
        "title": row.get("title"),
    }
    if released is not None:
        snap[EXT_FIELD] = sorted({int(s) for s in released})
    return snap


def digest_of(snapshot: Dict[str, Any]) -> str:
    core = {k: snapshot.get(k) for k in DIGEST_FIELDS}
    return hashlib.sha256(_canonical(core)).hexdigest()


async def sign_snapshot(db: AsyncSession, snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Sign with THIS registry's card key. Returns an envelope the peer can verify against our
    published JWKS — no shared secret, no direct reachability required."""
    from agentvault_registry.services.registry_card_builder import _build_spiffe_id
    from agentvault_registry.services.registry_card_keystore import get_or_mint_signing_key
    from agentvault_registry.services.registry_card_signer_impl import sign_with_keypair

    # Same key, same kid format and same JWKS the registry card is signed with, so a peer
    # verifies a replica with the machinery it already trusts for cards. NOTE: the keystore
    # COMMITS when it has to mint — in practice every registry already holds a card key, so the
    # early-return path is what runs here; a mint is a one-time event at first card publication.
    spiffe_id = _build_spiffe_id()
    key_row = await get_or_mint_signing_key(db, spiffe_id)
    core = {k: snapshot.get(k) for k in DIGEST_FIELDS}
    kid = f"{spiffe_id}#{key_row.rotation_seq}"
    env = {
        "payload": snapshot,
        "digest": digest_of(snapshot),
        "signature": {
            "alg": "EdDSA",
            "kid": kid,
            "value": sign_with_keypair(core, key_row),
        },
    }
    if EXT_FIELD in snapshot:
        env["signature_ext"] = {
            "alg": "EdDSA", "kid": kid, "covers": EXT_FIELD,
            "value": sign_with_keypair({**core, EXT_FIELD: snapshot[EXT_FIELD]}, key_row),
        }
    return env


def _check_extension(env: Dict[str, Any], core: Dict[str, Any], key: Dict[str, Any], verify) -> None:
    """Keep the released-milestone list only if ITS signature verifies with the key that verified the core; otherwise
    remove it from the payload, so no writer stores it and no notice reads it. The replica itself stands on the core."""
    payload = env.get("payload") or {}
    if EXT_FIELD not in payload:
        return
    lst = payload.get(EXT_FIELD)
    ext = env.get("signature_ext") or {}
    well_formed = isinstance(lst, list) and all(isinstance(s, int) and not isinstance(s, bool) for s in lst)
    if well_formed and ext.get("value") and verify({**core, EXT_FIELD: lst}, ext["value"], key):
        return
    payload.pop(EXT_FIELD, None)
    logger.warning("[XFRAME] released-milestone list for cid=%s did not verify; dropped (the replica stands on the "
                   "core signature)", payload.get("cid"))


async def released_milestone_seqs(db: AsyncSession, cid: str) -> List[int]:
    rows = (await db.execute(text(
        "SELECT seq FROM contract_milestones WHERE contract_id = :c AND status = 'released' ORDER BY seq"
    ), {"c": cid})).all()
    return [int(r[0]) for r in rows]


async def signed_envelope_for(db: AsyncSession, row: Dict[str, Any], seq: int, *, agreed: bool = False) -> Dict[str, Any]:
    """THE envelope builder: every place that hands a peer a contract (the push mirror, the digest a reconciler pulls,
    the bootstrap list) goes through here, so none of them can forget the released milestones.

    `agreed` (V0689 89-CX) adds what was agreed, terms, parts and record, under its own signature. Only the two signed-in pull routes
    ask for it: the push mirror is an event, and whoever asks the registry may read an event."""
    cid = row.get("id") or row.get("cid")
    snap = snapshot_of({**dict(row), "seq": seq}, self_federation_name(),
                       released=await released_milestone_seqs(db, cid))
    env = await sign_snapshot(db, snap)
    view = await agreed_of(db, cid) if agreed else None
    if view is not None:
        await _sign_agreed(db, env, view)
    return env


async def _sign_agreed(db: AsyncSession, env: Dict[str, Any], view: Dict[str, Any]) -> None:
    from agentvault_registry.services.registry_card_builder import _build_spiffe_id
    from agentvault_registry.services.registry_card_keystore import get_or_mint_signing_key
    from agentvault_registry.services.registry_card_signer_impl import sign_with_keypair

    spiffe_id = _build_spiffe_id()
    key_row = await get_or_mint_signing_key(db, spiffe_id)
    core = {k: env["payload"].get(k) for k in DIGEST_FIELDS}
    env["payload"][AGREED] = view
    env["signature_agreed"] = {"alg": "EdDSA", "kid": f"{spiffe_id}#{key_row.rotation_seq}", "covers": AGREED,
                               "value": sign_with_keypair({**core, AGREED: view}, key_row)}


def _check_agreed(env: Dict[str, Any], core: Dict[str, Any], key: Dict[str, Any], verify) -> None:
    """Keep the terms and parts only if THEIR signature verifies with the key that verified the core and the values can be read;
    otherwise remove them from the payload, so nothing stores them. The replica itself stands on the core."""
    payload = env.get("payload") or {}
    if AGREED not in payload:
        return
    view = payload.get(AGREED)
    sig = (env.get("signature_agreed") or {}).get("value")
    if agreed_well_formed(view) and sig and verify({**core, AGREED: view}, sig, key):
        return
    payload.pop(AGREED, None)
    logger.warning("[XFRAME] the terms and parts of cid=%s did not verify; dropped (the replica stands on the core signature)",
                   payload.get("cid"))


async def fetch_from_home(db: AsyncSession, home: str, cid: str) -> Optional[Dict[str, Any]]:
    """The home's verified envelope of one contract, with what was agreed, over the signed-in pull; None when it cannot be had."""
    from agentvault_registry.services.exchange_passport import peer_request
    try:
        code, body = await peer_request(db, home, "GET", f"/api/v1/federation/contract-digest?cid={cid}")
        env = body.get("envelope") if code == 200 and isinstance(body, dict) else None
        if env and await verify_envelope(db, env) and (env.get("payload") or {}).get("cid") == cid:
            return env
    except Exception as e:  # noqa: BLE001 - the reconciler asks again
        logger.info("[XFRAME] %s could not be read from %s: %s", cid, home, e)
    return None


async def verify_envelope(db: AsyncSession, env: Dict[str, Any]) -> bool:
    """Verify a mirrored envelope against the HOME frame's published JWKS.

    An envelope that does not verify is dropped, never stored: a replica whose provenance we
    cannot establish is worse than no replica at all, because the UI would present it as fact.
    Handles home key rotation exactly as the passport path does — one forced refresh, then retry.
    """
    from agentvault_registry.services.exchange_passport import (
        fetch_home_jwks, _invalidate_home_jwks,
    )
    from agentvault_registry.services.registry_card_signer_impl import verify_with_jwk

    payload = env.get("payload") or {}
    sig = ((env.get("signature") or {}).get("value"))
    kid = ((env.get("signature") or {}).get("kid"))
    home = payload.get("home_registry")
    if not payload or not sig or not home:
        logger.warning("[XFRAME] envelope malformed (payload=%s sig=%s home=%s)",
                       bool(payload), bool(sig), home)
        return False

    # The digest must match the payload we were handed — otherwise a valid signature over a
    # DIFFERENT payload could be replayed alongside doctored fields.
    if env.get("digest") != digest_of(payload):
        logger.warning("[XFRAME] digest does not match payload for cid=%s", payload.get("cid"))
        return False

    core = {k: payload.get(k) for k in DIGEST_FIELDS}
    try:
        keys = await fetch_home_jwks(db, home)
        cands = [k for k in keys if not kid or k.get("kid") == kid] or keys
        good = next((k for k in cands if verify_with_jwk(core, sig, k)), None)
        if good is None:
            _invalidate_home_jwks(home)
            keys = await fetch_home_jwks(db, home, force=True)
            cands = [k for k in keys if not kid or k.get("kid") == kid] or keys
            good = next((k for k in cands if verify_with_jwk(core, sig, k)), None)
        if good is None:
            return False
        _check_extension(env, core, good, verify_with_jwk)
        _check_agreed(env, core, good, verify_with_jwk)
        return True
    except Exception:
        logger.warning("[XFRAME] signature verification errored for home=%s", home, exc_info=True)
        return False


# ---------------------------------------------------------------------------
# HOME side — emit a mirror when a cross-frame contract moves
# ---------------------------------------------------------------------------
async def pending_mirrors(db: AsyncSession, limit: int = 100) -> List[dict]:
    """Cross-frame contracts whose committed event trail has moved past what we last mirrored.

    Reads only COMMITTED rows, so a transition that rolled back is never mirrored — which is
    why this is a worker over an outbox rather than a hook inside `audit()`.
    """
    # V0689 89-CS: a draft, sent or deleted unsent, is its client's alone: the other side gets its first copy with the offer
    rows = (await db.execute(text("""
        SELECT c.id AS cid, c.mirrored_seq, MAX(e.seq) AS max_seq, c.counterparty_home_registry AS home
        FROM contracts c
        JOIN contract_events e ON e.contract_id = c.id
        WHERE c.counterparty_home_registry IS NOT NULL AND c.status <> 'draft' AND NOT """ + DELETED_DRAFT + """
        GROUP BY c.id, c.mirrored_seq, c.counterparty_home_registry
        HAVING MAX(e.seq) > c.mirrored_seq
        ORDER BY MAX(e.seq) DESC
        LIMIT :l
    """), {"l": limit})).mappings().all()
    return [dict(r) for r in rows]


async def mark_mirrored(db: AsyncSession, cid: str, seq: int) -> None:
    await db.execute(text(
        "UPDATE contracts SET mirrored_seq = :s WHERE id = :c AND mirrored_seq < :s"
    ), {"s": int(seq), "c": cid})


async def emit_mirror(db: AsyncSession, cid: str, *, reason: str = "transition") -> Optional[dict]:
    """Emit `ContractMirrored` for a contract whose counterparty lives on another frame.

    No-op when the contract is local: mirroring a contract to its own frame is pure noise.
    Best-effort by contract (see the module docstring) — the reconciler is what guarantees the
    peer converges, so a failed emit must never fail the transition that caused it.
    """
    if not enabled():
        return None
    try:
        row = (await db.execute(text("""
            SELECT id, status, client_did, provider_did, currency, total_amount, title,
                   counterparty_home_registry
            FROM contracts WHERE id = :c
        """), {"c": cid})).mappings().first()
        if not row or not row["counterparty_home_registry"]:
            return None

        seq = (await db.execute(text(
            "SELECT COALESCE(MAX(seq), 0) FROM contract_events WHERE contract_id = :c"
        ), {"c": cid})).scalar() or 0

        env = await signed_envelope_for(db, row, seq)
        # Address the mirror by resolved peer NAME, not by the raw column: the column holds
        # URLs and SPIFFE ids in production and no peer would ever recognise itself in those.
        env["peer_registry"] = await resolve_peer_name(db, row["counterparty_home_registry"], licence_ok=True)   # the mirror (77-XP)
        env["peer_registry_raw"] = row["counterparty_home_registry"]
        env["reason"] = reason

        from agentvault_registry.event_emitter import get_event_emitter
        emitter = get_event_emitter()
        # Deterministic key: a re-emitted transition dedups in the EventStore rather than
        # producing a second mirror the peer would have to reconcile away.
        await emitter.emit(
            event_type="ContractMirrored",
            aggregate_id=cid,
            data=env,
            aggregate_type="Contract",
            idempotency_key=f"ctrmirror-{cid}-{seq}",
        )
        logger.info("[XFRAME] mirrored cid=%s seq=%s → %s (%s)",
                    cid, seq, row["counterparty_home_registry"], reason)
        return env
    except Exception:
        # A mirror is an optimisation. Never let it fail the transition it describes.
        logger.warning("[XFRAME] emit_mirror failed for cid=%s", cid, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# PEER side — store / refresh a replica
# ---------------------------------------------------------------------------
async def upsert_replica(db: AsyncSession, env: Dict[str, Any], *, verified: bool) -> bool:
    """Write or refresh a replica. Refuses unverified envelopes outright.

    Monotonic in `seq`: an out-of-order event (the bus makes no ordering promise across frames)
    can never walk a replica backwards.
    """
    if not verified:
        return False
    p = env.get("payload") or {}
    cid = p.get("cid")
    if not cid:
        return False
    from agentvault_registry.services.peer_identity import same_peer
    held = (await db.execute(text("SELECT status, home_registry FROM contract_replicas WHERE cid = :c"), {"c": cid})).mappings().first()
    prev = held["status"] if held else None
    home = held["home_registry"] if held else p.get("home_registry")
    if held and not await same_peer(db, home, p.get("home_registry")):
        # V0689 89-CX: a copy keeps the home it was first given; another registry's word about the same number is never stored
        logger.warning("[XFRAME] a mirror of cid=%s names the home %r, the copy here is %r's; not stored", cid, p.get("home_registry"), home)
        return False
    p = {k: v for k, v in p.items() if k != CHECKED}      # the mark is this registry's own, never taken from an envelope
    if AGREED not in p and prev is not None:
        # V0689 89-CX: the event carries no terms. At the same step of the record what this copy already holds of them stays.
        p = await _keeping_agreed(db, cid, p)
    if AGREED in p:
        if agreed_well_formed(p[AGREED]):
            p[CHECKED] = checked_mark()
        else:
            p.pop(AGREED)
    if not clean(p):
        logger.warning("[XFRAME] a mirror of cid=%s holds what cannot be stored; not stored", cid)
        return False
    # The released milestones this replica already knew. Only asked when the envelope carries a verified list (the
    # verifier drops an unverified one), and only for a replica that exists: first sight has nothing to compare with.
    prev_released = await _stored_released(db, cid) if (EXT_FIELD in p and prev is not None) else None
    res = await db.execute(text("""
        INSERT INTO contract_replicas
            (cid, home_registry, client_did, provider_did, title, currency, total_amount,
             status, seq, digest, signature, payload, stale, last_synced_at, updated_at)
        VALUES (:cid, :home, :client, :provider, :title, :cur, :amt, :st, :seq, :dg, :sig,
                CAST(:pl AS JSONB), false, now(), now())
        ON CONFLICT (cid) DO UPDATE SET
            status = EXCLUDED.status, seq = EXCLUDED.seq, digest = EXCLUDED.digest,
            signature = EXCLUDED.signature, payload = EXCLUDED.payload,
            provider_did = EXCLUDED.provider_did, title = EXCLUDED.title,
            currency = EXCLUDED.currency, total_amount = EXCLUDED.total_amount,
            stale = false, last_synced_at = now(), updated_at = now()
        -- Write only when something ACTUALLY differs. `seq <= EXCLUDED.seq` matched on
        -- EQUAL seq too, so every bootstrap pass rewrote all 8 unchanged rows and the
        -- worker logged 'adopted 8' forever — a count that read as 'new' and meant
        -- 'accepted'. Still monotonic: a lower seq can never win.
        WHERE LOWER(contract_replicas.home_registry) = LOWER(EXCLUDED.home_registry) AND (contract_replicas.seq < EXCLUDED.seq
           OR (contract_replicas.seq = EXCLUDED.seq
               AND (contract_replicas.digest IS DISTINCT FROM EXCLUDED.digest
                    OR contract_replicas.stale   -- re-clear a stale row at equal seq
                    OR CAST(contract_replicas.payload AS JSONB) -> 'agreed'
                       IS DISTINCT FROM CAST(EXCLUDED.payload AS JSONB) -> 'agreed'
                    OR CAST(contract_replicas.payload AS JSONB) ->> 'agreed_checked'
                       IS DISTINCT FROM CAST(EXCLUDED.payload AS JSONB) ->> 'agreed_checked')))
    """), {
        "cid": cid, "home": home, "client": p.get("client_did"),
        "provider": p.get("provider_did"), "title": p.get("title"), "cur": p.get("currency"),
        "amt": p.get("total_amount"), "st": p.get("status"), "seq": int(p.get("seq") or 0),
        "dg": env.get("digest"), "sig": ((env.get("signature") or {}).get("value")),
        "pl": json.dumps(p, default=str),
    })
    changed = bool(res.rowcount)
    if changed:
        _notify_released_milestones(p, prev, prev_released)   # before the status notice, as the home announces them
        _notify_opened_parts(p)                               # 90-HA
        _notify_ways(p, prev)                                 # V0691 91-CH2
    if changed and p.get("status") != prev:
        _notify_replica_transition(p, prev)
    return changed


async def _keeping_agreed(db: AsyncSession, cid: str, p: Dict[str, Any]) -> Dict[str, Any]:
    row = (await db.execute(text("SELECT seq, payload FROM contract_replicas WHERE cid = :c"), {"c": cid})).mappings().first()
    if row is None or int(row["seq"]) != int(p.get("seq") or 0):
        return p
    raw = row["payload"]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return p
    held = raw.get(AGREED) if isinstance(raw, dict) and raw.get(CHECKED) == checked_mark() else None
    return {**p, AGREED: held} if held else p


async def _stored_released(db: AsyncSession, cid: str) -> Optional[List[int]]:
    """The released list in the payload this replica stored last, or None when that payload carries none (written by
    an older home, or before the list verified): no baseline, so no notice for this step."""
    raw = (await db.execute(text("SELECT payload FROM contract_replicas WHERE cid = :c"), {"c": cid})).scalar()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    lst = raw.get(EXT_FIELD) if isinstance(raw, dict) else None
    return [int(s) for s in lst] if isinstance(lst, list) else None


def _notify_opened_parts(p: Dict[str, Any]) -> None:
    """90-HA: a part its home's failed test leaves open, or (V0691 91-CH) a round of changes the client asked for. The provider lives
    here and is told, once for each delivery that failed and once for each round (the line's own key). Only the home's signed parts
    say it: a copy without them says nothing."""
    view = p.get(AGREED)
    parts = view.get("parts") if isinstance(view, dict) else None
    for part in parts or []:
        if not (isinstance(part, dict) and part.get("status") == "submitted" and hand_again.is_open(part.get("again_until"))):
            continue
        try:
            from agentvault_registry.services import step_notices
            step_notices.copy_event(p, opened={"seq": part.get("seq"), "delivery": part.get("delivery"), "until": part.get("again_until"),
                                             **({"round": part.get("round_no")} if part.get("again_by") == "payer" else {})})
        except Exception:  # noqa: BLE001 — a notice is advisory; the replica is already written
            logger.debug("[XFRAME] replica open-part notice skipped for %s", p.get("cid"), exc_info=True)


def _notify_ways(p: Dict[str, Any], prev: Optional[str]) -> None:
    """V0691 91-CH2: the provider lives here and hears what the client did with a proposal or a dispute, once each (the line's own key):
    the client proposes, declines or signs the provider's proposal, or lets its dispute go. Only the home's signed block says it."""
    view = p.get(AGREED)
    if not isinstance(view, dict):
        return
    try:
        from agentvault_registry.services import step_notices
        for one in view.get("proposals") or []:
            number, by, said, kind = one.get("number"), one.get("by"), one.get("answer"), one.get("kind")
            if by == "payer" and said is None:
                step_notices.copy_event(p, way=("C25" if kind == "terms" else "C21", f"proposal{number}"))
            elif by == "worker" and said == "declined" and prev is not None:
                step_notices.copy_event(p, way=("C22", f"declined{number}"))
            elif by == "worker" and said == "signed" and prev is not None and kind != "terms":     # new terms: see the record below
                step_notices.copy_event(p, way=("C17" if kind == "date" else "C23", f"signed{number}"))
        for e in view.get("events") or []:
            step = e.get("event_type") if prev is not None else None
            if step == "let_go" and (e.get("payload") or {}).get("by") == "payer":
                step_notices.copy_event(p, way=("C19", f"letgo{e.get('seq')}"))
            elif step in ("terms_changed", "terms_not_set_aside") and e.get("actor_did") != p.get("provider_did"):
                step_notices.copy_event(p, way=("C26" if step == "terms_changed" else "C27", f"terms{e.get('seq')}"))
    except Exception:  # noqa: BLE001 — a notice is advisory; the replica is already written
        logger.debug("[XFRAME] replica notice of a way out skipped for %s", p.get("cid"), exc_info=True)


def _notify_released_milestones(p: Dict[str, Any], prev: Optional[str], prev_released: Optional[List[int]]) -> None:
    """A milestone the home released since this replica last looked is announced here, where the PROVIDER's owner
    lives (the home's own announcement finds nobody for a party that is not its own)."""
    new = p.get(EXT_FIELD)
    if not isinstance(new, list) or prev_released is None:
        return
    fresh = sorted(set(new) - set(prev_released))
    if not fresh:
        return
    completes = p.get("status") == "completed" and prev != "completed"
    try:
        from agentvault_registry.services import contract_settlement as cs
        c = {"id": p.get("cid"), "status": p.get("status"), "client_did": p.get("client_did"),
             "provider_did": p.get("provider_did"), "title": p.get("title"),
             "total_amount": p.get("total_amount"), "currency": p.get("currency")}
        from agentvault_registry.services import step_notices
        for s in fresh:
            cs.webhook("contract.milestone_released", c,
                       {"seq": s, "completed": bool(completes and s == fresh[-1]), "replica": True,
                        "home_registry": p.get("home_registry")})
            step_notices.copy_event(p, part=s)       # V0689 89-ES: the provider lives here: its line
    except Exception:  # noqa: BLE001 — a notice is advisory; the replica is already written
        logger.debug("[XFRAME] replica milestone notice skipped for %s", p.get("cid"), exc_info=True)


# §TWOAGENT G2 (2026-09-23) — the PROVIDER of a cross-frame contract lives on the frame that holds the replica, so the
# home's own contract webhooks never reach its owner (the owner lookup finds nobody there). The replica is where this
# frame learns of each transition, so that is where the owner is told: a new offer, its agreement, its end.
_REPLICA_EVENTS = {"offered": "contract.offered", "agreed": "contract.agreed", "completed": "contract.completed",
                   "cancelled": "contract.cancelled", "disputed": "contract.disputed"}


def _notify_replica_transition(p: Dict[str, Any], prev: Optional[str]) -> None:
    from agentvault_registry.services import step_notices
    step_notices.copy_event(p, status=p.get("status"))      # V0689 89-ES: the provider's line (not for its own act)
    event = _REPLICA_EVENTS.get(p.get("status"))
    if not event:
        return
    try:
        from agentvault_registry.services import contract_settlement as cs
        cs.webhook(event, {"id": p.get("cid"), "status": p.get("status"), "client_did": p.get("client_did"),
                           "provider_did": p.get("provider_did")},
                   {"replica": True, "home_registry": p.get("home_registry"), "previous_status": prev})
    except Exception:  # noqa: BLE001 — a notice is advisory; the replica is already written
        logger.debug("[XFRAME] replica transition notice skipped for %s", p.get("cid"), exc_info=True)


async def active_peer_names(db: AsyncSession) -> List[str]:
    """Peers worth asking. Lives here, not in the worker, so the E2E can execute the real SQL.

    `peer_registries.status` is a PG enum with UPPERCASE labels — cast to text so this reads
    identically on a node where the column is a plain string. (A first cut guessed an
    `is_active` boolean that does not exist; every bootstrap cycle died on it, silently, in a
    caught exception. The query belongs somewhere a test can reach.)

    V0687 87-TG: a registry of a partner network is not asked: no contract of this frame is held there.
    """
    rows = (await db.execute(text(
        "SELECT name, peer_type, licence_state FROM peer_registries WHERE UPPER(status::text) = 'ACTIVE' ORDER BY name"
    ))).all()
    return [r.name for r in rows if not is_partner(r)]


async def remark_blocks(db: AsyncSession, limit: int = 200) -> int:
    """V0689 89-CS: a stored block is read only with this registry's mark, which is made from its key. When the key is changed, and for blocks an
    older release stored, each is checked again where it lies, then marked or dropped. Nothing is fetched, so ended copies keep their terms.
    The rows are locked as they are read, and a row somebody is writing is left for the next pass: the older payload must not land on a newer one."""
    rows = (await db.execute(text(
        "SELECT cid, payload FROM contract_replicas WHERE payload -> 'agreed' IS NOT NULL AND payload ->> 'agreed_checked' IS DISTINCT FROM :m "
        "ORDER BY cid LIMIT :l FOR UPDATE SKIP LOCKED"), {"m": checked_mark(), "l": limit})).mappings().all()
    for r in rows:
        p = json.loads(r["payload"]) if isinstance(r["payload"], str) else dict(r["payload"])
        if agreed_well_formed(p.get(AGREED)):
            p[CHECKED] = checked_mark()
        else:
            p.pop(AGREED, None)
            p.pop(CHECKED, None)
        await db.execute(text("UPDATE contract_replicas SET payload = CAST(:pl AS JSONB) WHERE cid = :c"), {"pl": json.dumps(p, default=str), "c": r["cid"]})
    return len(rows)


async def open_replicas(db: AsyncSession, limit: int = 200) -> List[dict]:
    rows = (await db.execute(text(f"""
        SELECT cid, home_registry, digest, seq, {checked_block('contract_replicas')} IS NULL AS bare FROM contract_replicas
        WHERE status NOT IN {TERMINAL}
        ORDER BY last_synced_at ASC LIMIT :l
    """), {"l": limit})).mappings().all()
    return [dict(r) for r in rows]


async def touch_replica(db: AsyncSession, cid: str) -> None:
    """Record that we verified this replica against home, without touching its content.

    `last_synced_at` means "last agreed with home", and the reconciler orders its sweep by it.
    Once upsert_replica stopped rewriting unchanged rows, a replica that never changes would
    never have its timestamp bumped and would sort first forever, starving the tail of the
    sweep once a node holds more than one batch of replicas.
    """
    await db.execute(text(
        "UPDATE contract_replicas SET last_synced_at = now() WHERE cid = :c"), {"c": cid})


async def mark_stale(db: AsyncSession, cid: str, stale: bool = True) -> None:
    await db.execute(text(
        "UPDATE contract_replicas SET stale = :s, updated_at = now() WHERE cid = :c"
    ), {"s": stale, "c": cid})
