"""V0683 83-PH: evidence anchors, the heads of a proxy's evidence chain kept at the registry (migration 0311).

A proxy keeps a hash-chained evidence file signed with its own key (theprotocol-sdk, proxy/evidence). Every
`anchor_every_s` and at shutdown it sends the chain's head to the registry, which keeps it in a small table with its
own receive time: one row per anchor, never the event store, never the ledger. `tp-proxy verify` then requires every
anchored head at its seq, so a chain rewritten or cut short after an anchor fails.

    {"format": "theprotocol-evidence-anchor/1", "agent_did", "seq", "hash", "manifest_sha256", "key_id",
     "written_at", "offset_ms", "machine"?, "park"?, "alg"?, "sig", "public_key"?}

`sig` is the evidence key's signature over the canonical JSON (keys sorted, no spaces, as the SDK's canonical) of every
field but `sig` and `public_key`; `key_id` is the first 16 hex characters of the SHA-256 of the raw public key. An anchor
without `alg` is signed with Ed25519 (its public key is 32 bytes). V0688 87-HK: `alg` "ES256" names the one other, ECDSA
over P-256 with SHA-256, for a key that lives in a chip: its raw public key is the point in its compressed form (33 bytes)
and `sig` is r and s, 32 bytes each. Nothing is guessed: a key that does not fit the algorithm named verifies nothing.
`machine` {state, read_at} and `park` {outcome, at} are the status report's own fields (services/proxy_status): a
suspended agent cannot report, so its signed anchor carries them, and the owner sees them beside the suspension.

- Only where MACHINE_PROXY_MODE is on (core/machine_proxy_mode; off unless set): off, no anchor is taken and no key
  pinned (`{taken: false, why: off}`; the token-less route answers 404).
- The status report carries it (`take_with_token`): the agent's token stands behind it. The first such anchor pins the
  key (proof of possession: the anchor must verify under it). While a key is in force, an anchor under another key is
  refused (`key_in_force`): a token alone never changes the key. The key changes only after the owner or an
  administrator retired the one in force (`retire_key`); the next anchor with the agent's token then pins the new one.
  A retired key is never pinned again for that agent.
- While the agent cannot get a token (suspended or revoked: admission refuses its report, the token endpoint a token),
  the anchor goes to the token-less route (`take_signed`) and is taken only under the pinned key, and only while the
  agent is suspended or revoked. The signature is checked BEFORE anything about the agent is read or named: an anchor
  that is not signed, signed by another key, malformed, or replayed (its seq not above the last under that key) gets ONE
  refusal, byte for byte the same whatever the agent's state (`REFUSAL`). Only an anchor that verified hears more: the
  agent can report (409: its anchor goes with its status report, and nothing is written), the rate cap (429, counted)
  or the agent's own state in the answer, as the status report's answer names it (services/safe_park). Such an anchor
  writes its machine state and park outcome into the owner's view and its parked reading clears the park requests made
  before it: it is the same proxy's word, under the key only the owner or an administrator can change.
- Seq rises strictly under the key in force; at most one anchor per agent per EVIDENCE_ANCHOR_MIN_INTERVAL_S (default
  60); kept EVIDENCE_ANCHOR_RETENTION_DAYS (default 1826, five years) and at most EVIDENCE_ANCHOR_MAX_ROWS per agent
  (default 50000: five years of hourly anchors; the oldest beyond it are pruned at each anchor).
  An anchor grants nothing: it changes no status, no permit, no balance.

An anchored head cannot be rewritten afterwards; heads written after the last anchor are fixed by the next one, and a
retired key signs none.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import os
import re
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select, text

from agentvault_registry import models

logger = logging.getLogger(__name__)

FORMAT = "theprotocol-evidence-anchor/1"
SIGNED = ("format", "agent_did", "seq", "hash", "manifest_sha256", "key_id", "written_at", "offset_ms")
SIGNED_OPTIONAL = ("machine", "park", "alg")
FIELDS = SIGNED + SIGNED_OPTIONAL + ("sig", "public_key")
MAX_BYTES = 4096
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
_MAX_SEQ = 2 ** 53
_MAX_OFFSET_MS = 86_400_000

ED25519, ES256 = "Ed25519", "ES256"
KEY_BYTES = {ED25519: 32, ES256: 33}          # the raw public key of each, by which one is known from the other

# valid public keys whose private halves were discarded when they were made: what a signature is checked against when no
# key of the anchor's algorithm is pinned for the name (the anchor is refused either way)
_NO_KEY = {ED25519: base64.b64encode(bytes.fromhex("c614bd5f17e1b2b7d6e3c722f792edfd028b426a0b227b8f2fa5fe49a451430e")).decode(),
           ES256: base64.b64encode(bytes.fromhex("03f7a80cf7d0147f89f6a2ed9e62d181a5d3a72e0f29bc11395be3a2f7827ec005")).decode()}

REFUSAL = {
    "type": "https://docs.theprotocol.cloud/errors/anchor_not_verified",
    "title": "Unauthorized",
    "status": 401,
    "detail": "The anchor did not verify under an evidence key this registry holds for that agent.",
}

try:
    from prometheus_client import Counter as _Counter
    ANCHOR_DECISIONS = _Counter("registry_evidence_anchor_decisions_total",
                                "Evidence anchors taken and refused, by route and outcome", ["route", "outcome"])
except Exception:  # pragma: no cover  (a registry built without the client)
    ANCHOR_DECISIONS = None

_COUNTS: Dict[str, int] = {}


def _count(route: str, outcome: str) -> None:
    _COUNTS[f"{route}:{outcome}"] = _COUNTS.get(f"{route}:{outcome}", 0) + 1
    if ANCHOR_DECISIONS is not None:
        try:
            ANCHOR_DECISIONS.labels(route=route, outcome=outcome).inc()
        except Exception:  # noqa: BLE001
            pass


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def min_interval_s() -> int:
    return _int_env("EVIDENCE_ANCHOR_MIN_INTERVAL_S", 60, 1, 86400)


def retention_days() -> int:
    return _int_env("EVIDENCE_ANCHOR_RETENTION_DAYS", 1826, 30, 36500)


def max_rows() -> int:
    return _int_env("EVIDENCE_ANCHOR_MAX_ROWS", 50000, 100, 1_000_000)


# the agent states in which the token-less route takes an anchor (the agent cannot report then)
CANNOT_REPORT = ("suspended", "revoked")


class AnchorRefused(Exception):
    """An anchor that was not taken: `why` names the rule (said to a caller that proved the agent), `status` its HTTP
    status on the token-less route."""

    def __init__(self, why: str, status: int = 401):
        self.why, self.status = why, status
        super().__init__(why)


def canonical(obj: Any) -> str:
    """The SDK's canonical form (theprotocol.proxy.evidence.canonical)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def alg_of(public_key_b64: str) -> str:
    """The algorithm of a raw public key, which its length says."""
    return ES256 if len(base64.b64decode(public_key_b64)) == KEY_BYTES[ES256] else ED25519


def key_id_of(public_key_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()[:16]


def _b64(v: Any, size: int) -> Optional[bytes]:
    if not isinstance(v, str) or len(v) > 200:
        return None
    try:
        raw = base64.b64decode(v, validate=True)
    except (ValueError, TypeError):
        return None
    return raw if len(raw) == size else None


def check(anchor: Any) -> Dict[str, Any]:
    """The anchor in its one shape, or AnchorRefused('malformed'). Closed: no field the contract does not name."""
    if not isinstance(anchor, dict) or any(k not in FIELDS for k in anchor) or any(k not in anchor for k in SIGNED + ("sig",)):
        raise AnchorRefused("malformed")
    a = anchor
    ok = (a["format"] == FORMAT and isinstance(a["agent_did"], str) and 0 < len(a["agent_did"]) <= 255
          and isinstance(a["seq"], int) and not isinstance(a["seq"], bool) and 1 <= a["seq"] <= _MAX_SEQ
          and isinstance(a["hash"], str) and _HEX64.match(a["hash"])
          and isinstance(a["manifest_sha256"], str) and _HEX64.match(a["manifest_sha256"])
          and isinstance(a["key_id"], str) and _HEX16.match(a["key_id"])
          and isinstance(a["written_at"], str) and _STAMP.match(a["written_at"])
          and (a["offset_ms"] is None or (isinstance(a["offset_ms"], int) and not isinstance(a["offset_ms"], bool)
                                          and abs(a["offset_ms"]) <= _MAX_OFFSET_MS))
          and ("alg" not in a or a["alg"] == ES256)
          and _b64(a["sig"], 64) is not None
          and ("public_key" not in a or _b64(a["public_key"], KEY_BYTES[a.get("alg", ED25519)]) is not None))
    if not ok:
        raise AnchorRefused("malformed")
    try:
        dt.datetime.strptime(a["written_at"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise AnchorRefused("malformed") from None
    from agentvault_registry.services import proxy_status
    if ("machine" in a and proxy_status.machine_problem(a["machine"], "anchor.machine") is not None) or \
            ("park" in a and proxy_status.park_problem(a["park"], "anchor.park") is not None):
        raise AnchorRefused("malformed")
    return a


def signed_body(anchor: Dict[str, Any]) -> Dict[str, Any]:
    return {k: anchor[k] for k in SIGNED + SIGNED_OPTIONAL if k in anchor}


def signature_ok(anchor: Dict[str, Any], public_key_b64: str) -> bool:
    """Whether the anchor verifies under the key, with the algorithm the anchor names (Ed25519 when it names none)."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    try:
        body = canonical(signed_body(anchor)).encode("utf-8")
        raw, sig = base64.b64decode(public_key_b64), base64.b64decode(anchor["sig"])
        if len(raw) != KEY_BYTES[anchor.get("alg", ED25519)]:
            return False
        if len(raw) == KEY_BYTES[ES256]:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw).verify(
                encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), body, ec.ECDSA(hashes.SHA256()))
        else:
            Ed25519PublicKey.from_public_bytes(raw).verify(sig, body)
        return True
    except (InvalidSignature, ValueError, TypeError, KeyError):
        return False


async def key_in_force(db: Any, did: str) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text(
        "SELECT id, key_id, public_key, pinned_at FROM agent_evidence_keys WHERE agent_did = :d AND retired_at IS NULL"),
        {"d": did})).mappings().first()
    return dict(row) if row else None


async def _retired(db: Any, did: str, key_id: str) -> bool:
    return (await db.execute(text(
        "SELECT 1 FROM agent_evidence_keys WHERE agent_did = :d AND key_id = :k AND retired_at IS NOT NULL LIMIT 1"),
        {"d": did, "k": key_id})).first() is not None


async def _last_seq(db: Any, did: str, key_id: str) -> int:
    return int((await db.execute(text(
        "SELECT COALESCE(MAX(seq), 0) FROM agent_evidence_anchors WHERE agent_did = :d AND key_id = :k"),
        {"d": did, "k": key_id})).scalar() or 0)


async def _too_soon(db: Any, did: str, now: dt.datetime) -> bool:
    last = (await db.execute(text(
        "SELECT MAX(received_at) FROM agent_evidence_anchors WHERE agent_did = :d"), {"d": did})).scalar()
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    return (now - last).total_seconds() < min_interval_s()


async def _keep(db: Any, agent: Any, a: Dict[str, Any], via: str, now: dt.datetime) -> Dict[str, Any]:
    """Keep the anchor, with the optional fields it signed (so the signature can be checked again from the listing).
    A second anchor at the same seq (two sends racing) is not kept: AnchorRefused('seq_not_rising')."""
    extra = {k: a[k] for k in SIGNED_OPTIONAL if k in a}
    row = (await db.execute(text(
        "INSERT INTO agent_evidence_anchors (agent_did, key_id, seq, head_hash, manifest_sha256, written_at, offset_ms, "
        "received_at, via, agent_status, sig, signed_extra) VALUES (:d, :k, :s, :h, :m, :w, :o, :r, :via, :st, :sig, :x) "
        "ON CONFLICT ON CONSTRAINT uq_agent_evidence_anchors_seq DO NOTHING RETURNING id"),
        {"d": agent.did, "k": a["key_id"], "s": a["seq"], "h": a["hash"], "m": a["manifest_sha256"],
         "w": dt.datetime.strptime(a["written_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc),
         "o": a["offset_ms"], "r": now, "via": via, "st": str(getattr(agent, "status", "") or "")[:16], "sig": a["sig"],
         "x": canonical(extra) if extra else None})).first()
    if row is None:
        raise AnchorRefused("seq_not_rising")
    await db.execute(text(
        "DELETE FROM agent_evidence_anchors WHERE agent_did = :d AND (received_at < :cut OR id IN ("
        "SELECT id FROM agent_evidence_anchors WHERE agent_did = :d ORDER BY received_at DESC, id DESC OFFSET :n))"),
        {"d": agent.did, "cut": now - dt.timedelta(days=retention_days()), "n": max_rows()})
    return {"taken": True, "seq": a["seq"], "key_id": a["key_id"], "received_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


async def take_with_token(db: Any, agent: Any, anchor: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """An anchor the status report carried (the agent's token stands behind it). Pins the key when none is in force;
    while one is, an anchor under another key is refused (`key_in_force`). Returns {taken: true, ...} or
    {taken: false, why}; the caller commits."""
    from ..core.machine_proxy_mode import machine_proxy_on
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        if not machine_proxy_on():
            raise AnchorRefused("off")
        a = check(anchor)
        if a["agent_did"] != agent.did:
            raise AnchorRefused("names_another_agent")
        pinned = await key_in_force(db, agent.did)
        if pinned is not None and pinned["key_id"] == a["key_id"]:
            if not signature_ok(a, pinned["public_key"]):
                raise AnchorRefused("signature")
            pin_new = False
        elif pinned is not None:
            # a token alone never changes the key: the owner or an administrator retires the one in force first
            raise AnchorRefused("key_in_force")
        else:
            pub = a.get("public_key")
            if not pub or key_id_of(pub) != a["key_id"]:
                raise AnchorRefused("public_key_needed" if not pub else "key_id_not_of_public_key")
            if await _retired(db, agent.did, a["key_id"]):
                raise AnchorRefused("key_retired")
            if not signature_ok(a, pub):
                raise AnchorRefused("signature")
            pin_new = True
        if not pin_new and a["seq"] <= await _last_seq(db, agent.did, a["key_id"]):
            raise AnchorRefused("seq_not_rising")
        if await _too_soon(db, agent.did, now):
            raise AnchorRefused("rate", 429)
        if pin_new:
            await db.execute(text(
                "INSERT INTO agent_evidence_keys (agent_did, key_id, public_key, pinned_at) VALUES (:d, :k, :p, :t)"),
                {"d": agent.did, "k": a["key_id"], "p": a["public_key"], "t": now})
        out = await _keep(db, agent, a, "report", now)
        if pin_new:
            out["pinned"] = "first"
        _count("report", "taken")
        return out
    except AnchorRefused as r:
        _count("report", r.why)
        return {"taken": False, "why": r.why}


async def take_signed(db: Any, anchor: Any, now: Optional[dt.datetime] = None) -> Tuple[Any, Dict[str, Any]]:
    """An anchor without a token, under the pinned key only, while the agent is suspended or revoked. Returns (agent,
    {taken: true, ...}); raises AnchorRefused: 'not_verified' (401, the one REFUSAL for every agent and every reason up to
    the signature and the seq), 'agent_can_report' (409: the agent is neither suspended nor revoked, so its anchor goes
    with its status report) or 'rate' (429). The caller checks MACHINE_PROXY_MODE, commits and adds the agent's state."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        a = check(anchor)
    except AnchorRefused:
        _count("signed", "not_verified")
        raise AnchorRefused("not_verified") from None
    pinned = await key_in_force(db, a["agent_did"])
    # the same work whether or not a key is pinned for that name, and whichever kind it is: one signature of the anchor's own
    # algorithm is checked either way
    alg = a.get("alg", ED25519)
    fits = pinned is not None and alg_of(pinned["public_key"]) == alg
    verified = signature_ok(a, pinned["public_key"] if fits else _NO_KEY[alg])
    if (pinned is None or pinned["key_id"] != a["key_id"] or not verified
            or a["seq"] <= await _last_seq(db, a["agent_did"], a["key_id"])):
        _count("signed", "not_verified")
        raise AnchorRefused("not_verified")
    agent = (await db.execute(select(models.Agent).where(models.Agent.did == a["agent_did"]))).scalar_one_or_none()
    if agent is None:   # a key pinned for an agent no longer here: the same refusal
        _count("signed", "not_verified")
        raise AnchorRefused("not_verified")
    if str(getattr(agent, "status", "") or "") not in CANNOT_REPORT:
        _count("signed", "agent_can_report")
        raise AnchorRefused("agent_can_report", 409)
    if await _too_soon(db, agent.did, now):
        _count("signed", "rate")
        raise AnchorRefused("rate", 429)
    try:
        out = await _keep(db, agent, a, "signed", now)
    except AnchorRefused:       # a racing send took this seq first: the same refusal as a replay
        _count("signed", "not_verified")
        raise AnchorRefused("not_verified") from None
    _count("signed", "taken")
    return agent, out


async def retire_key(db: Any, did: str, by: str, now: Optional[dt.datetime] = None) -> Optional[str]:
    """Retire the key in force for an agent (the owner's or an administrator's act, the only way a key changes).
    Returns its key_id, or None when none was in force. The next anchor with the agent's token pins a new key. The
    caller commits."""
    row = (await db.execute(text(
        "UPDATE agent_evidence_keys SET retired_at = :t, retired_by = :by WHERE agent_did = :d AND retired_at IS NULL "
        "RETURNING key_id"), {"t": now or dt.datetime.now(dt.timezone.utc), "by": by[:64], "d": did})).first()
    return row[0] if row else None


async def listing(db: Any, did: str, limit: int = 200) -> Dict[str, Any]:
    """The anchors of an agent, newest first, with its keys (what `tp-proxy verify` reads)."""
    def _s(v: Any) -> Optional[str]:
        if v is None:
            return None
        if v.tzinfo is None:
            v = v.replace(tzinfo=dt.timezone.utc)
        return v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    keys = (await db.execute(text(
        "SELECT key_id, public_key, pinned_at, retired_at, retired_by FROM agent_evidence_keys WHERE agent_did = :d "
        "ORDER BY pinned_at"), {"d": did})).mappings().all()
    rows = (await db.execute(text(
        "SELECT seq, key_id, head_hash, manifest_sha256, written_at, offset_ms, received_at, via, agent_status, sig, "
        "signed_extra FROM agent_evidence_anchors WHERE agent_did = :d ORDER BY received_at DESC, id DESC LIMIT :n"),
        {"d": did, "n": max(1, min(1000, int(limit)))})).mappings().all()
    return {"agent_did": did,
            "keys": [{"key_id": k["key_id"], "alg": alg_of(k["public_key"]), "public_key": k["public_key"], "pinned_at": _s(k["pinned_at"]),
                      "retired_at": _s(k["retired_at"]), "retired_by": k["retired_by"]} for k in keys],
            "anchors": [{"format": FORMAT, "agent_did": did, "seq": r["seq"], "hash": r["head_hash"],
                         "manifest_sha256": r["manifest_sha256"], "key_id": r["key_id"],
                         "written_at": _s(r["written_at"]), "offset_ms": r["offset_ms"],
                         **(json.loads(r["signed_extra"]) if r["signed_extra"] else {}), "sig": r["sig"],
                         "received_at": _s(r["received_at"]), "via": r["via"], "agent_status": r["agent_status"]}
                        for r in rows]}
