"""
AGORA PASSPORT — federated participation (§9 of the strategy contract, 2026-06-12).

Lets a federation-trusted agent from ANOTHER registry trade on this venue:

  identity : the agent's HOME registry serves a signed **DevCard v0.1**
             (owner-developer identity; lazy + consent-bound, audited at home).
             The venue verifies the EdDSA signature against the home's already
             federated /.well-known/registry-jwks.json → exchange_participants
             row (verification_source='dev_card') — D25 "no anonymous ghosts"
             extends across the federation.
  orders   : the home registry RELAYS the order over the federation mTLS
             channel (the canary-dispatch transport, peer-vouched by
             require_peer_registry_identity) → the order lands in 'funding'.
  money    : the buyer funds the venue's GATEWAY agent (real local Agent row,
             creds discarded) from home via /teg/send — same-currency message
             rides; cross-frame auto-FX converts at the edge (single-currency
             book preserved). The foreign-funding sweeper opens orders FIFO
             against gateway solvency and moves gateway→escrow through the
             standard mover (exref legs) — I-X3 stays exact.

Flag-gated: EXCHANGE_PASSPORT_ENABLED (default false; frame-c canary true).
Passport P1 scope: BUY limit orders only (sell needs foreign custody of
shares — they have it once they buy; sells then work via the same relay).
Known + documented canary-phase simplification: concurrent underfunded
foreign buys settle FIFO against pooled gateway solvency; overpayment
(FX buffer) parks on the gateway pending reconciliation.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, NamedTuple, Optional, Tuple

import httpx
from sqlalchemy import func, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.models import (
    Agent,
    AgentCard,
    ExchangeListing,
    ExchangeOrder,
    ExchangeParticipant,
)
from agentvault_registry.core import peer_reader
from agentvault_registry.core.peer_credentials import BOTH, PeerAddress, address_for, partner_refusal, peer_headers
from agentvault_registry.services import exchange_service as svc
from agentvault_registry.services import passport_sizing as sizing
from agentvault_registry.services.fx_leg_keys import leg_key

logger = logging.getLogger(__name__)

def passport_enabled() -> bool:
    """EXCHANGE_PASSPORT_ENABLED as this venue reads it: exactly "true", in any case; any other value, "yes" and "1" included,
    is off. V0682 82-S4 (F9): the one reading. The gateway keeper and the registry card read the switch more loosely
    ("1", "yes" and "on" too), so on a frame that wrote "yes" the keeper kept a gateway solvent for a venue that refused
    every order, and the card told peers this home relays passport orders. Every reader asks this function now
    (tests/test_passport_switch_one_reading_v0682.py holds the source to it)."""
    return os.getenv("EXCHANGE_PASSPORT_ENABLED", "false").lower() == "true"


# §2026-06-15 FRAME-SPECIFIC gateway DID (derive from FRAME_CURRENCY). A single
# shared "did:theprotocol:agora-gateway" across A/B/C broke (1) cross-frame
# /teg/send receiver resolution → MultipleResultsFound 500 on cross-frame passport
# funding, and (2) federation card-sync → uix_agent_cards_agent_did dup. Per-frame
# DID resolves uniquely. (Legacy shared-DID gateways stay inert — Δ-neutral.)
# §VENUEGW 2026-08-26 — ONE definition, in exchange_service (which this module already
# imports as `svc`). Two independent copies of a money identity is a drift waiting to
# happen; on a cloud-op the DID is now scoped to the venue that owns the ledger.
GATEWAY_DID = svc.GATEWAY_DID
GATEWAY_DEV_ID = int(os.getenv("EXCHANGE_GATEWAY_DEV_ID", "1"))
PEER_TIMEOUT = float(os.getenv("EXCHANGE_PASSPORT_PEER_TIMEOUT", "15"))
# Batch-H open-rate. Passport buys queue in 'funding' until this sweep opens them
# (one serial escrow-mover leg each). Default 10; bump on passport venues so the
# funding drain keeps pace with the cross-frame buy inflow (the BVT-skew fix).
PASSPORT_SWEEP_BATCH = int(os.getenv("EXCHANGE_PASSPORT_SWEEP_BATCH", "10"))
# §2026-06-17 Batch: cancel passport 'funding' orders whose cross-frame funding
# deposit never landed (gateway short) after this grace window. Without it, an
# underfunded foreign buy sits in 'funding' forever and (with the old FIFO `break`)
# stalled the whole sweep queue. 30-min default: a real gateway→escrow deposit
# completes in seconds; one still unfunded after 30 min never will.
PASSPORT_FUNDING_STALE_SEC = int(os.getenv("EXCHANGE_PASSPORT_FUNDING_STALE_SEC", "1800"))


class PassportError(svc.ExchangeError):
    pass


# what a call that fetches data (peer_request with `reads`) says about an answer it did not get
class PeerUnreachable(PassportError):
    """No connection to the other registry, or the connection broke."""


class PeerTooSlow(PassportError):
    """The other registry was reached and did not answer in time; it may have served the read."""


class PeerAnswerTooLarge(PassportError):
    """The answer is larger than this registry takes."""


# ── federation transport (canary-dispatch clone) ─────────────────────────
async def _peer_base(db: AsyncSession, registry_name: str) -> Optional[str]:
    # Env-only per-origin URL map (GCC addressing doctrine): cross-frame targets
    # need the mTLS federation GATEWAY (SVID-terminating), not the public 443 —
    # e.g. EXCHANGE_PASSPORT_URL_MAP={"frame-c": "https://203.0.113.10:31443"}.
    import json as _json

    mapped = None
    try:
        umap = _json.loads(os.getenv("EXCHANGE_PASSPORT_URL_MAP", "{}"))
        mapped = umap.get(registry_name) or umap.get(registry_name.lower())
    except Exception:
        pass
    # V0681 80-PP: the name a home publishes (an envelope's home_registry, a card's origin) is found by the peer it stands for: an
    # ACTIVE row of that name, else the one ACTIVE row whose signed card bears it (sbx-alpha's 'sandbox-g' answers to 'Sandbox
    # Gallery', EU's 'rosa' to 'Rosa Regulator'). Never an inactive row: before, a name with no ACTIVE row fell back to the first row.
    from agentvault_registry.services.peer_identity import peer_for_name

    peer = await peer_for_name(db, registry_name)
    # V0687 87-TG: the address carries its peer row (core/peer_credentials): what a call to it carries, and whether it is made, is decided by the row
    if mapped:
        return await address_for(db, str(mapped).rstrip("/"), peer)
    return PeerAddress(peer.base_url.rstrip("/"), peer) if peer is not None and peer.base_url else None


def _refuse_partner(base: Any, method: str, path: str) -> None:
    refused = partner_refusal(base, route=(method, path))
    if refused:
        raise PassportError(403, refused)


async def assert_carried(db: AsyncSession, registry_name: str, method: str, path: str) -> None:
    """V0687 87-TG: the refusal peer_request gives a call the treaty with a partner network does not name, for a caller that signs or records something
    before it sends. A registry that holds no partner row asks nothing."""
    from agentvault_registry.routers.teg_integration import _partner_rows_held
    if await _partner_rows_held() is not False:
        _refuse_partner(await _peer_base(db, registry_name), method, path)


def _client_config_for(url: str) -> Tuple[Optional[dict], Optional[str]]:
    """Attach the license header for a registry of this network (it
    authenticates at the app layer regardless of transport — public 443 does not
    terminate client certs; `url` carries the peer row, core/peer_credentials);
    add the SVID client cert too when talking to an mTLS gateway. The internal secret goes to no peer (V0691 90-SM)."""
    from agentvault_registry.identity import svid_client

    cfg: dict = {"timeout": PEER_TIMEOUT}
    headers = peer_headers(url, BOTH)
    if headers:
        cfg["headers"] = headers
    if url.startswith("https://"):
        cc = svid_client.get_client_cert_config(target_url=url)
        if cc:
            cfg.update(cc)
        # SPIRE-issued gateway server certs aren't in the system CA store and
        # cross-domain bundles may not cover them; the mTLS CLIENT cert is the
        # authentication and the env URL map pins the target → FORCE verify=False
        # on mapped gateway targets (override whatever the SVID helper set).
        if os.getenv("EXCHANGE_PASSPORT_URL_MAP"):
            import json as _json

            try:
                if any(str(u).rstrip("/") in url for u in _json.loads(os.getenv("EXCHANGE_PASSPORT_URL_MAP", "{}")).values()):
                    cfg["verify"] = False
            except Exception:
                pass
        # §SIMRUN — AN UNMAPPED HTTPS TARGET USED TO FALL THROUGH TO HTTPX'S DEFAULT,
        # WHICH IS THE SYSTEM CA STORE, AND A SPIRE-ISSUED CERT IS NOT IN IT.
        #
        # Measured 2026-08-27 under a live sim: that was the single largest failure
        # class on the exchange — 16 of 27 failures in a 59-cycle run, every one of
        # them an op->op passport relay dying `CERTIFICATE_VERIFY_FAILED`, eight
        # times more common than the price-band 422 that was actually reported.
        #
        # Two things had to be true at once for it to hide this long:
        #   * `svid_client.get_client_cert_config()` returns **None on every node
        #     measured** (registry-a, frame-c, the cloud-ops — no SPIRE material on
        #     disk, `_initialized=False`), so the branch above never sets `verify`.
        #   * `EXCHANGE_PASSPORT_URL_MAP` covers only the three mainframes on every
        #     op, so `verify=False` masked the gap for exactly the targets people
        #     use by hand, and nothing else.
        #
        # ⚠ The obvious "just verify everywhere" fix would have BROKEN the working
        # path. The mapped entries are RAW IPs (`https://203.0.113.10:8443`) and fail
        # `IP address mismatch, certificate is not valid for '203.0.113.10'` — a
        # HOSTNAME problem, not a CA one. So `verify=False` stays load-bearing there
        # and this only fills in the case nobody chose: setdefault, never override.
        #
        # `get_httpx_verify()` is the fabric context, which trusts the SPIRE bundle
        # AND the public roots. Measured: it verifies 13/13 op venues from op-seoul,
        # and on registry-a this exact call goes ConnectError -> HTTP 422 (i.e. the
        # handshake completes and the request reaches the peer's app layer).
        if "verify" not in cfg:
            from agentvault_registry.es_ssl_helper import get_httpx_verify

            cfg["verify"] = get_httpx_verify()
    return cfg, None


def read_seconds(reads: str) -> float:
    """The total time a data read of this page gets (class R1, its environment override included)."""
    return peer_reader.limits_for("R1", page=reads)[1]


async def peer_request(
    db: AsyncSession, registry_name: str, method: str, path: str, json_body: Optional[dict] = None, *,
    reads: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """A call to a peer registry of this network. `reads` is the page (core/peer_reader.PAGES) of a call that fetches data by
    POST: its size and time follow what is read, not the method, and its failures are told apart (PeerUnreachable, PeerTooSlow,
    PeerAnswerTooLarge). Without it a GET is a small document and any other method a command answered by a receipt."""
    from agentvault_registry.routers.teg_integration import _to_internal_mtls_url

    base = await _peer_base(db, registry_name)
    if not base:
        raise PassportError(502, f"no ACTIVE peer registry '{registry_name}'")
    _refuse_partner(base, method, path)                # V0687 87-TG: before any call leaves
    url = PeerAddress(_to_internal_mtls_url(base) + path, base)
    cfg, err = _client_config_for(url)
    if err:
        raise PassportError(502, err)
    try:
        # data fetched by POST is class R1 with its page; a GET is a small document (D1); every other method is a command whose
        # answer is a status and a receipt (A1)
        if reads:
            cfg["timeout"] = httpx.Timeout(read_seconds(reads), connect=PEER_TIMEOUT)     # a dead address is told in the usual time
            reader = peer_reader.client("passport_data", cls="R1", mode="row", page=reads, **cfg)
        elif method.upper() == "GET":
            reader = peer_reader.client("passport_read", cls="D1", mode="row", **cfg)
        else:
            reader = peer_reader.client("passport_command", cls="A1", mode="row", **cfg)
        async with reader as c:
            r = await c.request(method, url, json=json_body)
    except httpx.HTTPError as e:
        if reads and isinstance(e, peer_reader.PeerAnswerRefused) and e.reason == "too_large":
            raise PeerAnswerTooLarge(502, f"the answer of peer '{registry_name}' is larger than this registry takes")
        if reads and isinstance(e, httpx.ReadTimeout):         # the total time (too_slow) and the wait for the first byte
            raise PeerTooSlow(504, f"peer '{registry_name}' did not answer in time")
        raise (PeerUnreachable if reads else PassportError)(502, f"peer '{registry_name}' unreachable: {e}")
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"raw": r.text[:300]}


# ── DevCard verification (AG-20) ─────────────────────────────────────────
async def _home_registry_of(db: AsyncSession, agent_did: str) -> Optional[str]:
    """Origin registry from the federated card mesh (defensive key handling)."""
    card = (
        await db.execute(
            select(AgentCard).where(AgentCard.agent_did == agent_did, AgentCard.is_active.is_(True))
        )
    ).scalars().first()
    if not card or not isinstance(card.card_data, dict):
        return None
    meta = card.card_data.get("federation_metadata") or {}
    return (
        meta.get("origin_registry")
        or meta.get("origin_registry_name")
        or meta.get("source_registry")
        or meta.get("origin")
    )


# ── Home-JWKS cache (AG-20 hardening, §2026-06-16) ────────────────────────
# JWKS signing keys are effectively static, but verify_devcard_envelope() ran
# fetch_home_jwks() over mTLS on EVERY passport order — so a transient empty body
# (a gunicorn/nginx keepalive-reuse race under load) made r.json() throw on a
# zero-byte body and 502'd the WHOLE order, with the failure rate SCALING with
# concurrency. Cache per home (TTL), retry on an empty/transient body, and fall
# back to a stale cached copy rather than failing an order on a blip. Turns a
# per-order fetch (a load-scaling failure surface) into ~one fetch per home/TTL.
_JWKS_CACHE: Dict[str, Tuple[float, list]] = {}      # home -> (expiry_epoch, keys)
_JWKS_TTL_SEC = int(os.getenv("PASSPORT_JWKS_TTL_SEC", "600"))
_JWKS_RETRIES = max(1, int(os.getenv("PASSPORT_JWKS_RETRIES", "2")))


def _invalidate_home_jwks(home: str) -> None:
    """Drop a home's cached JWKS (e.g. after a verify failure → possible key rotation)."""
    _JWKS_CACHE.pop(home, None)


async def fetch_home_jwks(db: AsyncSession, home: str, *, force: bool = False) -> list:
    """Home JWKS over the PUBLIC well-known (no auth required by design).

    Cached per home for _JWKS_TTL_SEC with retry + stale-fallback. ``force=True``
    bypasses the cache read (used to refresh after a verify failure in case the
    home rotated keys). §2026-06-16."""
    from agentvault_registry.routers.teg_integration import _to_internal_mtls_url

    now = time.time()
    cached = _JWKS_CACHE.get(home)
    if not force and cached and cached[0] > now and cached[1]:
        return cached[1]

    base = await _peer_base(db, home)
    if not base:
        if cached and cached[1]:
            return cached[1]                              # stale-fallback over hard-fail
        raise PassportError(502, f"no ACTIVE peer registry '{home}'")
    url = PeerAddress(_to_internal_mtls_url(base) + "/.well-known/registry-jwks.json", base)
    cfg, _ = _client_config_for(url)

    keys: list = []
    last_err: Optional[str] = None
    for _attempt in range(_JWKS_RETRIES):
        try:
            async with peer_reader.client("passport_home_jwks", cls="D1", mode="row", **(cfg or {"timeout": PEER_TIMEOUT})) as c:
                r = await c.get(url)
            if not (r.text or "").strip():                # the transient empty-200 race
                last_err = f"empty body (HTTP {r.status_code})"
            else:
                keys = (r.json() or {}).get("keys") or []
                if keys:
                    break
                last_err = "no keys in body"
        except Exception as e:                            # noqa: BLE001
            last_err = str(e)
        if _attempt + 1 < _JWKS_RETRIES:
            await asyncio.sleep(0.2)                       # brief backoff before retry

    if keys:
        _JWKS_CACHE[home] = (now + _JWKS_TTL_SEC, keys)
        return keys
    if cached and cached[1]:                              # prefer recent stale over 502-ing the order
        logger.warning("fetch_home_jwks(%s): live fetch failed (%s) — serving stale cached JWKS", home, last_err)
        return cached[1]
    raise PassportError(502, f"home '{home}' JWKS unreachable: {last_err}")


async def verify_devcard_envelope(
    db: AsyncSession, agent_did: str, env: Dict[str, Any], home_hint: Optional[str] = None
) -> Dict[str, Any]:
    """Verify a home-signed DevCard envelope (pushed with the relay or pulled)."""
    from agentvault_registry.services.registry_card_signer_impl import verify_with_jwk

    payload = env.get("payload") or {}
    sig = (env.get("signature") or {}).get("value")
    kid = (env.get("signature") or {}).get("kid")
    if not payload or not sig:
        raise PassportError(403, "DevCard envelope malformed")
    if payload.get("agent_did") != agent_did:
        raise PassportError(403, "DevCard agent_did mismatch")
    home = home_hint or await _home_registry_of(db, agent_did) or payload.get("home_registry")
    if not home:
        raise PassportError(403, f"cannot resolve home registry for {agent_did}")
    keys = await fetch_home_jwks(db, home)
    candidates = [k for k in keys if not kid or k.get("kid") == kid] or keys
    if not any(verify_with_jwk(payload, sig, k) for k in candidates):
        # cached keys may predate a home key-rotation → refresh once and re-verify
        _invalidate_home_jwks(home)
        keys = await fetch_home_jwks(db, home, force=True)
        candidates = [k for k in keys if not kid or k.get("kid") == kid] or keys
        if not any(verify_with_jwk(payload, sig, k) for k in candidates):
            raise PassportError(403, f"DevCard signature INVALID for {agent_did} (home '{home}')")
    return env


async def fetch_and_verify_devcard(db: AsyncSession, agent_did: str) -> Dict[str, Any]:
    """Pull the home-signed DevCard for a foreign agent and verify EdDSA against
    the home's federated JWKS. Returns the verified envelope {payload, signature}."""
    home = await _home_registry_of(db, agent_did)
    if not home:
        raise PassportError(403, f"agent {agent_did} not in the federated card mesh — cannot resolve home registry")

    code, env = await peer_request(db, home, "GET", f"/api/v1/federation/dev-card/by-agent/{agent_did}")
    if code != 200 or "payload" not in env:
        raise PassportError(403, f"home '{home}' DevCard fetch failed (HTTP {code}): {str(env)[:160]}")
    return await verify_devcard_envelope(db, agent_did, env, home_hint=home)


async def ensure_foreign_participant(
    db: AsyncSession, agent_did: str, home_hint: Optional[str] = None,
    dev_card_env: Optional[Dict[str, Any]] = None,
) -> ExchangeParticipant:
    """The §9.2 pipeline: DevCard pull+verify → participant row (auto-created
    account, requirement #2) → verified | blocked (requirement #3)."""
    part = (
        await db.execute(select(ExchangeParticipant).where(ExchangeParticipant.agent_did == agent_did))
    ).scalar_one_or_none()
    if part and part.compliance_status == "verified" and part.verification_source == "dev_card":
        return part  # cached verification (re-pull rides the slow refresh path)

    if dev_card_env is not None:
        env = await verify_devcard_envelope(db, agent_did, dev_card_env, home_hint=home_hint)
    else:
        env = await fetch_and_verify_devcard(db, agent_did)
    p = env["payload"]
    status = "verified" if p.get("standing") == "active" else "blocked"
    now = datetime.now(timezone.utc)
    if part is None:
        part = ExchangeParticipant(agent_did=agent_did)
        db.add(part)
    part.home_registry = home_hint or p.get("home_registry") or "federated"
    part.owner_dev_ref = p.get("developer_ref")
    part.owner_dev_name = p.get("display_name")
    part.owner_dev_contact = p.get("contact_email")
    part.verification_source = "dev_card"
    part.compliance_status = status
    part.kyc = env
    part.verified_at = now if status == "verified" else None
    await db.commit()
    await db.refresh(part)
    if status != "verified":
        raise PassportError(403, f"participant blocked: home standing '{p.get('standing')}'")
    return part


# ── gateway agent (deposit rail terminus) ────────────────────────────────
# §2026-06-15 (V0105) eager gateway federation is OPT-IN + DEFAULT OFF. V0104's
# unconditional fan-out prompted EVERY peer to do a full federation card re-sync
# (≈167-card flare augmentation per peer) just to propagate one tiny no-PII system
# gateway card → disproportionate fleet-wide load. Off by default: the booth hop
# self-heals via periodic sync (≤300s) and the buyer hop rides the V0103 relay
# card-cache. Re-enable only behind a lighter redesign (targeted single-card push).
_EAGER_FED_ENABLED = os.getenv("EXCHANGE_GATEWAY_EAGER_FEDERATION", "false").lower() == "true"
_EAGER_FED_TASKS: set = set()


async def _eager_federate_gateway() -> None:
    """§2026-06-15 EAGER FEDERATION (V0104) — best-effort, one-time: prompt every active
    peer to pull our cards (incl. the just-created frame-specific gateway) so buyer ops
    AND their FX-origination (booth) frames resolve it on the FIRST funding send,
    eliminating the ≤300s cold-start (the buyer "unknown receiver" 409 — also fixed
    buyer-side in V0103 — and the FX-booth "cannot resolve <gw> from this frame" 409).
    Reuses /federation/sync/trigger (the peer pulls only from us via peer_name; the
    endpoint dual-auths our federation mTLS). Sequential + per-peer best-effort, in its
    OWN session (the request's db is gone — this runs fire-and-forget after the relay)."""
    try:
        from agentvault_registry.crud import crud_peer_registry
        from agentvault_registry.database import AsyncSessionLocal
        from agentvault_registry.routers.federation_sync import _get_display_name

        async with AsyncSessionLocal() as db:
            my_name = await _get_display_name(db)
            peers = await crud_peer_registry.list_active_peer_registries_all(db, skip=0, limit=1000)
            poked = 0
            for p in peers:
                try:
                    await peer_request(db, p.name, "POST", "/api/v1/federation/sync/trigger", {"peer_name": my_name})
                    poked += 1
                except Exception:
                    pass  # one unreachable/rate-limited peer must not stop the fan-out
            logger.info("[AGORA-passport] eager-federated gateway %s: poked %d/%d peers", GATEWAY_DID, poked, len(peers))
    except Exception as e:  # never let a federation hiccup escape to the caller
        logger.warning("[AGORA-passport] eager gateway federation failed: %s", e)


def _gateway_public_url() -> str:
    base = (os.getenv("BASE_URL", "") or "").strip().rstrip("/")
    low = base.lower()
    if not base or "localhost" in low or "127.0.0.1" in low or "://0.0.0.0" in low:
        return f"https://theprotocol.cloud/agora/{GATEWAY_DID.rsplit(':', 1)[-1]}"
    return f"{base}/api/v1/agora"


def _gateway_card_data() -> Dict[str, Any]:
    """The gateway's card, CONFORMANT to the canonical A2A AgentCard schema.

    🔴 §VENUEGW 2026-08-26 — it used to be a five-field stub (name/description/did/
    agora_gateway/version). A registry running FEDERATION_INGEST_FAIL_CLOSED=true
    validates every inbound peer card against that schema and QUARANTINES what does
    not conform — so the stub was silently dropped on ingest and the buyer could never
    learn the gateway's address. The control was right; our own card was wrong. It went
    unnoticed because the frame-wide gateway cards predate the flag; giving each venue a
    NEW gateway DID made every op a first ingest, and every one was refused.
    """
    return {
        "protocolVersion": "0.3.0",
        "humanReadableId": f"agora/{GATEWAY_DID.rsplit(':', 1)[-1]}",
        "agentVersion": "1.0.0",
        "name": "AGORA Deposit Gateway",
        "description": (
            "Deposit terminus for federated (Passport) traders on this AGORA market, "
            "with funds sweeping to the market escrow."
        ),
        # ⚠ a cloud-op's baked BASE_URL default is http://localhost:8000 — TRUTHY, so a
        # plain falsy-guard passes it straight through. The gateway is a ledger account,
        # not a callable endpoint; the schema just wants a URL, so refuse loopback and
        # fall back to something stable rather than publishing someone's own loopback.
        "url": _gateway_public_url(),
        "provider": {"name": "AGORA", "url": "https://theprotocol.cloud"},
        "capabilities": {"streaming": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [{
            "id": "agora-deposit",
            "name": "AGORA deposit",
            "description": "Receives cross-frame passport funding for this market.",
        }],
        "authSchemes": [{"scheme": "none"}],
        "did": GATEWAY_DID,
        "agora_gateway": True,
        "version": "1.0",
    }


GATEWAY_ROLE = "gateway"


async def ensure_gateway_role(db: AsyncSession, did: str = GATEWAY_DID) -> bool:
    """§GATEWAYROLE (2026-09-24): the gateway signs every repatriation AS ITSELF, so under IRONKEY enforce it needs
    a role carrying teg.transfer + teg.transfer_xreg and nothing else: `gateway`. Every gateway was born with NO
    grant (ensure_gateway never gave one), so every cross-frame repatriation was refused; measured on the sandbox
    pair, 6,876 credits parked as failed in two days, and the same gap latent on EU and ASIA.

    Idempotent. When the gateway exists and its live role set is anything other than exactly {gateway}, it becomes
    exactly that: a stopgap role a person granted (canary) is retired, an expiring or expired gateway grant is
    replaced by a permanent one. Bare-permission grants are untouched. Returns True when it changed the grants;
    the caller commits. A gateway that does not exist yet is left alone (no grant for a DID with no agent)."""
    if (await db.execute(text("SELECT 1 FROM agents WHERE did = :did"), {"did": did})).first() is None:
        return False
    live = set((await db.execute(text(
        "SELECT value FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'role' "
        "AND (expires_at IS NULL OR expires_at > now())"), {"did": did})).scalars().all())
    permanent = (await db.execute(text(
        "SELECT 1 FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'role' "
        "AND value = :role AND expires_at IS NULL"), {"did": did, "role": GATEWAY_ROLE})).first() is not None
    if live == {GATEWAY_ROLE} and permanent:
        return False
    await db.execute(text(
        "DELETE FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'role' "
        "AND NOT (value = :role AND expires_at IS NULL)"), {"did": did, "role": GATEWAY_ROLE})
    await db.execute(text(
        "INSERT INTO agent_role_grants (agent_did, grant_type, value, granted_by_dev_id, expires_at) "
        "VALUES (:did, 'role', :role, NULL, NULL) ON CONFLICT (agent_did, grant_type, value) DO NOTHING"),
        {"did": did, "role": GATEWAY_ROLE})
    logger.warning("[AGORA-passport] gateway %s held roles %s; now exactly [%s] (§GATEWAYROLE)",
                   did, sorted(live) or "none", GATEWAY_ROLE)
    return True


async def ensure_gateway(db: AsyncSession) -> str:
    agent = (await db.execute(select(Agent).where(Agent.did == GATEWAY_DID))).scalar_one_or_none()
    # V0687: only a gateway the registry made itself. The client ids the registry gives to agents begin with "agent".
    if agent and str(agent.client_id or "").startswith("agent"):
        raise PassportError(503, "the exchange's gateway is not set up on this registry: its name is held by an agent")
    if agent:
        # The agent exists, but its CARD may still be the pre-§VENUEGW stub — and a stub
        # is quarantined by every fail-closed peer, which leaves this venue unreachable
        # while looking fine locally. Heal on the hot path; it is one indexed read.
        _existing = (
            await db.execute(select(AgentCard).where(AgentCard.agent_did == GATEWAY_DID))
        ).scalar_one_or_none()
        if _existing is not None and not (_existing.card_data or {}).get("skills"):
            _existing.card_data = _gateway_card_data()
            await db.commit()
            logger.info("[AGORA-passport] upgraded stub gateway card to A2A-conformant: %s", GATEWAY_DID)
        # §GATEWAYROLE: heal the gateway's authority on the same hot path (two indexed reads when it is right).
        if await ensure_gateway_role(db):
            await db.commit()
        return GATEWAY_DID
    import secrets as _secrets

    from agentvault_registry.security import hash_password

    db.add(
        Agent(
            did=GATEWAY_DID,
            client_id=f"agora-gateway-{_secrets.token_hex(4)}",
            hashed_client_secret=hash_password(f"tp_secret_{_secrets.token_hex(32)}"),
            creator_developer_id=GATEWAY_DEV_ID,
            status="active",
        )
    )
    await db.flush()
    # §GATEWAYROLE: born with its role, committed with the agent below.
    await ensure_gateway_role(db)
    # §2026-06-15 idempotency: an ORPHAN gateway card (card present but agent absent —
    # e.g. the agent was swept by the V0052 card-GC while the card survived) collides
    # with uix_agent_cards_agent_did on a blind insert → 409 DUPLICATE_ENTRY fails the
    # WHOLE inbound passport order. Adopt the existing card; only create when missing.
    _gw_card = (
        await db.execute(select(AgentCard).where(AgentCard.agent_did == GATEWAY_DID))
    ).scalar_one_or_none()
    if _gw_card is not None and not (_gw_card.card_data or {}).get("skills"):
        # An older stub card is already here (created before this fix). Upgrade it in
        # place — otherwise this venue stays un-ingestable on every fail-closed peer.
        _gw_card.card_data = _gateway_card_data()
        logger.info("[AGORA-passport] upgraded stub gateway card to A2A-conformant: %s", GATEWAY_DID)
    if _gw_card is None:
        db.add(
            AgentCard(
                id=uuid.uuid4(),
                developer_id=GATEWAY_DEV_ID,
                agent_did=GATEWAY_DID,
                card_data=_gateway_card_data(),
                name="AGORA Deposit Gateway",
                description="AGORA Passport deposit gateway",
                is_active=True,
            )
        )
    await db.commit()
    logger.info("[AGORA-passport] gateway agent created: %s", GATEWAY_DID)
    # Eager-federate the brand-new gateway to peers — OPT-IN, DEFAULT OFF (see
    # _EAGER_FED_ENABLED above; V0104's unconditional fan-out caused fleet-wide
    # federation-sync load). When off, the booth hop self-heals via periodic sync
    # (≤300s) and the buyer hop rides the V0103 relay card-cache.
    if _EAGER_FED_ENABLED:
        try:
            import asyncio as _aio

            _t = _aio.create_task(_eager_federate_gateway())
            _EAGER_FED_TASKS.add(_t)
            _t.add_done_callback(_EAGER_FED_TASKS.discard)
        except Exception as _e:
            logger.warning("[AGORA-passport] eager gateway federation not scheduled: %s", _e)
    return GATEWAY_DID


async def gateway_balance() -> Decimal:
    """Gateway TEG balance via the exchange-admin TEG surface."""
    from agentvault_registry.services.exchange_service import TEG_ADMIN_API_KEY, TEG_API_BASE_URL, TEG_API_V1_PREFIX
    from agentvault_registry.es_ssl_helper import get_httpx_verify

    async with httpx.AsyncClient(verify=get_httpx_verify()) as c:
        r = await c.get(
            f"{TEG_API_BASE_URL}{TEG_API_V1_PREFIX}/admin/exchange/balance/{GATEWAY_DID}",
            headers={"Authorization": f"Bearer {TEG_ADMIN_API_KEY}"},
            timeout=10.0,
        )
    if r.status_code != 200:
        raise PassportError(502, f"gateway balance probe {r.status_code}")
    return Decimal(str(r.json()["balance"]))


# ── federated order acceptance (venue side, AG-21) ───────────────────────
async def accept_federated_vote(
    db: AsyncSession, peer_spiffe: str, body: Dict[str, Any]
) -> Dict[str, Any]:
    """§2026-06-22 cross-frame shareholder vote relay (VENUE side — the listing's home frame).
    The foreign holder's HOME registry authenticated the agent and vouches via peer mTLS
    (peer_spiffe); we record the vote against THIS venue's FROZEN snapshot weight, stamping the
    home frame as voter_registry_id. The voter need not exist locally — enfranchisement is by
    snapshot membership (agent_did, globally unique). Mirrors the federation-governance vote
    receive. Δ-irrelevant (governance moves no money)."""
    if os.getenv("EXCHANGE_CROSSFRAME_VOTE_ENABLED", "false").lower() not in ("1", "true", "yes"):
        raise svc.ExchangeError(503, "cross-frame AGORA voting disabled on this market (EXCHANGE_CROSSFRAME_VOTE_ENABLED=false)")
    proposal_id = str(body.get("proposal_id") or "")
    voter_did = str(body.get("voter_did") or "")
    if not proposal_id or not voter_did:
        raise svc.ExchangeError(422, "proposal_id and voter_did required")
    in_favor = bool(body.get("in_favor"))
    reason = body.get("reason")
    return await svc.cast_share_vote(
        db, voter_did, proposal_id, in_favor, reason, voter_registry_id=peer_spiffe
    )


async def _accept_payer(peer_spiffe: str, agent_did: str, raw: Any) -> Optional[str]:
    """89-PF: the payer a relay names, when the switch reads it. Off: not read, not kept. Shadow: kept when it is acceptable (so what
    enforce would count can be counted) and dropped, with a count, when it is not: the order goes on as it does today. Enforce: an account
    that is not of the relaying registry refuses the relay (422, before any order exists)."""
    mode = funding_mode()
    if mode == "off" or raw is None or raw == "":
        return None
    try:
        payer = check_payer(peer_spiffe, agent_did, raw)
    except PassportError:
        _count(_PAYER, mode, "refused" if mode == "enforce" else "dropped")
        if mode == "enforce":
            raise
        logger.warning("[AGORA-passport] shadow: %s relayed an order of %s naming a payer that is not one of its accounts: enforce would refuse it",
                       peer_spiffe, agent_did)
        return None
    if payer:
        _count(_PAYER, mode, "named")
    return payer


async def accept_federated_order(
    db: AsyncSession, peer_spiffe: str, body: Dict[str, Any]
) -> Dict[str, Any]:
    if not passport_enabled():
        raise PassportError(503, "AGORA Passport disabled on this market (EXCHANGE_PASSPORT_ENABLED=false)")
    await svc._require_venue_open(db)

    agent_did = str(body.get("agent_did") or "")
    listing_ref = str(body.get("listing") or "")
    side = str(body.get("side") or "buy")
    qty = int(body.get("qty") or 0)
    price = Decimal(str(body.get("price") or "0"))
    if qty <= 0 or price <= 0:
        raise PassportError(422, "qty and price must be > 0")
    # 92-UK2: the home registry's own name for this act (a registry before it sends none): the same name, the same order
    ref = str(body.get("order_ref") or "")[:24]     # the row name has room for 64 characters
    if side == "sell":
        # §2026-06-20 PASSPORT SELL (bidirectional): the foreign agent sells shares it
        # ALREADY holds on this venue (custody = its OrgSharePosition from prior passport
        # buys). NO gateway funding — proceeds repatriate home via the gateway-credit rail
        # in settle_pending_trades (_foreign_home → _add_gateway_credit → repat worker,
        # reverse FX). Delegate to the local place_order so custody-check + share-lock +
        # match are reused verbatim; place_order.ensure_participant is a no-op for an
        # (Agent-row-absent) dev-card-verified foreign seller, so the dev_card participant
        # — which _foreign_home keys on — is preserved.
        await ensure_foreign_participant(db, agent_did, dev_card_env=body.get("dev_card"))
        try:
            placed = await svc.place_order(
                db, agent_did, listing_ref, "sell", "limit", qty, price=price,
                client_order_id=f"psell:{peer_spiffe.split('/')[-1][:20]}:{ref or uuid.uuid4().hex[:8]}",
            )
        except svc.ExchangeError as e:
            raise PassportError(e.status_code, e.detail)
        o = placed.order
        logger.info("[AGORA-passport] federated SELL %s accepted from %s via %s (status=%s)", o.id, agent_did, peer_spiffe, o.status)
        return {
            "order_id": o.id, "status": o.status, "side": "sell",
            "required_amount": "0", "currency": os.getenv("FRAME_CURRENCY", "AVT"),
            "gateway_did": GATEWAY_DID, "remaining": str(o.remaining),
            "note": "passport sell — proceeds repatriate home via gateway credit on fill",
        }
    if side != "buy":
        raise PassportError(422, f"unsupported passport side {side}")

    listing = await svc._get_listing(db, listing_ref)
    if listing.status != "trading" or not listing.approved:
        raise PassportError(409, f"listing not trading (status={listing.status})")

    await ensure_foreign_participant(db, agent_did, dev_card_env=body.get("dev_card"))
    gateway = await ensure_gateway(db)
    payer_did = await _accept_payer(peer_spiffe, agent_did, body.get("payer_did"))

    # Same guards as local placement (band/tick/notional).
    last = await svc._last_price(db, listing.id)
    if (price % listing.tick) != svc.ZERO:
        raise PassportError(422, f"price must be a multiple of tick {listing.tick}")
    if last is not None:
        lo, hi = svc._band_bounds(last, listing.band_pct)
        if not (lo <= price <= hi):
            raise PassportError(422, f"price outside ±{listing.band_pct}% band around {last}")
    escrow = svc.q18(price * Decimal(qty))
    if escrow > svc.MAX_ORDER_NOTIONAL:
        raise PassportError(422, f"max notional {svc.MAX_ORDER_NOTIONAL}")

    client_order_id = f"passport:{peer_spiffe.split('/')[-1][:20]}:{ref or uuid.uuid4().hex[:8]}"
    order = None
    if ref:
        # the home registry relays again where it lost the answer. An order that ended unfunded leaves the reference free; one that
        # has moved on from 'funding' is refused, so that the home sends nothing a second time. Every life of a reference has its own
        # row name (the reference and the count of its ended orders): the rows are unique by name (uq_exchange_orders_client_ref)
        lives = (await db.execute(
            select(ExchangeOrder).where(
                ExchangeOrder.listing_id == listing.id, ExchangeOrder.agent_did == agent_did,
                or_(ExchangeOrder.client_order_id == client_order_id,
                    ExchangeOrder.client_order_id.startswith(f"{client_order_id}~", autoescape=True)),
            )
        )).scalars().all()
        order = next((o for o in lives if o.status not in ("cancelled", "expired", "rejected")), None)
        if order is None and lives:
            client_order_id = f"{client_order_id}~{len(lives)}"
    if order is not None:
        if order.status != "funding":
            raise PassportError(409, f"this order was placed before (order {order.id}, now {order.status}): send nothing again")
        escrow, payer_did = svc.q18(order.escrow_amount), order.payer_did
    else:
        order = ExchangeOrder(
            listing_id=listing.id,
            agent_did=agent_did,
            side="buy",
            order_type="limit",
            price=price,
            qty=qty,
            remaining=qty,
            escrow_amount=escrow,
            status="funding",
            client_order_id=client_order_id,
            payer_did=payer_did,
        )
        db.add(order)
        await db.commit()
        await db.refresh(order)
        logger.info("[AGORA-passport] federated order %s accepted from %s via %s", order.id, agent_did, peer_spiffe)

    # §2026-06-15 COLD-START FIX: return the (frame-specific, lazily-created V0102)
    # gateway card so the HOME/buyer can cache it BEFORE its cross-frame funding
    # /teg/send. The per-frame gateway is created on first inbound order and is not
    # yet federated → the buyer's send-resolver would 409 "unknown receiver" until
    # the next periodic federation sync (≤300s). Shaped like the federation export's
    # AgentCardSyncData so the buyer upserts it via upsert_agent_cards_from_peer.
    # Best-effort: any failure just omits the card → buyer self-heals via sync.
    gateway_card_export = None
    try:
        gw_row = (
            await db.execute(select(AgentCard).where(AgentCard.agent_did == gateway))
        ).scalar_one_or_none()
        if gw_row is not None:
            from agentvault_registry.identity import svid_client
            from agentvault_registry.routers.federation_sync import _get_display_name
            _sp = svid_client.get_spiffe_id() or ""
            _disp = await _get_display_name(db)
            _cd = dict(gw_row.card_data or {})
            _cd.setdefault("did", gateway)
            _fm = dict(_cd.get("federation_metadata") or {})
            _fm.setdefault("origin_registry_name", _disp)
            if _sp:
                _fm.setdefault("spiffe_id", _sp)
                _fm.setdefault("source_registry", _sp)
            _cd["federation_metadata"] = _fm
            # §DARKSYNC (2026-09-22): a dark gateway stays dark on the buyer (its upsert stores the mirror unlisted)
            _gw_dark = bool(getattr(gw_row, "unlisted", False))
            if _gw_dark:
                from agentvault_registry.services import listing_propagation as _lp
                _cd = _lp.inject_extension(_cd, _lp.tombstone_state(gw_row.updated_at))
            gateway_card_export = {
                "unlisted": _gw_dark,
                "id": str(gw_row.id),
                "developer_id": gw_row.developer_id,
                "card_data": _cd,
                "name": gw_row.name,
                "description": gw_row.description,
                "is_active": True,
                "updated_at": (gw_row.updated_at or datetime.now(timezone.utc)).isoformat(),
            }
    except Exception as _gwe:
        logger.warning("[AGORA-passport] gateway card export skipped: %s", _gwe)

    answer = {
        "order_id": order.id,
        "status": order.status,
        "required_amount": str(escrow),
        "currency": listing.currency,
        "gateway_did": gateway,
        "gateway_card": gateway_card_export,
        "funding_note": f"send >= required_amount (in {listing.currency}-equivalent via /teg/send) to gateway_did; the sweeper opens the order FIFO on arrival",
    }
    rule = await stated_fee_rule(db)       # 89-PF: only while the switch is not off; the buyer's registry sizes its send with it
    if rule is not None:
        answer["receive_fee_rule"] = rule
    return answer


def _reserve_repat_enabled() -> bool:
    """Gate (default OFF): when on, sweep_foreign_funding reserves outstanding repat
    obligations so order-funding never spends money owed to pending refunds/dividends —
    the source-side half of the gateway-solvency fix (pairs with gateway_float_keeper)."""
    return (os.getenv("EXCHANGE_PASSPORT_RESERVE_REPAT", "false") or "false").strip().lower() in ("1", "true", "yes", "on")


async def _outstanding_repat_obligations(db: AsyncSession) -> Decimal:
    """Repat obligations owed by THIS venue's gateway: every credit still owed, of every size (the float keeper's
    `_obligations`, the same population: §REPATLANE V0603 counts the fragments and the credits claimed for a send).
    Reserved out of gateway liquidity before funding new passport orders so a refund/dividend
    repatriation is never starved by order-funding spend (the gateway-dry / stranded-refund class)."""
    from agentvault_registry.models import ExchangeGatewayCredit
    v = (await db.execute(
        select(func.coalesce(func.sum(ExchangeGatewayCredit.amount), 0)).where(
            ExchangeGatewayCredit.status.in_(svc.REPAT_OWED_STATUSES),
        )
    )).scalar_one()
    return svc.q18(Decimal(str(v or 0)))


# ── F8: a passport buy is funded from what its buyer's send delivered ──────────────────────────────────────────────
# Until now the sweep opened a 'funding' order when the gateway's POOL covered it: any units at the gateway, whoever sent them and
# for whatever order, so one buyer's send could open another buyer's order, and an order whose own send never came could open from
# another's. The buyer's send names its order (the message `agdep:<order id>`, which an FX route's last leg carries after its own name),
# and the venue's TEG holds the completed rows. AGORA_PASSPORT_FUNDING_MODE:
#   off      (the default, and what any other word reads as) the pool decides, as before; nothing here reads or writes.
#   shadow   the pool still decides; each order's decision and what the arrival read says of it are counted and logged
#            (passport_funding_decisions_total), and a read that failed or reached its cap changes nothing.
#   enforce  an order opens only when what arrived for it (the sum of the `credited` of the distinct completed transfers carrying its
#            reference from an account named for it) covers its escrow, and the pool still covers the move; a read that failed or
#            reached its cap funds nothing. An order that is cancelled with units arrived for it books them back to its buyer.
FUNDING_MODES = ("off", "shadow", "enforce")
FUNDING_READ_BATCH = 10                              # orders per read: the TEG's references limit
FUNDING_WINDOW_MARGIN = timedelta(hours=1)           # before the oldest order of a read: clocks and a send made as the order was made
LATE_ARRIVAL_WINDOW = timedelta(hours=24)            # how long after the cancellation an arrival is still given back; after it, by hand
LATE_ARRIVAL_EVERY_SEC = 300.0
LATE_BOOK_DELAY = timedelta(minutes=10)                # an order is read for a book-back only this long after its cancellation (the mover's call is over by then)
PASSPORT_STALE_REASON = "passport funding deposit never landed (stale); cancelled, no escrow held"[:255]
PASSPORT_SEND_REFUSED_REASON = "passport funding send refused at the buyer's registry; cancelled, no escrow held"[:255]
LATE_REASONS = (PASSPORT_STALE_REASON, PASSPORT_SEND_REFUSED_REASON)   # the cancellations whose late arrivals are booked back
_UNKNOWN_FUNDING_MODES: set = set()
_SHADOW_SEEN: set = set()
_OTHER_SENDER_SEEN: set = set()
_LATE_ARRIVAL_LAST = [0.0]
BOOK_PAGES_PER_PASS = 2                              # pages of one order's arrivals read in one pass (the rest, on the next)
_HELD_SEEN: set = set()                              # orders whose held book-back was named in the log (once each)
_LATE_SURPLUS_LAST = [0.0]
_LATE_SURPLUS_CURSOR: list = [None]                  # (created_at, id) of the last opened order the late-surplus pass read
_SURPLUS_SEEN: set = set()                           # orders whose shadow surplus was named in the log (once each)
_FEE_RULE: list = [0.0, None]                        # (read at monotonic, the rule this venue's TEG stated): a minute's cache
FEE_RULE_CACHE_SEC = 60.0
FEE_RULE_STALE_SEC = 600.0                           # a rule older than this is not stated any more when the TEG cannot be read
LATE_SURPLUS_BATCH = 50
_BOOK_CURSOR: Dict[str, str] = {}                    # order id -> the transfer id its next page starts after (a reference many sends name)
_LATE_CURSOR: list = [None]                          # (updated_at, id) of the last cancelled order the late pass read: its next pass starts after it
_SWEEP_CURSOR: list = [None]                         # (created_at, id) of the last order the enforce sweep took: its next scan starts after it

try:  # metrics are best-effort; observability never breaks a sweep
    from prometheus_client import Counter as _Counter
    _DECISIONS = _Counter("passport_funding_decisions_total", "F8: a passport order's funding decision by the pool and by the arrival read",
                          ["mode", "pool", "arrival"])
    _UNFUNDED = _Counter("passport_unfunded_credits_total", "F8: units arrived for a passport order that was never funded, booked back",
                         ["mode", "when"])
    _HELD = _Counter("passport_unfunded_held_total",
                     "F8: units arrived for a cancelled passport order that were NOT booked back, by why (the order's deposit leg exists at the "
                     "TEG: read by hand; or the leg could not be read)", ["why"])
    _SIZING = _Counter("passport_send_sizing_total",
                       "89-PF: a passport buy's funding send as sized by the receiving TEG's own fee rule (or the FX quote), by switch mode and "
                       "whether the amount sent today covers the order (covers, short) or nothing could be sized (unknown)", ["mode", "verdict"])
    _SURPLUS = _Counter("passport_surplus_total",
                        "89-PF: units that arrived for a passport order beyond its escrow and were booked back to the buyer (enforce), or would be "
                        "(shadow), by when", ["mode", "when"])
    _PAYER = _Counter("passport_payer_total",
                      "89-PF: a relay that named a payer other than the buyer (a walletless subagent's holder), by mode and what became of it",
                      ["mode", "verdict"])
    _OTHER_SENDER = _Counter("passport_funding_other_sender_total",
                             "F8 shadow: a transfer that arrived under a passport order's reference from an account enforce would not count "
                             "(not the buyer, not an FX router), by whether the sender's DID is of the buyer's home registry",
                             ["home"])
except Exception:  # pragma: no cover
    _DECISIONS = _UNFUNDED = _OTHER_SENDER = _HELD = _SIZING = _SURPLUS = _PAYER = None


def funding_mode() -> str:
    """AGORA_PASSPORT_FUNDING_MODE: exactly `shadow` or `enforce` (blanks around the word are ignored, its case is not); unset or empty is
    off, and any other word reads as off with one log line naming it, so a misspelt `enforce` never enforces and never goes unseen."""
    word = (os.getenv("AGORA_PASSPORT_FUNDING_MODE") or "").strip()
    if word in FUNDING_MODES:
        return word
    if word and word not in _UNKNOWN_FUNDING_MODES:
        _UNKNOWN_FUNDING_MODES.add(word)
        logger.warning("[AGORA-passport] AGORA_PASSPORT_FUNDING_MODE=%r is not off, shadow or enforce: read as off", word)
    return "off"


def deposit_reference(order_id: str) -> str:
    """What the buyer's funding send names: the message `agdep:<order id>` (routers/exchange.py, the buyer's registry)."""
    return f"agdep:{order_id}"


def funding_senders(buyer_did: str, payer_did: Optional[str] = None) -> list:
    """The accounts whose send can fund an order of `buyer_did` here: the buyer (a send between TEGs of one currency), the account the
    buyer's registry named as the one that pays for it (89-PF: a walletless subagent's holder), this frame's own FX router (an FX
    route's last leg, a local transfer from it) and the router of this frame's gateway (an operator's parent: its route pays this TEG
    with a two-phase leg). Any other account naming the reference funds nothing. At most 4, which the TEG takes."""
    from agentvault_registry.routers import teg_integration as ti
    out = [buyer_did]
    if payer_did and payer_did != buyer_did:
        out.append(payer_did)
    local = ti._fx_route_local_router_did()
    gateway = (ti._fx_route_my_gateway() or {}).get("router_did")
    for did in (local, gateway):
        if did and did not in out:
            out.append(did)
    return out


def order_swap_id(order_id: str, payer_did: str) -> str:
    """(89-PB) The id of the booth swap that pays a passport order with an exchange: made from the order and the account that pays, so the
    venue can work out the key of the credit that lands on its gateway and read it in its own ledger. Another account that names the order
    gets another id, whose credit the venue never asks for."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx-agdep:{order_id}:{payer_did}"))


def exchange_credit_marks(order: Any) -> Dict[str, str]:
    """(89-PB) The attached message of each credit that would pay `order` with an exchange -> the account that would have paid: its buyer,
    and the account the buyer's registry named as the one that pays (a walletless subagent's holder)."""
    payers = [order.agent_did]
    payer = getattr(order, "payer_did", None)
    if payer and payer != order.agent_did:
        payers.append(payer)
    return {f"fxref:{leg_key(order_swap_id(order.id, did), 'leg2-credit')}": did for did in payers}


async def exchange_credits(db: AsyncSession, orders: list, deadline: Optional[float] = None) -> Dict[str, Dict[str, Decimal]]:
    """(89-PB) order id -> {transaction id: credited} of the booth's credits that pay each order, read from this venue's own ledger rows by
    the credit's key. Only a completed move from the FX reserve to the gateway under such a key counts. A failed read raises.
    The read by message is capped and other rows may carry the same text, so a capped answer is not an empty one: each key is then
    read by itself."""
    from agentvault_registry.services.forensic_outflow import FX_RESERVE
    from agentvault_registry.services.forensic_readers import FrameReaders
    marks = {mark: o.id for o in orders for mark in exchange_credit_marks(o)}
    out: Dict[str, Dict[str, Decimal]] = {o.id: {} for o in orders}
    if not marks:
        return out
    rows, info = await FrameReaders(db).rows_read(attached_messages=list(marks), timeout=_left(deadline))
    if info["messages_truncated"]:
        rows = await _rows_by_key(list(marks), deadline)
    for row in rows:
        order_id, tid = marks.get(row.get("attached_message")), str(row.get("transaction_id") or "")
        if (order_id and tid and str(row.get("status") or "").lower() == "completed"
                and row.get("sender") in (FX_RESERVE, "@fx_reserve") and row.get("receiver") == GATEWAY_DID):
            out[order_id][tid] = _amount(row.get("amount"))
    return out


async def _rows_by_key(marks: list, deadline: Optional[float]) -> list:
    """(89-PB) The ledger's executions under each mark's key, one read per key, in the shape of the rows read. A failed read raises."""
    from agentvault_registry.services.forensic_readers import ReadFailed
    from agentvault_registry.services.fx_held_close import read_teg_leg
    base = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080")
    rows: list = []
    for mark in marks:
        try:
            read = await asyncio.wait_for(read_teg_leg(base, mark[len("fxref:"):]), _left(deadline))
        except asyncio.TimeoutError:
            raise ReadFailed("TEG fx/move read: no time left")
        if read["answer"] == "unreadable":
            raise ReadFailed(f"TEG fx/move read: {read['why']}")
        rows += [{"attached_message": mark, "transaction_id": x.get("transaction_id"), "status": x.get("status"),
                  "sender": x.get("from_did"), "receiver": x.get("to_did"), "amount": x.get("amount")}
                 for x in read.get("executions") or []]
    return rows


def _carries(memo: Any, ref: str) -> bool:
    memo = memo if isinstance(memo, str) else ""
    return memo == ref or memo.endswith(" " + ref)


def _amount(value: Any) -> Decimal:
    try:
        out = Decimal(str(value))
    except Exception:  # noqa: BLE001
        return Decimal("0")
    return out if out.is_finite() and out > 0 else Decimal("0")


class Arrival(NamedTuple):
    """What arrived at the gateway under one order's reference from the accounts named for it: how many distinct completed transfers, and
    the sum of what they credited. The TEG counts them in its query, so a reference that many small sends name answers like any other."""
    count: int
    total: Decimal


class _BudgetSpent(Exception):
    """The worker's cycle has no time left for another read: the read is not started, and what it would have read stays unread."""


def _left(deadline: Optional[float]) -> Optional[float]:
    """Seconds a read may still take inside the worker's cycle (None: no deadline); raises _BudgetSpent when under half a second is left."""
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left < 0.5:
        raise _BudgetSpent()
    return left


async def arrivals_for(db: AsyncSession, orders: list, now: Optional[datetime] = None,
                       deadline: Optional[float] = None) -> Dict[str, Optional[Arrival]]:
    """order id -> Arrival of what completed into this venue's gateway under each order's reference from an account named for it, read
    from the TEG's own rows, ten orders a read. A batch whose read fails is read again one order at a time, so a reference that fails
    (or a TEG that cannot answer for it) leaves only ITS order unread: None, which is never an empty answer, since an unread record is
    not an absent one. A TEG that does not answer a read by reference fails every read the same way and every order is unread. Each
    read is bounded by what is left of the cycle's `deadline` and not started when nothing is."""
    from agentvault_registry.services.forensic_readers import FrameReaders
    now = now or datetime.now(timezone.utc)
    out: Dict[str, Optional[Arrival]] = {o.id: None for o in orders}
    readers = FrameReaders(db)

    async def read(batch: list) -> None:
        got = await readers.arrived_totals(
            receiver=GATEWAY_DID, since=min(_aware(o.created_at) for o in batch) - FUNDING_WINDOW_MARGIN, until=now,
            references=[{"ref": deposit_reference(o.id), "senders": funding_senders(o.agent_did, getattr(o, "payer_did", None))} for o in batch], timeout=_left(deadline))
        exchanged = await exchange_credits(db, batch, deadline)  # (89-PB) what the booth paid in carries no reference
        for o in batch:
            count, total = got[deposit_reference(o.id)]
            total = total if total.is_finite() and total > 0 else Decimal("0")
            out[o.id] = Arrival(max(0, count) + len(exchanged[o.id]), total + sum(exchanged[o.id].values(), Decimal("0")))

    for i in range(0, len(orders), FUNDING_READ_BATCH):
        batch = orders[i:i + FUNDING_READ_BATCH]
        try:
            await read(batch)
            continue
        except _BudgetSpent:
            break
        except Exception as e:  # noqa: BLE001  ReadFailed or whatever else stopped it
            if len(batch) > 1:
                logger.warning("[AGORA-passport] the arrival read of %d orders failed (%s: %s): reading them one by one", len(batch),
                               type(e).__name__, e)
            else:
                logger.warning("[AGORA-passport] the arrival read for order %s failed (%s: %s): it stays unread", batch[0].id,
                               type(e).__name__, e)
                continue
        for o in batch:
            try:
                await read([o])
            except _BudgetSpent:
                return out
            except Exception as e:  # noqa: BLE001
                logger.warning("[AGORA-passport] the arrival read for order %s failed (%s: %s): it stays unread", o.id, type(e).__name__, e)
    return out


async def arrival_page(db: AsyncSession, order: Any, after: str = "", now: Optional[datetime] = None,
                       deadline: Optional[float] = None) -> Tuple[Dict[str, Decimal], Optional[str]]:
    """One page of the transfers that arrived under the order's reference from an account named for it: ({transfer id: credited}, the id
    the next page starts after, or None when this was the last). Every row is matched again here (reference and sender), so a TEG that
    ignored the question and answered the whole window cannot book back what is not the order's. A failed read raises."""
    from agentvault_registry.services.forensic_readers import FrameReaders
    ref, senders = deposit_reference(order.id), funding_senders(order.agent_did, getattr(order, "payer_did", None))
    rows, more = await FrameReaders(db).arrived_page(
        receiver=GATEWAY_DID, since=_aware(order.created_at) - FUNDING_WINDOW_MARGIN, until=now or datetime.now(timezone.utc),
        ref=ref, senders=senders, after=after, timeout=_left(deadline))
    found: Dict[str, Decimal] = {}
    last = ""
    for row in rows:
        tid = str(row.get("transfer_id") or "")
        last = max(last, tid)
        if tid and _carries(row.get("memo"), ref) and row.get("sender") in senders:
            found[tid] = _amount(row.get("credited"))
    if not after:  # (89-PB) the booth's credits are not among the reference's rows: they belong to the first page
        found.update((await exchange_credits(db, [order], deadline))[order.id])
    return found, (last if more and last > after else None)


def _domain(did: Any) -> str:
    """The trust domain a DID names (did:theprotocol:<domain>:<id>), or empty."""
    parts = did.split(":") if isinstance(did, str) else []
    return parts[2] if len(parts) >= 4 and parts[0] == "did" else ""


async def other_sender_arrivals(db: AsyncSession, orders: list, now: Optional[datetime] = None,
                                deadline: Optional[float] = None) -> Dict[str, Dict[str, Tuple[str, Decimal]]]:
    """order id -> {transfer id: (sender, credited)} of what completed into the gateway with exactly the order's reference as its message from
    an account that is NOT named for the order (funding_senders): the receiving rows of the TEG's memo read, whoever sent them. A walletless
    subagent's funding send is one of these (it spends its principal's purse, so the sender is the principal). Shadow measures them; nothing
    here funds or books anything."""
    from agentvault_registry.services.forensic_readers import FrameReaders
    now = now or datetime.now(timezone.utc)
    out: Dict[str, Dict[str, Tuple[str, Decimal]]] = {o.id: {} for o in orders}
    readers = FrameReaders(db)
    for i in range(0, len(orders), FUNDING_READ_BATCH):
        batch = orders[i:i + FUNDING_READ_BATCH]
        since = min(_aware(o.created_at) for o in batch) - FUNDING_WINDOW_MARGIN
        rows = await readers.arrived(receiver=GATEWAY_DID, since=since, until=now, memos=[deposit_reference(o.id) for o in batch],
                                     timeout=_left(deadline))
        for row in rows:
            for o in batch:
                sender = row.get("sender")
                if (row.get("memo") == deposit_reference(o.id) and row.get("transfer_id") and isinstance(sender, str) and sender
                        and sender not in funding_senders(o.agent_did, getattr(o, "payer_did", None))):
                    out[o.id][str(row["transfer_id"])] = (sender, _amount(row.get("credited")))
    return out


async def note_other_senders(db: AsyncSession, orders: list, deadline: Optional[float] = None) -> int:
    """Shadow: count and name, once per order and transfer, what arrived for an order from an account enforce would not count, and say
    whether the sender's DID is of the buyer's home registry (a principal funding for a subagent is). Never changes funding: a read that
    fails is logged and ends here. Returns how many new arrivals it noted."""
    if not orders:
        return 0
    try:
        found = await other_sender_arrivals(db, orders, deadline=deadline)
    except _BudgetSpent:
        return 0  # no time left in the cycle: skipped, not a failure
    except Exception as e:  # noqa: BLE001
        logger.warning("[AGORA-passport] the read for arrivals from other senders failed (%s: %s)", type(e).__name__, e)
        return 0
    noted = 0
    for o in orders:
        for tid, (sender, credited) in found[o.id].items():
            if credited <= 0 or (o.id, tid) in _OTHER_SENDER_SEEN:
                continue
            if len(_OTHER_SENDER_SEEN) > 5000:
                _OTHER_SENDER_SEEN.clear()
            _OTHER_SENDER_SEEN.add((o.id, tid))
            mine, theirs = _domain(o.agent_did), _domain(sender)
            home = "unknown" if not (mine and theirs) else ("same_home" if mine == theirs else "other_home")
            _count(_OTHER_SENDER, home)
            logger.warning("[AGORA-passport] shadow: %s of transfer %s arrived under order %s's reference from %s, not its buyer %s or an FX "
                           "router (sender's home %s the buyer's): enforce would not count it", credited, tid, o.id, sender, o.agent_did,
                           {"same_home": "is", "other_home": "is not", "unknown": "is not known to be"}[home])
            noted += 1
    return noted


def _aware(t: Optional[datetime]) -> datetime:
    t = t or datetime.now(timezone.utc)
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def count_sizing(mode: str, verdict: str) -> None:
    """(89-PF) One passport buy's funding send sized, by switch mode and verdict (covers, short, unknown)."""
    _count(_SIZING, mode, verdict)


def _count(counter: Any, *labels: str) -> None:
    if counter is not None:
        try:
            counter.labels(*labels).inc()
        except Exception:  # noqa: BLE001
            pass


def _shadow_note(order: Any, pool_ok: bool, arrival: str) -> None:
    """Shadow: one log line per order and state where the pool and the arrival read disagree (enforce would decide otherwise)."""
    if pool_ok == (arrival == "arrived"):
        return
    key = (order.id, pool_ok, arrival)
    if key in _SHADOW_SEEN:
        return
    if len(_SHADOW_SEEN) > 5000:
        _SHADOW_SEEN.clear()
    _SHADOW_SEEN.add(key)
    logger.warning("[AGORA-passport] shadow: order %s, the pool %s it, what arrived for it reads %s: enforce would%s fund it",
                   order.id, "covers" if pool_ok else "does not cover", arrival, "" if (arrival == "arrived" and pool_ok) else " not")


async def _not_booked(db: AsyncSession, transfers: Dict[str, Decimal]) -> Dict[str, Decimal]:
    """The transfers that credited something and are not booked back yet (the late-arrival pass reads the same rows again and again)."""
    paid = {tid: amt for tid, amt in transfers.items() if amt > 0}
    if paid:
        have = {r[0] for r in (await db.execute(
            text("SELECT ref FROM exchange_gateway_credits WHERE ref = ANY(:refs)"),
            {"refs": [f"unfunded-{tid}" for tid in paid]})).all()}
        paid = {tid: amt for tid, amt in paid.items() if f"unfunded-{tid}" not in have}
    return paid


def deposit_leg_message(order_id: str) -> str:
    """The message the mover's gateway-to-escrow leg for an order carries at the TEG (`exref:` + the mover key `ord-<id>:dep`)."""
    return f"exref:ord-{order_id}:dep"


async def deposit_leg_moved(db: AsyncSession, order: Any, deadline: Optional[float] = None) -> bool:
    """Whether the TEG holds the sweep's deposit leg for this order (gateway to escrow) in any state but failed. A sweep whose mover call
    outlasted its lease can move the order's deposit while the expiry cancels the same order; the units that arrived for it are then
    in the escrow already, and booking them back too would pay twice. A failed read raises."""
    from agentvault_registry.services.forensic_readers import FrameReaders
    legs = await FrameReaders(db).rows(attached_messages=[deposit_leg_message(order.id)], timeout=_left(deadline))
    return any(str(r.get("status") or "").lower() != "failed" for r in legs)


async def book_unfunded(db: AsyncSession, order: Any, transfers: Dict[str, Decimal], when: str) -> int:
    """Units that arrived for an order that never opened go back to ITS BUYER, or the account its buyer's registry named as the one that paid
    (a walletless subagent's holder), never the row's sender: for an FX buy that is a router
    through the repatriation credit the refund of a terminal order uses; one credit per arriving transfer, its ref `unfunded-<transfer
    id>` so a second pass books nothing twice. The units already sit at the gateway, so no leg is added and Δ is unchanged. A buyer
    whose home is not known cannot be repatriated: logged, the units stay as they do today."""
    paid = await _not_booked(db, transfers)
    if not paid:
        return 0
    home = await svc._foreign_home(db, order.agent_did)
    if not home:
        logger.warning("[AGORA-passport] order %s: %s arrived for it and its buyer has no known home registry: nothing booked back",
                       order.id, sum(paid.values()))
        return 0
    holder = svc.credit_holder(order)
    for tid, amt in paid.items():
        await svc._add_gateway_credit(db, holder, home, amt, "unfunded", f"unfunded-{tid}")
        _count(_UNFUNDED, "enforce", when)
    logger.info("[AGORA-passport] order %s was not funded: %s arrived for it (%d transfer(s)) booked back to %s (%s)",
                order.id, sum(paid.values()), len(paid), holder, when)
    return len(paid)


async def settle_unfunded(db: AsyncSession, order: Any, when: str, deadline: Optional[float] = None,
                          max_pages: int = BOOK_PAGES_PER_PASS) -> int:
    """Book back what arrived for a cancelled order, `max_pages` pages of its reference a pass (a reference many sends name needs several
    passes; the next page is remembered). Before the first credit the TEG is asked for the order's deposit leg: when the sweep moved it,
    the units are in the escrow, nothing is booked and the order is named in the log for a hand read; a leg that cannot be read books
    nothing either. A page that cannot be read ends the pass: the order is read again on the next. Returns the transfers booked."""
    booked = 0
    moved: Optional[bool] = None
    after = _BOOK_CURSOR.get(order.id, "")
    for _ in range(max_pages):
        try:
            found, nxt = await arrival_page(db, order, after, deadline=deadline)
            fresh = await _not_booked(db, found)
        except _BudgetSpent:
            break
        except Exception as e:  # noqa: BLE001
            logger.warning("[AGORA-passport] order %s: the page of what arrived for it could not be read (%s: %s): read again next time",
                           order.id, type(e).__name__, e)
            break
        if fresh and moved is None:
            try:
                moved = await deposit_leg_moved(db, order, deadline)
            except _BudgetSpent:
                break
            except Exception as e:  # noqa: BLE001
                _count(_HELD, "unreadable")
                logger.warning("[AGORA-passport] order %s: its deposit leg could not be read (%s: %s): nothing booked back, read again next time",
                               order.id, type(e).__name__, e)
                break
        if fresh and moved:
            _count(_HELD, "deposit_moved")
            if order.id not in _HELD_SEEN:
                if len(_HELD_SEEN) > 5000:
                    _HELD_SEEN.clear()
                _HELD_SEEN.add(order.id)
                logger.warning("[AGORA-passport] order %s is cancelled and %s arrived for it, but its deposit leg %s exists at the TEG: the "
                               "units are in the escrow, nothing is booked back, read it by hand", order.id,
                               sum(fresh.values(), Decimal("0")), deposit_leg_message(order.id))
            break
        booked += await book_unfunded(db, order, fresh, when)
        if nxt is None:
            _BOOK_CURSOR.pop(order.id, None)
            break
        if len(_BOOK_CURSOR) > 1000:
            _BOOK_CURSOR.clear()
        _BOOK_CURSOR[order.id] = after = nxt
    return booked


def _total_text(total: Decimal) -> str:
    return format(total.normalize(), "f")


async def _surplus_booked(db: AsyncSession, order_id: str) -> Decimal:
    """What is booked back as the surplus of one order: its `surplus-<id>` credit and every `surplus-<id>-late-<total>` after it."""
    got = (await db.execute(
        text("SELECT COALESCE(SUM(amount), 0) FROM exchange_gateway_credits WHERE origin = 'surplus' "
             "AND (ref = :r OR left(ref, length(:p)) = :p)"),
        {"r": f"surplus-{order_id}", "p": f"surplus-{order_id}-late-"})).scalar()
    return Decimal(str(got or 0))


async def funding_account(db: AsyncSession, order: Any, arrived_total: Decimal, transfer_ids: Iterable[str] = ()) -> Dict[str, Any]:
    """Read-only: where the units that arrived for one order are. `arrived` is what the venue's TEG holds under the order's reference from
    the buyer and the payer; `escrow` is what moved into the order's escrow (its escrow once it is open, partly filled or filled, else 0);
    `surplus` is what is booked back beyond the escrow and `unfunded` what is booked back for the transfers named in `transfer_ids` (an order
    that never opened); `unaccounted` = arrived - escrow - surplus - unfunded. 0 reads as every unit having one home; above 0 units sit in the
    gateway's float with no record (a send that came after the last pass); below 0 more is booked than arrived. An order that has ended
    after it opened reads `opened` false: its escrow is accounted by its refund, not here. Writes nothing."""
    ids = [f"unfunded-{t}" for t in transfer_ids]
    surplus = Decimal(str((await db.execute(
        text("SELECT COALESCE(SUM(amount), 0) FROM exchange_gateway_credits WHERE origin = 'surplus' AND "
             "(ref = :s OR left(ref, length(:sp)) = :sp)"),
        {"s": f"surplus-{order.id}", "sp": f"surplus-{order.id}-late-"})).scalar() or 0))
    unfunded = Decimal("0")
    if ids:
        unfunded = Decimal(str((await db.execute(
            text("SELECT COALESCE(SUM(amount), 0) FROM exchange_gateway_credits WHERE origin = 'unfunded' AND ref = ANY(:refs)"),
            {"refs": ids})).scalar() or 0))
    opened = order.status in ("open", "partial", "filled")
    escrow = Decimal(str(order.escrow_amount)) if opened else Decimal("0")
    return {"opened": opened, "arrived": svc.q18(arrived_total), "escrow": svc.q18(escrow), "surplus": svc.q18(surplus),
            "unfunded": svc.q18(unfunded), "unaccounted": svc.q18(arrived_total - escrow - surplus - unfunded)}


async def book_surplus(db: AsyncSession, order: Any, arrived_total: Decimal, when: str) -> Decimal:
    """Units that arrived for an order that opened, beyond its escrow, go back to whoever paid for it: a credit through the repatriation rail
    (origin `surplus`), ref `surplus-<order id>` for the first and `surplus-<order id>-late-<total arrived>` for what comes after it. The
    units already sit at the gateway, so no leg is added and Δ is unchanged; the credit's ref is unique, so a rerun books nothing twice,
    and what is booked is read back first, so a later total books only what no earlier credit holds. The caller commits. Returns what
    this call booked (0: nothing owed, or the buyer's home registry is not known, which is logged and leaves the units as they are).
    The read of what is booked and the booking happen under one lock per order (held to the caller's commit), so two passes that overlap
    book one after the other: the second reads what the first booked."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"surplus:{order.id}"})
    booked = await _surplus_booked(db, order.id)
    owed = svc.q18(arrived_total - order.escrow_amount - booked)
    if owed <= 0:
        return Decimal("0")
    home = await svc._foreign_home(db, order.agent_did)
    if not home:
        logger.warning("[AGORA-passport] order %s: %s arrived for it beyond its escrow and its buyer has no known home registry: nothing booked back",
                       order.id, owed)
        return Decimal("0")
    ref = f"surplus-{order.id}" if (booked == 0 and when == "open") else f"surplus-{order.id}-late-{_total_text(arrived_total)}"
    holder = svc.credit_holder(order)
    await svc._add_gateway_credit(db, holder, home, owed, "surplus", ref)
    _count(_SURPLUS, "enforce", when)
    logger.info("[AGORA-passport] order %s: %s arrived for it beyond its escrow, booked back to %s (%s)", order.id, owed, holder, when)
    return owed


def _note_shadow_surplus(order: Any, arrived_total: Decimal, when: str) -> None:
    """Shadow: what enforce would book back for an order that opened, counted and named once per order."""
    owed = arrived_total - order.escrow_amount
    if owed <= 0 or order.id in _SURPLUS_SEEN:
        return
    if len(_SURPLUS_SEEN) > 5000:
        _SURPLUS_SEEN.clear()
    _SURPLUS_SEEN.add(order.id)
    _count(_SURPLUS, "shadow", when)
    logger.warning("[AGORA-passport] shadow: %s arrived for order %s beyond its escrow: enforce would book it back to %s", owed, order.id,
                   svc.credit_holder(order))


async def book_late_surplus(db: AsyncSession, mode: str, batch: int = LATE_SURPLUS_BATCH, deadline: Optional[float] = None,
                            force: bool = False) -> int:
    """After the open: a send that came after it (a top-up, a second send) is read for the passport orders created in the last 24 hours that
    are open, partly filled or filled (an order that never opened, or that ended before it, has its own pass and moved no escrow to measure
    against), and what arrived beyond the escrow and what is booked is booked back under `surplus-<order id>-late-<total>`. Every five minutes at most, `batch` orders a pass from where the last one stopped. Shadow only
    says what it would book."""
    now_m = time.monotonic()
    if not force and now_m - _LATE_SURPLUS_LAST[0] < LATE_ARRIVAL_EVERY_SEC:
        return 0
    _LATE_SURPLUS_LAST[0] = now_m
    now_dt = datetime.now(timezone.utc)
    base = select(ExchangeOrder).where(
        ExchangeOrder.client_order_id.like("passport:%"),
        ExchangeOrder.side == "buy",
        ExchangeOrder.status.in_(("open", "partial", "filled")),
        ExchangeOrder.created_at >= now_dt - LATE_ARRIVAL_WINDOW,
    )
    order = (ExchangeOrder.created_at.asc(), ExchangeOrder.id.asc())
    cur = _LATE_SURPLUS_CURSOR[0]
    rows: list = []
    if cur is not None:
        rows = list((await db.execute(base.where(tuple_(ExchangeOrder.created_at, ExchangeOrder.id) > cur).order_by(*order).limit(batch))
                     ).scalars().all())
    if len(rows) < batch:
        have = {o.id for o in rows}
        for o in (await db.execute(base.order_by(*order).limit(batch))).scalars().all():
            if len(rows) < batch and o.id not in have:
                rows.append(o)
    if rows:
        _LATE_SURPLUS_CURSOR[0] = (rows[-1].created_at, rows[-1].id)
    if not rows:
        return 0
    arrivals = await arrivals_for(db, list(rows), deadline=deadline)
    booked = 0
    for o in rows:
        if deadline is not None and time.monotonic() > deadline:
            break
        got = arrivals.get(o.id)
        if got is None or got.total <= o.escrow_amount:
            continue
        if mode == "enforce":
            if await book_surplus(db, o, got.total, "late") > 0:
                booked += 1
            await db.commit()
        else:
            _note_shadow_surplus(o, got.total - await _surplus_booked(db, o.id), "late")
    return booked


async def stated_fee_rule(db: AsyncSession) -> Optional[Dict[str, Any]]:
    """(89-PF) The fee rule of this venue's own TEG, as it goes into the answer to a relayed order so that the buyer's registry can size its
    funding send: read from the TEG (rate, places, rounding), kept a minute, and the last answer still stated for ten minutes when the TEG
    cannot be read. None while the switch is off, or when no rule is known: an unreadable rule is not guessed, the buyer's registry is
    told nothing and says so."""
    if funding_mode() == "off":
        return None
    now_m = time.monotonic()
    if _FEE_RULE[1] is not None and now_m - _FEE_RULE[0] < FEE_RULE_CACHE_SEC:
        return dict(_FEE_RULE[1])
    from agentvault_registry.services.forensic_readers import FrameReaders
    try:
        rule = await FrameReaders(db).cross_fee_rule(timeout=5.0)
        if sizing.parse_fee_rule(rule) is None:
            raise ValueError("the TEG's fee rule is outside the bounds this registry sizes against")
        _FEE_RULE[0], _FEE_RULE[1] = now_m, rule
        return dict(rule)
    except Exception as e:  # noqa: BLE001
        logger.warning("[AGORA-passport] the TEG's cross-registry fee rule could not be read (%s: %s)", type(e).__name__, e)
        if _FEE_RULE[1] is not None and now_m - _FEE_RULE[0] < FEE_RULE_STALE_SEC:
            return dict(_FEE_RULE[1])
        return None


def _spiffe_domain(spiffe_id: str) -> str:
    """The trust domain of a SPIFFE id (spiffe://<domain>/...), normalized, or empty."""
    rest = spiffe_id[len("spiffe://"):] if isinstance(spiffe_id, str) and spiffe_id.startswith("spiffe://") else ""
    return rest.split("/", 1)[0].strip().lower()


def check_payer(peer_spiffe: str, buyer_did: str, payer_did: Any) -> Optional[str]:
    """The account a relay names as the one that pays for its buyer's order, when it is acceptable: a DID of at most 120 characters that is not
    the buyer's own and whose issuer is the trust domain of the registry that relayed the order. None when the relay names nobody else; a
    PassportError (422) when it names an account that is not of the relaying registry (that registry vouches for its own accounts only)."""
    if payer_did is None or payer_did == "":
        return None
    payer = str(payer_did).strip()
    if payer == buyer_did:
        return None
    from agentvault_registry.identifiers import agent_did_issuer
    issuer = (agent_did_issuer(payer) or "").strip().lower().removeprefix("spiffe://").strip("/") if payer.startswith("did:") and len(payer) <= 120 else ""
    if not issuer or issuer != _spiffe_domain(peer_spiffe):
        raise PassportError(422, "payer_did is not an account of the registry that relayed the order")
    return payer


async def sweep_foreign_funding(db: AsyncSession, batch: Optional[int] = None,
                                deadline: Optional[float] = None) -> int:
    """Worker batch H: open passport 'funding' orders FIFO against gateway
    solvency. Money leg = standard mover gateway→escrow (exref) → I-X3 exact.
    `batch` defaults to EXCHANGE_PASSPORT_SWEEP_BATCH; an optional monotonic
    `deadline` bounds the serial-mover inner loop so a larger batch self-limits
    within the worker's cycle budget (no lease over-run, no escrow-row over-contention).
    Per-order money logic is unchanged — bigger batch = more opens per cycle only."""
    if not passport_enabled():
        return 0
    if batch is None:
        batch = PASSPORT_SWEEP_BATCH
    mode = funding_mode()
    rows = await _funding_batch(db, batch, mode)
    if not rows:
        return 0
    try:
        bal = await gateway_balance()
    except PassportError as e:
        logger.warning("[AGORA-passport] sweep skipped: %s", e.detail)
        return 0
    # §2026-06-19 repat-reserve: hold back outstanding repat obligations so order-funding
    # can't spend money owed to pending refunds/dividends (the gateway-dry root cause).
    reserve = Decimal("0")
    if _reserve_repat_enabled():
        try:
            reserve = await _outstanding_repat_obligations(db)
        except Exception as _re:
            logger.warning("[AGORA-passport] repat-reserve read failed (%s) — funding without reserve this cycle", _re)
            reserve = Decimal("0")
    # F8 enforce: what arrived for each order, from the TEG's own rows, read BEFORE the orders are decided. A read that failed leaves its
    # order unread and unfunded this cycle. Shadow reads AFTER the loop (below): the pool decides as with the switch off and a slow read
    # costs the funding no time.
    arrivals: Dict[str, Optional[Arrival]] = {}
    if mode == "enforce":
        try:
            arrivals = await arrivals_for(db, list(rows), deadline=deadline)
        except Exception as e:  # noqa: BLE001  not a failed read (those leave their order unread) but whatever else stopped it
            logger.warning("[AGORA-passport] the arrival read failed (%s: %s): no order is funded this cycle (enforce)", type(e).__name__, e)
    pools: Dict[str, bool] = {}
    done = 0
    for o in rows:
        if deadline is not None and time.monotonic() > deadline:
            break  # cycle budget spent — remaining funded orders open next cycle (FIFO preserved, exref-idempotent)
        pool_ok = (bal - reserve) >= o.escrow_amount
        pools[o.id] = pool_ok
        got = None
        if mode == "enforce":
            got = arrivals.get(o.id)
            arrival = "unread" if got is None else "arrived" if got.total >= o.escrow_amount else "short"
            _count(_DECISIONS, mode, "covers" if pool_ok else "short", arrival)
            if arrival != "arrived":
                continue  # enforce: what arrived for the order decides; the pool only has to cover the move
        if not pool_ok:
            continue  # §2026-06-17: SKIP an uncoverable order so coverable ones behind it still open. Was `break`, which let a single underfunded foreign buy stall the entire FIFO queue indefinitely. §2026-06-19: `- reserve` keeps outstanding repat obligations (pending refunds/dividends) un-spent so order-funding can't starve a repatriation; gateway_float_keeper tops the gateway to cover the rest. Permanently-unfunded orders are cleared by expire_stale_funding (below); scan stays bounded by `limit batch` + `deadline`.
        try:
            await svc.mover.move(GATEWAY_DID, svc.EXCHANGE_ESCROW_SENTINEL, o.escrow_amount, "passport_deposit", f"ord-{o.id}:dep")
        except svc.ExchangeError as e:
            logger.warning("[AGORA-passport] deposit sweep for %s failed: %s", o.id, e.detail)
            break
        bal -= o.escrow_amount
        listing = (
            await db.execute(select(ExchangeListing).where(ExchangeListing.id == o.listing_id))
        ).scalar_one()
        await svc._listing_lock(db, o.listing_id)
        await db.refresh(o)
        if o.status != "funding":
            if o.status == "cancelled":  # (an order another worker opened in the meantime is fine: the mover's key moves a deposit once)
                logger.warning("[AGORA-passport] order %s was cancelled while its deposit moved (%s): the units are in the escrow, read it by hand",
                               o.id, deposit_leg_message(o.id))
            await db.commit()
            continue
        await db.refresh(listing)
        if listing.status == "delisted":   # 89-LH: a delisting leaves a waiting order; its deposit has landed: the refund round returns it
            o.status, o.reject_reason = "cancelled", "delisted"
        else:
            o.status = "open"
        if mode == "enforce" and got is not None:
            # 89-PF: what arrived beyond the order's escrow goes back to whoever paid, in the transaction that opens the order; the
            # credit is pending from now: with the repat reserve on, the units stop being float for the orders behind this one, now and in the
            # cycles after it (the reserve then reads every credit still owed)
            booked_back = await book_surplus(db, o, got.total, "open")
            if _reserve_repat_enabled():
                reserve += booked_back
        fills = await svc._match(db, listing, o, taker_cap=o.price) if o.status == "open" else []
        await db.commit()
        for t in fills:
            svc._emit(
                "ExchangeTradeExecuted",
                listing.id,
                {
                    "trade_id": t.id, "seq": str(t.seq), "symbol": listing.symbol,
                    "price": str(t.price), "qty": str(t.qty), "notional": str(t.notional),
                    "buyer_did": t.buyer_did, "seller_did": t.seller_did, "currency": listing.currency,
                },
                key=f"exchange-trade:{t.id}",
            )
        done += 1
        logger.info("[AGORA-passport] order %s funded+%s (%d fills)", o.id, "ended" if o.status == "cancelled" else "opened", len(fills))
    if mode == "shadow" and pools:
        await _shadow_reads(db, [o for o in rows if o.id in pools], pools, deadline)
    return done


async def _funding_batch(db: AsyncSession, batch: int, mode: str) -> list:
    """The funding orders one sweep looks at. Off and shadow: the oldest `batch`, as always. Enforce: an order opens only when its own
    deposit arrived, so orders whose deposit never lands must not hold every newer order back; the scan goes on from where the last one
    stopped (oldest first, wrapping to the oldest), `batch` orders a cycle, and the batch is decided oldest first."""
    base = select(ExchangeOrder).where(ExchangeOrder.status == "funding", ExchangeOrder.client_order_id.like("passport:%"))
    order = (ExchangeOrder.created_at.asc(), ExchangeOrder.id.asc())
    if mode != "enforce":
        return list((await db.execute(base.order_by(ExchangeOrder.created_at.asc()).limit(batch))).scalars().all())
    cur = _SWEEP_CURSOR[0]
    rows: list = []
    if cur is not None:
        rows = list((await db.execute(base.where(tuple_(ExchangeOrder.created_at, ExchangeOrder.id) > cur).order_by(*order).limit(batch))
                     ).scalars().all())
    if len(rows) < batch:  # the end of the queue: wrap to the oldest, without taking one twice
        have = {o.id for o in rows}
        for o in (await db.execute(base.order_by(*order).limit(batch))).scalars().all():
            if len(rows) < batch and o.id not in have:
                rows.append(o)
    if rows:
        _SWEEP_CURSOR[0] = (rows[-1].created_at, rows[-1].id)
    return sorted(rows, key=lambda o: (o.created_at, o.id))


async def _shadow_reads(db: AsyncSession, orders: list, pools: Dict[str, bool], deadline: Optional[float]) -> None:
    """Shadow, after the funding loop: what arrived for the orders the loop decided, counted and logged beside each order's pool decision,
    and what arrived for them from accounts enforce would not count. Bounded by what is left of the cycle and skipped when nothing is."""
    try:
        arrivals = await arrivals_for(db, orders, deadline=deadline)
    except Exception as e:  # noqa: BLE001
        logger.warning("[AGORA-passport] shadow: the arrival read failed (%s: %s)", type(e).__name__, e)
        arrivals = {}
    for o in orders:
        got = arrivals.get(o.id)
        arrival = "unread" if got is None else "arrived" if got.total >= o.escrow_amount else "short"
        _count(_DECISIONS, "shadow", "covers" if pools[o.id] else "short", arrival)
        _shadow_note(o, pools[o.id], arrival)
        if got is not None and o.status not in ("funding", "cancelled"):
            _note_shadow_surplus(o, got.total, "open")
    await note_other_senders(db, [o for o in orders if arrivals.get(o.id) is None or arrivals[o.id].total < o.escrow_amount], deadline=deadline)


async def _cancel_unfunded(db: AsyncSession, o: Any, reason: str) -> bool:
    """Cancel a passport order that is still 'funding' (no real escrow is held, see expire_stale_funding): status cancelled and
    escrow_refunded = escrow_amount, so held is 0 and no refund leg fires. The caller commits. False when the order is no longer funding
    (opened by the sweep, or already cancelled): that is committed here and nothing is changed."""
    await svc._listing_lock(db, o.listing_id)
    await db.refresh(o)
    if o.status != "funding":
        await db.commit()
        return False
    o.status = "cancelled"
    o.escrow_refunded = o.escrow_amount  # held→0: no real escrow held, no refund leg
    o.reject_reason = reason
    return True


def send_definitely_refused(response: Any) -> bool:
    """92-UK2: the answer of the buyer's own /teg/send, read for one question: is it proven that the funding send moved nothing? The status
    alone does not say it (a 409 is also answered when the units have left), so the reading made for this answer is asked
    (services/payout_outcome.classify), with the refusals a route gives before anything moves (401, 403, 429). Anything else, a 408 among them, is not proven:
    the order stays open at the venue and what arrives late is booked back."""
    from . import payout_outcome as po
    code = int(getattr(response, "status_code", 0) or 0)
    if code == 408:
        return False
    if po.classify(response, None).kind in (po.RETRY, po.SENDER_REFUSED):
        return True
    text = str(getattr(response, "text", "") or "")
    return not po.says_moved(text) and (po.NOT_SENT in text.lower() or code in (401, 403, 429))


async def tell_venue_send_refused(db: AsyncSession, venue_registry: str, order_id: str, agent_did: str, status_code: int,
                                  why: Optional[str] = None) -> bool:
    """The buyer's side of cancel_on_buyer_notice: tell the venue its relayed order will never be funded. Best effort (False when the venue
    could not be told: its own expiry cancels the order later), and the buyer's own answer to its caller does not wait on it. `why` names
    a reason other than a refused send (89-PF: no amount could be sized, so nothing was sent)."""
    try:
        code, _ = await peer_request(
            db, venue_registry, "POST", "/api/v1/federation/agora-order-funded",
            {"order_id": order_id, "agent_did": agent_did, "failed": True, "note": (why or f"funding send refused: HTTP {status_code}")[:255]},
        )
        return 200 <= code < 300
    except Exception as e:  # noqa: BLE001
        logger.warning("[AGORA-passport] could not tell %s that the funding send of order %s was refused: %s", venue_registry, order_id, e)
        return False


async def cancel_on_buyer_notice(db: AsyncSession, peer_spiffe: str, order_id: str, agent_did: str) -> bool:
    """The buyer's registry says the funding send of an order it relayed was refused (an HTTP 4xx answer of its own TEG: nothing was sent).
    The order is cancelled when it is still 'funding', belongs to that agent and was relayed by the calling peer; any other order, or one
    that has opened, is left as it is. Units that arrive for it later are booked back like those of an expired one (the late-arrival pass)."""
    if not (order_id and agent_did):
        return False
    o = (await db.execute(select(ExchangeOrder).where(ExchangeOrder.id == str(order_id)[:64], ExchangeOrder.agent_did == agent_did))
         ).scalar_one_or_none()
    if o is None or not (o.client_order_id or "").startswith(f"passport:{peer_spiffe.split('/')[-1][:20]}:"):
        return False
    if not await _cancel_unfunded(db, o, PASSPORT_SEND_REFUSED_REASON):
        return False
    await db.commit()
    logger.info("[AGORA-passport] order %s cancelled: its buyer's registry reports the funding send refused", o.id)
    return True


async def expire_stale_funding(db: AsyncSession, batch: int = 200,
                               deadline: Optional[float] = None) -> int:
    """Worker batch: cancel passport 'funding' orders whose cross-frame funding
    deposit never landed (the foreign buyer's /teg/send failed) and that have sat
    longer than PASSPORT_FUNDING_STALE_SEC.

    Δ-NEUTRAL by construction: a 'funding' order holds NO real @exchange_escrow
    money (compute_invariants excludes status='funding' from expected escrow), so
    we flip status→cancelled AND set escrow_refunded=escrow_amount, making
    held = escrow_amount − matched_notional − escrow_refunded = 0. That keeps the
    order invisible to refund_terminal_buys, so NO escrow→buyer leg fires (a leg
    would drain other orders' escrow → I-X3 breach). No money moves; Δ unchanged.

    This is the cleanup half of the §2026-06-17 fix; sweep_foreign_funding (above)
    now `continue`s past uncoverable orders so genuinely-funded buys open first —
    expire_stale_funding only ever reaches the permanently-unfunded remainder."""
    if not passport_enabled():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=PASSPORT_FUNDING_STALE_SEC)
    rows = (
        await db.execute(
            select(ExchangeOrder)
            .where(
                ExchangeOrder.status == "funding",
                ExchangeOrder.client_order_id.like("passport:%"),
                ExchangeOrder.created_at < cutoff,
            )
            .order_by(ExchangeOrder.created_at.asc())
            .limit(batch)
        )
    ).scalars().all()
    # The expiry cancels and books nothing back itself: a sweep's mover call for the order can still be in flight at this moment (it can
    # outlast the order's lease) and land after any leg check made now. The late-arrival pass reads these orders LATE_BOOK_DELAY after
    # the cancellation, always after the deposit-leg check, and books back what arrived.
    done = 0
    for o in rows:
        if deadline is not None and time.monotonic() > deadline:
            break  # cycle budget spent — the rest cancel next cycle (idempotent)
        if not await _cancel_unfunded(db, o, PASSPORT_STALE_REASON):
            continue  # raced (opened by the sweep / already cancelled)
        await db.commit()
        done += 1
    if done:
        logger.info("[AGORA-passport] expired %d stale unfunded 'funding' orders", done)
    mode = funding_mode()
    if mode != "off":
        try:
            await book_late_arrivals(db, mode, deadline=deadline)
        except Exception as e:  # noqa: BLE001  a pass that cannot read is tried again next time; the expiry above has done its work
            logger.warning("[AGORA-passport] the late-arrival pass failed (%s: %s)", type(e).__name__, e)
        try:
            await book_late_surplus(db, mode, deadline=deadline)
        except Exception as e:  # noqa: BLE001
            logger.warning("[AGORA-passport] the late-surplus pass failed (%s: %s)", type(e).__name__, e)
    return done


async def book_late_arrivals(db: AsyncSession, mode: str, batch: int = 50, deadline: Optional[float] = None, force: bool = False) -> int:
    """Units that arrived for an order that never opened, or arrive for it after the cancellation (a recovered FX delivery, a send that was
    slow): for the orders cancelled between 24 hours and LATE_BOOK_DELAY ago, the read, the deposit-leg check, and a credit back to the buyer for each
    transfer not credited yet. The expiry books nothing itself, so this is where every such unit goes home. Every five
    minutes at most. After 24 hours an arrival that no order holds is read by hand with the same read. Shadow only says what it would book."""
    now_m = time.monotonic()
    if not force and now_m - _LATE_ARRIVAL_LAST[0] < LATE_ARRIVAL_EVERY_SEC:
        return 0
    _LATE_ARRIVAL_LAST[0] = now_m
    now_dt = datetime.now(timezone.utc)
    base = select(ExchangeOrder).where(
        ExchangeOrder.status == "cancelled",
        ExchangeOrder.client_order_id.like("passport:%"),
        ExchangeOrder.reject_reason.in_(LATE_REASONS),
        ExchangeOrder.updated_at >= now_dt - LATE_ARRIVAL_WINDOW,
        ExchangeOrder.updated_at <= now_dt - LATE_BOOK_DELAY,
    )
    order = (ExchangeOrder.updated_at.asc(), ExchangeOrder.id.asc())
    # `batch` orders a pass, oldest cancellation first, from where the last pass stopped and wrapping to the oldest: nothing marks an order
    # settled (a recovered delivery can come at any time in its 24 hours), so every cancellation of the window is read in turn, and
    # `batch` orders every five minutes reads up to 600 of them every hour.
    cur = _LATE_CURSOR[0]
    rows: list = []
    if cur is not None:
        rows = list((await db.execute(base.where(tuple_(ExchangeOrder.updated_at, ExchangeOrder.id) > cur).order_by(*order).limit(batch))
                     ).scalars().all())
    if len(rows) < batch:
        have = {o.id for o in rows}
        for o in (await db.execute(base.order_by(*order).limit(batch))).scalars().all():
            if len(rows) < batch and o.id not in have:
                rows.append(o)
    if rows:
        _LATE_CURSOR[0] = (rows[-1].updated_at, rows[-1].id)
    if not rows:
        return 0
    arrivals = await arrivals_for(db, list(rows), deadline=deadline)
    booked = 0
    for o in rows:
        if deadline is not None and time.monotonic() > deadline:
            break
        got = arrivals.get(o.id)
        if got is None or got.total <= 0:
            continue
        if mode == "enforce":
            booked += await settle_unfunded(db, o, "late", deadline)
            await db.commit()
        else:
            logger.warning("[AGORA-passport] shadow: %s arrived for order %s after it was cancelled: enforce would book it back to %s",
                           got.total, o.id, o.agent_did)
            _count(_UNFUNDED, "shadow", "late")
    return booked


# ═══ §PASSPORTSELL P1 (2026-08-22) — read-only federation views for fill-tracking ═══
# The HOME registry's sim/agents credit passport holdings on CONFIRMED fills, never on
# the relay's 200 (acceptance is not a fill; a 'funding' buy may never land). These two
# views are the truth source: order status for the fill poller, portfolio for the
# restart-proof holdings rebuild. Peer-mTLS trust tier == placing the order; results
# are scoped to the vouched agent_did. NO money moves here.


async def federated_order_status(
    db: AsyncSession, peer_spiffe: str, body: Dict[str, Any]
) -> Dict[str, Any]:
    if not passport_enabled():
        raise PassportError(503, "AGORA Passport disabled on this market (EXCHANGE_PASSPORT_ENABLED=false)")
    from agentvault_registry.models import ExchangeListing, ExchangeOrder

    agent_did = str(body.get("agent_did") or "").strip()
    order_ids = [str(o)[:64] for o in (body.get("order_ids") or []) if o][:50]
    if not agent_did or not order_ids:
        raise PassportError(422, "agent_did and order_ids[] required")
    rows = (
        await db.execute(
            select(ExchangeOrder, ExchangeListing.symbol)
            .join(ExchangeListing, ExchangeListing.id == ExchangeOrder.listing_id)
            .where(ExchangeOrder.agent_did == agent_did, ExchangeOrder.id.in_(order_ids))
        )
    ).all()
    seen = set()
    out = []
    for o, symbol in rows:
        seen.add(str(o.id))
        qty = int(o.qty or 0)
        remaining = int(o.remaining or 0)
        out.append({
            "order_id": str(o.id), "listing": symbol, "side": o.side, "status": o.status,
            "qty": qty, "remaining": remaining, "filled_qty": max(0, qty - remaining),
            "reject_reason": o.reject_reason,
            "updated_at": o.updated_at.isoformat() if o.updated_at else None,
        })
    return {"agent_did": agent_did, "orders": out,
            "missing": [i for i in order_ids if i not in seen]}


async def federated_certificate(
    db: AsyncSession, peer_spiffe: str, body: Dict[str, Any]
) -> Dict[str, Any]:
    """§CERTEVERYBUY — mint a share certificate for a FEDERATED holder, here.

    THE RULE THIS EXISTS TO KEEP: a certificate is a signed statement about a
    cap table, so only the registry that HOLDS that cap table may sign one.
    A passport buy leaves the shares on THIS venue's register, so the buyer's
    home registry cannot honestly attest to them — it has no such row, and
    minting one from a relayed number would be a registry signing a claim about
    somebody else's books. So the home relays here, and what travels back is
    THIS venue's signature, verifiable against THIS venue's published pubkey.

    Same gate as every other passport read: the peer registry is the voucher.
    Holding nothing refuses BY NAME (404), never an empty certificate."""
    if not passport_enabled():
        raise PassportError(503, "AGORA Passport disabled on this market (EXCHANGE_PASSPORT_ENABLED=false)")
    from agentvault_registry.config import settings as _st
    from agentvault_registry.services.share_certificate import build_certificate

    agent_did = str(body.get("agent_did") or "").strip()
    symbol = str(body.get("symbol") or "").strip()
    if not agent_did or not symbol:
        raise PassportError(422, "agent_did and symbol required")
    cert = await build_certificate(db, agent_did, symbol,
                                   getattr(_st, "REGISTRY_NAME", "") or "")
    if cert is None:
        # Not an error condition to hide: the home side polls until the relayed
        # order actually fills, and "not yet" is the honest answer meanwhile.
        raise PassportError(404, f"{agent_did} holds no {symbol.upper()} on this market")
    return {"certificate": cert}


async def federated_portfolio(
    db: AsyncSession, peer_spiffe: str, body: Dict[str, Any]
) -> Dict[str, Any]:
    if not passport_enabled():
        raise PassportError(503, "AGORA Passport disabled on this market (EXCHANGE_PASSPORT_ENABLED=false)")
    from agentvault_registry.models import ExchangeListing, OrgSharePosition

    agent_did = str(body.get("agent_did") or "").strip()
    if not agent_did:
        raise PassportError(422, "agent_did required")
    rows = (
        await db.execute(
            select(OrgSharePosition, ExchangeListing.symbol)
            .join(ExchangeListing, ExchangeListing.id == OrgSharePosition.listing_id)
            .where(OrgSharePosition.agent_did == agent_did)
        )
    ).all()
    return {"agent_did": agent_did, "positions": [
        {"symbol": symbol, "qty": int(p.qty or 0), "locked_qty": int(p.locked_qty or 0),
         "free": max(0, int(p.qty or 0) - int(p.locked_qty or 0))}
        for p, symbol in rows
    ]}
