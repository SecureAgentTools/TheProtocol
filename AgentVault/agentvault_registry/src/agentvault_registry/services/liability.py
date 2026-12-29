"""COCKPIT CARD core (L1, 2026-07-25) — liable hybrid identity: dev ∘ agent.

SPEC: sessionlogs2026/SPEC_2026-07-25_LIABLE_IDENTITY_COCKPIT_CARD.md

The one rule everything hangs off (the issuer-current clamp, same shape that makes IRONKEY L4
capability tokens safe — resolve_capability = caveats ∩ ISSUER-CURRENT authority):

    effective = agent_own_rbac ∪ ( delegated(dev) ∩ dev_authority_now ∩ mandate.scope )
                ∩ att_ caveats ∩ mandate.limits

Re-derived EVERY request, never snapshotted into power. This module owns the mandate side:
`dev_authority_now`, the dev-RBAC → delegatable-permission map, scope validation at issue,
canonical hashing, the per-mandate evidence hash chain, and the presence rail (TOTP live;
phone-enclave ES256 verify ready for the Pocket key enrolment).

Deny-only + pre-escrow → Δ-irrelevant. All writes ride the caller's session/txn.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import datetime
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# §1.1 dev-RBAC → delegatable agent permissions (narrow, explicit — the whole map)
# ---------------------------------------------------------------------------
# Base = what ANY developer in good standing may underwrite (no admin flag needed).
DELEGATABLE_BASE: frozenset[str] = frozenset({
    "contracts.engage", "disputes.file", "a2a.pay", "reputation.signal",
})
# Each dev-RBAC flag unlocks a narrow slice of delegatable authority.
DELEGATABLE_MAP: dict[str, frozenset[str]] = {
    "admin_treasury":    frozenset({"teg.transfer", "teg.transfer_xreg", "teg.system_transfer"}),
    "admin_enforcement": frozenset({"enforcement.act", "disputes.rule"}),
    "admin_federation":  frozenset({"federation.manage"}),
    "admin_platform":    frozenset({"cicd.deploy", "bundle.write"}),
    "admin_support":     frozenset({"support.act"}),
}
# A mandate is for DOING WORK, never for handing out authority — these never delegate.
NON_DELEGATABLE: frozenset[str] = frozenset({"authz.delegate", "contract.template.publish"})

_ADMIN_FLAGS = ("admin_treasury", "admin_support", "admin_enforcement", "admin_federation", "admin_platform")


def dev_authority_now(dev) -> tuple[set[str], list[str]]:
    """The developer's LIVE standing authority → (flag set, deny reasons).

    Suspension / deletion empties authority entirely (the liability rail inherits AL-2/AL-3
    for free). Reasons are returned so verify can be ledger-truthful, not just boolean.
    """
    reasons: list[str] = []
    if dev is None:
        return set(), ["dev_not_found"]
    if getattr(dev, "is_suspended", False):
        reasons.append("dev_suspended")
    if getattr(dev, "deleted_at", None) is not None or getattr(dev, "deletion_status", None) in ("pending", "deleted"):
        reasons.append("dev_deleted")
    if reasons:
        return set(), reasons
    flags = {f for f in _ADMIN_FLAGS if getattr(dev, f, False)}
    if getattr(dev, "is_admin", False):
        flags.add("is_admin")
        flags.update(_ADMIN_FLAGS)  # superflag carries every sub-flag (require_admin_flag semantics)
    return flags, reasons


def delegatable_for(flags: set[str]) -> set[str]:
    """Everything this flag set may underwrite (base + per-flag slices, minus NON_DELEGATABLE)."""
    out = set(DELEGATABLE_BASE)
    for f in flags:
        out |= DELEGATABLE_MAP.get(f, frozenset())
    return out - NON_DELEGATABLE


# V0683 83-DY: the verbs a mandate's confirmation is made for (POST /api/v1/liability/challenges): every permission a
# mandate's scope can carry, which is the verb the gate's own step-up uses (check_liability_gate's `needed`), and the
# console's self-test of the phone (Cockpit, "test confirmation"), which no act spends. A step-up rail's action type is
# never one of them (services.stepup.STEP_UP_ACTIONS): those prompts are made only by the rail of the act they confirm.
SELF_TEST_VERB = "cockpit.test"
CHALLENGE_VERBS: frozenset[str] = frozenset(delegatable_for(set(_ADMIN_FLAGS)) | {SELF_TEST_VERB})

# The acts the gate is asked about (`needed`, at every call of check_liability_gate; a test reads the calls). A mandate or a
# standing consent that names any other act would bind nothing, so it is refused when it is written.
ASKED_ACTS: frozenset[str] = frozenset({"a2a.pay", "contracts.engage"})

# A standing consent lasts 30 days at most.
CEILING_MAX_HOURS = 720


def validate_scope(scope: list[str], flags: set[str]) -> list[str]:
    """Scope requested at issue must be ⊆ what the human actually holds — we never store a lie.
    Returns the list of offending permissions (empty = valid)."""
    allowed = delegatable_for(flags)
    return sorted(set(scope) - allowed)


# ---------------------------------------------------------------------------
# Canonical hashing + evidence chain
# ---------------------------------------------------------------------------
def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(16)}"


# V0684 83-EA: one gate pass per approval, held by the database as well (migration 0315_gate_pass_once): no two gate_pass
# links name the same approval (`presence_challenge_id`), whatever path writes them.
GATE_PASS_ONCE = "uq_liab_evidence_gate_pass_challenge"


class ApprovalAlreadySpent(Exception):
    """V0684 83-EA: the gate pass being written names an approval another gate pass already names. The gate answers it
    as it answers an approval it reads as spent: a refusal, never a second pass."""


def _names_constraint(exc: BaseException, name: str) -> bool:
    """Does this database error name the constraint (or unique index) `name`? Read off the driver's error where it says
    (psycopg's diag, asyncpg's constraint_name), else off its message."""
    for err in (exc, getattr(exc, "orig", None), getattr(getattr(exc, "orig", None), "__cause__", None)):
        if err is None:
            continue
        said = getattr(getattr(err, "diag", None), "constraint_name", None) or getattr(err, "constraint_name", None)
        if said:
            return said == name
    return name in str(exc)


def mandate_content_hash(*, mandate_id: str, developer_id: int, agent_did: str, tier: str,
                         scope: list[str], limits: Optional[dict], authority_snapshot: dict,
                         presence_method: str, issued_at: str, expires_at: Optional[str]) -> str:
    return sha256_hex(canonical({
        "id": mandate_id, "developer_id": developer_id, "agent_did": agent_did, "tier": tier,
        "scope": sorted(scope), "limits": limits or {}, "authority_snapshot": authority_snapshot,
        "presence_method": presence_method, "issued_at": issued_at, "expires_at": expires_at,
    }))


async def hold_mandate(db: AsyncSession, mandate_id: Optional[str]) -> None:
    """V0684 83-EA: the mandate's own lock, held to the end of the transaction (taken again within it, it is already
    held). Every transaction that writes a mandate's evidence, or changes or holds one of its confirmations or the
    mandate itself, takes it before any other lock tied to that mandate: the next link of its chain, a confirmation's
    row, the mandate's row. Two such transactions then wait for each other here, never each holding what the other
    waits for. One transaction takes two only when an anchored hand pays under its own mandate: the hand's mandate at
    the gate, then its wallet holder's at the hand's record, never the other way round; the expiry sweep takes one at
    a time."""
    if mandate_id:
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                         {"k": f"liability-mandate:{mandate_id}"})


async def append_evidence(db: AsyncSession, mandate_id: str, event_type: str, payload: dict, *,
                          action_ref: Optional[str] = None,
                          authority_snapshot: Optional[dict] = None,
                          presence: Optional[dict] = None) -> dict:
    """Append one link to the mandate's hash chain (same txn as the caller — an evidence row
    commits atomically with the action it records). UNIQUE(mandate_id, seq) is the race guard;
    one retry re-reads the head on collision.

    §DISCREFINE (mig 0154): a step-up challenge has no mandate behind it, so there is
    no chain to extend. Guarded HERE rather than at each call site — the four callers
    in routers/liability.py all mean the same thing by it, and a fifth would forget.

    V0684 83-EA: each attempt runs in its own savepoint, so an insert the database refuses leaves the caller's
    transaction usable (the retry's read, the caller's own commit); without one, every later statement of it was
    refused. A gate pass naming an approval another gate pass names (GATE_PASS_ONCE) raises ApprovalAlreadySpent and is
    not retried. The chain's head is read under the mandate's own lock (hold_mandate)."""
    if not mandate_id:
        return {"skipped": "no mandate chain for this action"}
    await hold_mandate(db, mandate_id)
    for attempt in (1, 2):
        row = (await db.execute(text(
            "SELECT seq, chain_hash FROM liability_evidence WHERE mandate_id = :m ORDER BY seq DESC LIMIT 1"
        ), {"m": mandate_id})).first()
        seq = (row[0] + 1) if row else 0
        prev = row[1] if row else ""
        digest = sha256_hex(canonical({
            "mandate_id": mandate_id, "seq": seq, "event_type": event_type,
            "action_ref": action_ref, "payload": payload,
            "authority_snapshot": authority_snapshot, "presence": presence,
        }))
        chain = sha256_hex(prev + digest)
        try:
            async with db.begin_nested():
                await db.execute(text("""
                    INSERT INTO liability_evidence
                        (mandate_id, seq, event_type, action_ref, payload, authority_snapshot, presence,
                         digest, prev_hash, chain_hash)
                    VALUES (:m, :s, :e, :a, CAST(:p AS JSONB), CAST(:snap AS JSONB), CAST(:pr AS JSONB),
                            :d, :ph, :ch)
                """), {"m": mandate_id, "s": seq, "e": event_type, "a": action_ref,
                       "p": json.dumps(payload), "snap": json.dumps(authority_snapshot) if authority_snapshot else None,
                       "pr": json.dumps(presence) if presence else None,
                       "d": digest, "ph": prev, "ch": chain})
            return {"seq": seq, "digest": digest, "chain_hash": chain}
        except Exception as exc:
            if _names_constraint(exc, GATE_PASS_ONCE):
                raise ApprovalAlreadySpent(str((payload or {}).get("presence_challenge_id") or "")) from exc
            if attempt == 2:
                raise
            # concurrent append won the seq — re-read the head once
    raise RuntimeError("unreachable")


async def verify_chain(db: AsyncSession, mandate_id: str) -> tuple[bool, Optional[int]]:
    """Recompute the whole chain. Returns (ok, first_broken_seq)."""
    rows = (await db.execute(text("""
        SELECT seq, event_type, action_ref, payload, authority_snapshot, presence,
               digest, prev_hash, chain_hash
        FROM liability_evidence WHERE mandate_id = :m ORDER BY seq ASC
    """), {"m": mandate_id})).mappings().all()
    prev = ""
    for r in rows:
        digest = sha256_hex(canonical({
            "mandate_id": mandate_id, "seq": r["seq"], "event_type": r["event_type"],
            "action_ref": r["action_ref"], "payload": r["payload"],
            "authority_snapshot": r["authority_snapshot"], "presence": r["presence"],
        }))
        if digest != r["digest"] or r["prev_hash"] != prev or sha256_hex(prev + digest) != r["chain_hash"]:
            return False, r["seq"]
        prev = r["chain_hash"]
    return True, None


# ---------------------------------------------------------------------------
# The clamp — mandate-side resolution (agent-own union happens at the gate)
# ---------------------------------------------------------------------------
async def resolve_mandate(db: AsyncSession, mandate, dev) -> dict:
    """Re-derive what this mandate conveys RIGHT NOW. Never trusts stored snapshots.

    Returns {valid, effective_scope, reasons, authority_now} — reasons are cumulative and
    ledger-truthful (a revoked mandate on a suspended dev reports both)."""
    reasons: list[str] = []
    now = datetime.datetime.now(datetime.timezone.utc)
    if mandate.status == "revoked":
        reasons.append("mandate_revoked")
    elif mandate.status == "expired":
        reasons.append("mandate_expired")
    if mandate.expires_at is not None and mandate.expires_at <= now:
        if "mandate_expired" not in reasons:
            reasons.append("mandate_expired")
    flags, dev_reasons = dev_authority_now(dev)
    reasons.extend(dev_reasons)
    effective = sorted(set(mandate.scope or []) & delegatable_for(flags) & ASKED_ACTS) if not dev_reasons else []
    if not effective and not reasons:
        reasons.append("scope_empty_now")  # flags withdrawn since issue — clamp did its job
    return {
        "valid": (not reasons) and bool(effective),
        "effective_scope": effective if not reasons else [],
        "reasons": reasons,
        "authority_now": sorted(flags),
    }


# ---------------------------------------------------------------------------
# Presence rail — TOTP (live) + phone-enclave ES256 (verify-ready)
# ---------------------------------------------------------------------------
def verify_totp_for_dev(dev, code: str) -> bool:
    """Reuse the EXISTING 2FA rail (Fernet-at-rest transparent via decrypt_secret fallback)."""
    if not getattr(dev, "totp_secret", None) or not code:
        return False
    try:
        from agentvault_registry.services.two_factor_auth import TwoFactorAuthService
        secret = TwoFactorAuthService.decrypt_secret(dev.totp_secret, os.getenv("TWO_FACTOR_ENCRYPTION_KEY", ""))
        return TwoFactorAuthService.verify_token(secret, code)
    except Exception:
        logger.warning("[LIABILITY] TOTP verify errored for dev %s", getattr(dev, "id", "?"), exc_info=True)
        return False


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def verify_es256_signature(pubkey_jwk: dict, challenge_hash_hex: str, signature_b64url: str) -> bool:
    """Verify a phone-enclave ES256 signature over the RAW challenge_hash bytes.

    Accepts raw 64-byte r||s (WebCrypto/StrongBox default) or DER. The phone signs
    sha256-of-facts — proof of THIS human, on THIS enrolled device, for THIS exact action."""
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from cryptography.hazmat.primitives import hashes
        if not pubkey_jwk or pubkey_jwk.get("kty") != "EC" or pubkey_jwk.get("crv") != "P-256":
            return False
        x = int.from_bytes(_b64url_decode(pubkey_jwk["x"]), "big")
        y = int.from_bytes(_b64url_decode(pubkey_jwk["y"]), "big")
        pub = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        sig = _b64url_decode(signature_b64url)
        if len(sig) == 64:  # raw r||s (WebCrypto/StrongBox default) → DER
            sig = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
        # WIRE CONTRACT: the device signs the 32-byte challenge hash AS A MESSAGE — i.e. the
        # signature is over SHA-256(challenge_hash_bytes). NOT Prehashed: every real client-side
        # keystore (WebCrypto `ECDSA`+`SHA-256`, iOS Secure Enclave
        # `ecdsaSignatureMessageX962SHA256`, Android StrongBox `SHA256withECDSA`) hashes the input
        # internally and none of them expose a prehashed mode. An earlier Prehashed version here
        # verified only against a test signer that made the same assumption — it would have
        # rejected every genuine phone signature.
        pub.verify(sig, bytes.fromhex(challenge_hash_hex), ec.ECDSA(hashes.SHA256()))
        return True
    except Exception:
        return False


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64u_from_hex(hex_str: str) -> str:
    """The WebAuthn challenge is the challenge hash BYTES, so the browser echoes it back
    base64url-encoded in clientDataJSON — compare in that encoding, not in hex."""
    return b64u(bytes.fromhex(hex_str))


def challenge_hash_for(facts: dict, nonce: str) -> str:
    """sha256(canonical(facts) || nonce) — a signature can never be replayed onto a different
    action, and the server refuses any summary it didn't generate."""
    return sha256_hex(canonical(facts) + nonce)


# ---------------------------------------------------------------------------
# §SUBAGENT-LIABILITY (2026-08-13) — "hands, not persons"
#   A sub-agent spawned WALLETLESS (§SPAWN-ANCHOR) is a HAND: it owns no money and is a party to
#   nothing; its spend/contract walks up to the wallet-holding PRINCIPAL. The principal (and the
#   human whose mandate underwrites it) is the party of record for money, outcome and liability.
#   The hand's DID is EVIDENCE (which hand acted → the principal traces it, cuts it off), never a
#   defendant. P0 = record that attribution on live traffic; no behaviour change.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# §FACTS2 (2026-08-31) — a fact that names its own unit and its own counterparty
# ---------------------------------------------------------------------------
_UNSET: Any = object()   # "the caller did not say" — distinct from "there is none"


def frame_currency() -> str:
    """This frame's settlement currency — the SAME env the registry card, the FX desk
    and the flare shop read (`FRAME_CURRENCY`; A/B = AVT, C = BVT).

    ⚠ This is only ever a FALLBACK. Where the action has its own denominated record —
    a contract row carries a `currency` column — that record wins, because §FOREIGNACT's
    law is that a label must come from the same place the number does. The frame's
    currency is the right answer for a local action and the WRONG one for a cross-frame
    contract settled in the counterparty's unit.
    """
    import os as _os
    return (_os.environ.get("FRAME_CURRENCY", "AVT") or "AVT").strip().upper() or "AVT"


def money_str(amount: Any) -> Optional[str]:
    """The amount, as the exact string a human is asked to underwrite.

    🔴 NOT `str(float(x))`. Two ways that lies about money, both live here:
      * it DROPS SIGNIFICANT ZEROS — "42.50" becomes "42.5", so the record stops
        saying what the contract said;
      * it goes EXPONENTIAL at scale — this fleet already returns balances as
        "1E+3", and a confirm screen reading "1E+3" is not a confirm screen.
    `Decimal(str(x))` keeps the caller's own precision (never the binary expansion
    `Decimal(float)` would give), and `:f` guarantees positional notation at any
    magnitude.

    ⚠ What this canNOT fix, and does not pretend to: a caller that hands over a
    FLOAT has already lost the distinction — `0.1 + 0.2` is `0.30000000000000004`
    before this function ever sees it. The real protection is upstream, and it is
    why the three call sites now pass the Decimal straight from the row (or the int
    straight from the request) instead of wrapping it in `float()` first.
    """
    if amount is None:
        return None
    from decimal import Decimal, InvalidOperation
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        return f"{d:f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(amount)


def build_facts_v2(*, verb: str, action_ref: Optional[str], mandate_id: str, agent_did: str,
                   amount: Any = None, currency: Optional[str] = None,
                   counterparty_did: Any = _UNSET,
                   counterparty_home_registry: Optional[str] = None,
                   auto_stepped_up: bool = False,
                   extra: Optional[dict] = None) -> tuple[Optional[dict], Optional[str]]:
    """The ONE builder for challenge facts. Returns (facts, refusal_reason).

    v1 facts said `{"action_type", "action_ref", "mandate_id", "agent_did", "amount"}` —
    an amount with **no unit and no counterparty**. A human confirming "42.50" was being
    asked to underwrite a number whose currency the record did not contain, which is the
    §FOREIGNACT failure in the one place it matters most: the Commander staked "1.337"
    believing BVT and locked 1337 AVT, ledgers perfect and label lying.

    I11 — A MONEY FACT MUST NAME ITS UNIT. When `amount` is present and no currency can
    be established, this REFUSES to build rather than guessing the frame's. A challenge
    that cannot say what it is denominated in is not a challenge worth signing.

    The counterparty is recorded as `_UNSET` vs `None` deliberately: "the caller forgot"
    and "this action genuinely has no counterparty yet" are different facts, and only the
    first is a bug. Contract CREATE really has no counterparty — the work is being posted,
    nobody has accepted — so it passes None explicitly and the fact says so. A future call
    site that simply forgets is refused, loudly.

    V0684 83-EA: every fact a confirmation is compared over (_COMPARABLE_FACT_KEYS) is text or null. One that is any
    other JSON (a number, an object, a list) is refused ("facts_v2_not_text:<key>"), whoever supplies it.
    """
    for _key, _value in (("currency", currency), ("counterparty_did", counterparty_did),
                         ("counterparty_home_registry", counterparty_home_registry)):
        if _value is not None and _value is not _UNSET and not isinstance(_value, str):
            return None, f"facts_v2_not_text:{_key}"
    if amount is not None and not (currency or "").strip():
        return None, "facts_v2_missing_currency"
    if amount is not None and counterparty_did is _UNSET:
        return None, "facts_v2_counterparty_undeclared"
    facts = {
        "schema": "facts.v2",
        "verb": verb,
        "action_ref": action_ref,
        "mandate_id": mandate_id,
        "agent_did": agent_did,
        "amount": money_str(amount),
        "currency": (currency or "").strip().upper() or None,
        "counterparty_did": None if counterparty_did is _UNSET else counterparty_did,
        "counterparty_home_registry": counterparty_home_registry or None,
        "auto_stepped_up": bool(auto_stepped_up),
        # kept so every existing renderer that reads `action_type` keeps working; `verb`
        # is the v2 name and they are always the same string.
        "action_type": verb,
    }
    if extra:
        for k, v in extra.items():
            facts.setdefault(k, v)
    for k in _COMPARABLE_FACT_KEYS:
        if facts.get(k) is not None and not isinstance(facts[k], str):
            return None, f"facts_v2_not_text:{k}"
    return facts, None


# ---------------------------------------------------------------------------
# §POSTURE (P4) — "are these the same facts the human already read?"
# ---------------------------------------------------------------------------
# The R9 read-floor rule needs one question answered honestly: does a pre-flight
# preview show the SAME thing the challenge is about to ask? Comparing whole facts
# blobs would answer "no" forever, because a preview is by construction not
# auto-stepped-up and carries no mandate-side provenance — an always-false predicate
# is the unsatisfiable-gate class, a feature that looks shipped and is inert.
#
# So the comparison is over the fields a human actually READS and could be harmed by
# a change in. `auto_stepped_up` and `schema` are provenance, not content; `verb` and
# `action_type` are the same string by construction, so only one is compared.
# V0683 83-DZ: the hand acting for the agent is one of them (the liability gate asks about it, the human reads it).
_COMPARABLE_FACT_KEYS = (
    "verb", "action_ref", "mandate_id", "agent_did",
    "amount", "currency", "counterparty_did", "counterparty_home_registry", "acting_hand_did",
)
# Keys that joined the comparable set after its first release. One is in the subset only while the facts carry it, so
# a blob without it keeps, byte for byte, the digest it had before the key joined: the digest stored with a preview or
# an announcement before then still matches (decisions are compared by digests made afresh on both sides), and a blob
# without a hand compares as one whose agent acts itself.
_COMPARABLE_FACT_KEYS_LATER = frozenset({"acting_hand_did"})


def gate_facts(*, needed: str, action_ref: Optional[str], mandate_id: str, agent_did: str, amount: Any,
               currency: Optional[str], counterparty_did: Any, counterparty_home_registry: Optional[str],
               hand: Optional[str]) -> tuple[Optional[dict], Optional[str]]:
    """V0683 83-DZ: the facts the liability gate asks a human to confirm for one act, and the facts a confirmation it
    is shown for that act must carry: one builder for both, so the two are compared over the very facts the
    confirmation's hash is made over (the amount as the human reads it, its unit, the counterparty, the hand that acts
    for the agent when one does). Returns (facts, refusal_reason) as build_facts_v2 does."""
    return build_facts_v2(
        verb=needed, action_ref=action_ref, mandate_id=mandate_id, agent_did=agent_did,
        # the ORIGINAL value, not the float the threshold comparison used: `amt` is for arithmetic, `amount` is what
        # the human reads.
        amount=amount,
        currency=currency or (frame_currency() if amount is not None else None),
        counterparty_did=counterparty_did,
        counterparty_home_registry=counterparty_home_registry,
        auto_stepped_up=True,
        extra={"acting_hand_did": hand} if hand else None)


_ABSENT: Any = object()


def facts_axes(cited: Optional[dict], act: Optional[dict]) -> list:
    """V0683 83-DZ: the keys on which two facts blobs differ, a key only one of them has included (sorted)."""
    a, b = cited or {}, act or {}
    return sorted(k for k in set(a) | set(b) if a.get(k, _ABSENT) != b.get(k, _ABSENT))


def facts_comparable(facts: Optional[dict]) -> dict:
    """The subset of a facts blob that a divergence must be measured over."""
    f = facts or {}
    out = {}
    for k in _COMPARABLE_FACT_KEYS:
        v = f.get(k)
        if k == "verb" and v is None:
            v = f.get("action_type")   # v1 blobs only ever carried action_type
        if k in _COMPARABLE_FACT_KEYS_LATER and (v is None or v == ""):
            continue
        out[k] = v
    return out


def facts_comparable_digest(facts: Optional[dict]) -> str:
    """sha256 over the comparable subset — the join key for "same thing"."""
    return sha256_hex(canonical(facts_comparable(facts)))


def facts_diff(a: Optional[dict], b: Optional[dict]) -> dict:
    """Field-wise divergence between two facts blobs, over the comparable subset.

    Returns {} when they say the same thing. The SHAPE is deliberately
    {field: {"was": ..., "now": ...}} because this is also what P8's pre-flight diff
    renders — one function, two readers, so the refusal and the UI can never disagree
    about what changed.
    """
    ca, cb = facts_comparable(a), facts_comparable(b)
    return {k: {"was": ca.get(k), "now": cb.get(k)} for k in _COMPARABLE_FACT_KEYS if ca.get(k) != cb.get(k)}


# ---------------------------------------------------------------------------
# §CEILING (P7) — standing consent, and what it is allowed to cover
# ---------------------------------------------------------------------------
def _dec(v, default=None):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return default


def mandate_limits_refuse(limits: Optional[dict], *, amount: Any, currency: Optional[str]) -> list:
    """V0658 (o): what a mandate's own limits refuse in this action (empty: nothing). The limits clamp; they never grant:
    an amount above `max_per_tx`, or an action in another `currency` than the limits name, is outside the mandate,
    whatever its scope, its standing consent or a presence proof. A limit the action does not carry (no amount, no
    currency) does not apply to it."""
    lim = limits or {}
    out = []
    if lim.get("max_per_tx") is not None and amount is not None:
        cap, got = _dec(lim.get("max_per_tx")), _dec(amount)
        if cap is None:
            out.append("mandate_limit_unreadable:max_per_tx")      # a money limit nobody can read refuses, never waves
        elif got is None or got > cap:
            out.append(f"over_mandate_max_per_tx:{lim.get('max_per_tx')}")
    want = str(lim.get("currency") or "").upper()
    if want and currency and str(currency).upper() != want:
        out.append(f"mandate_currency:{want}")
    return out


def ceiling_of(limits: Optional[dict]) -> Optional[dict]:
    """The `auto_ceiling` block on a mandate's limits, or None."""
    if not isinstance(limits, dict):
        return None
    c = limits.get("auto_ceiling")
    return c if isinstance(c, dict) else None


def ceiling_covers(limits: Optional[dict], *, needed: str, amount: Any, currency: Optional[str],
                   posture: Optional[dict] = None, org_settings: Optional[dict] = None,
                   now: Optional[datetime.datetime] = None) -> tuple[bool, str]:
    """Does a live standing consent already cover THIS action? Returns (covered, why).

    `why` is always populated, because the receipt records it either way: a ceiling that
    covered an action has to say which one, and a ceiling that did NOT has to say what
    stopped it. §6d / I6 — a ceiling turns questions into RECEIPTS, never into silence.

    🔴 Re-derived on every call, never trusted from a snapshot (the §ORGLIFE law). All
    four of these can change under a standing consent that was perfectly valid when it
    was granted, and each one has to bite on the very next request:
      · the human let it decay;
      · the org lowered its cap below what was granted;
      · the org switched standing consent off entirely;
      · the deployment moved to `hardened`, where every action asks.
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    c = ceiling_of(limits)
    if not c:
        return False, "no_ceiling"
    if not c.get("granted_by_decision"):
        # only a confirmation on an enrolled device writes a consent; anything else in the limits covers nothing
        return False, "not_granted_by_a_confirmation"
    # The posture wins over anything an individual granted: `hardened` means every
    # action asks, so a ceiling granted under a looser posture stops covering the
    # moment the org tightens — without anyone having to go and revoke it.
    if posture is not None and not posture.get("ceilings", True):
        return False, "ceilings_off_by_posture"
    org = org_settings if isinstance(org_settings, dict) else {}
    if org.get("cockpit_ceilings_enabled") is False:
        return False, "ceilings_off_by_org"
    if (c.get("scope") or "") != needed:
        return False, f"scope_mismatch:{c.get('scope')}"
    if (c.get("currency") or "").upper() != (currency or "").upper():
        # §FOREIGNACT: a ceiling granted in BVT must not silently cover an action
        # denominated in something else. Same number, different money.
        return False, f"currency_mismatch:{c.get('currency')}"
    decays = c.get("decays_at")
    if not decays:
        return False, "no_decay"          # a ceiling with no end is not a ceiling
    try:
        dt = datetime.datetime.fromisoformat(str(decays).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return False, "bad_decay"
    if dt <= now:
        # Decayed ceilings are ignored AT READ TIME. Correctness never depends on a
        # sweeper having run; the panes render the decay state so it is visible too.
        return False, "decayed"
    if dt > now + datetime.timedelta(hours=CEILING_MAX_HOURS):
        return False, "decay_too_far"
    cap = _dec(c.get("max_per_tx"))
    amt = _dec(amount)
    if cap is None or amt is None or not cap.is_finite():
        return False, "unparseable"
    org_cap = _dec(org.get("cockpit_ceiling_max_amount")) if org.get("cockpit_ceiling_max_amount") else None
    if org_cap is not None and org_cap > 0 and cap > org_cap:
        # D7 — the org caps the ceiling. Enforced at USE as well as at grant, so
        # lowering the org cap immediately shrinks every standing consent under it
        # rather than waiting for someone to re-grant.
        cap = org_cap
    if amt > cap:
        return False, f"above_ceiling:{cap:f}"
    return True, f"covered_by_ceiling:{cap:f}"


async def presence_state(dev_id: Any) -> str:
    """`present` | `absent` | `unknown` — three states, deliberately.

    🔴 `ws_manager.is_present()` answers a BOOLEAN and folds "nobody is there" together
    with "I could not tell". That is the safe direction for a notification (when in
    doubt, send it) and the WRONG one for a gate: D5 refuses an agent because no human
    is watching, so a Redis outage would turn every gated action into `human_away` and
    the rail would refuse everything while looking like policy.
    Unknown therefore falls back to today's behaviour — raise the ask — because being
    unable to see the human is not evidence that the human is gone.

    The key comes from `ws_manager` rather than being re-spelled here: two definitions
    of `presence:ws:{id}` is the §ORGLEAK class waiting to happen.
    """
    try:
        # ⚠ `manager`, NOT `ws_manager`. There is no `ws_manager` in that module and never
        # was (routers/websocket.py:622 defines `manager`), so this import raised
        # ImportError, fell into the except below, and returned "unknown" — FOREVER.
        # And "unknown" deliberately does not refuse, so the D5 presence gate was dead on
        # arrival while behaving exactly like correct policy: nothing errored, nothing
        # logged, every action simply took the ordinary path. Found only by a battery that
        # exercised the rail. A three-state function whose failure state is the permissive
        # one MUST be proven to reach the other two.
        from agentvault_registry.routers.websocket import manager as _ws
        if str(dev_id) in getattr(_ws, "active_connections", {}):
            return "present"                    # this worker holds the socket: certain
        r = await _ws._get_redis()
        if r is None:
            return "unknown"
        return "present" if await r.exists(_ws._presence_key(str(dev_id))) else "absent"
    except Exception:  # noqa: BLE001
        return "unknown"


def presence_threshold() -> float:
    """Amount at/above which a dispute-bearing or over-leash HAND action steps up to presence.
    0 = disabled (default, byte-inert)."""
    from agentvault_registry.config import settings as _settings
    try:
        return float(getattr(_settings, "LIABILITY_PRESENCE_THRESHOLD_AVT", 0.0) or 0.0)
    except Exception:
        return 0.0


async def record_hand_action(db: AsyncSession, *, principal_did: str, hand_did: str,
                             action: str, action_ref: Optional[str] = None) -> None:
    """P0 — a walletless HAND acted; the PRINCIPAL (wallet-holder) is the party of record.

    Byte-cheap, gated by LIABILITY_MODE, and structurally UNABLE to harm the money leg it records:
      * always logs the attribution (the shadow proof on live traffic);
      * only when the principal carries a live signed mandate does it append a `hand_action` link
        to that mandate's evidence chain, and it does so inside a SAVEPOINT so an evidence failure
        rolls back JUST the savepoint — the caller's transaction (the actual spend/escrow) is never
        poisoned;
      * never raises.

    Called from the ONE money-leg seam that already knows a redirect happened
    (``spawn_anchor.resolve_spend_purse_agent``), so every anchored-hand spend is attributed with
    zero handler edits."""
    try:
        from agentvault_registry.config import settings as _settings
        mode = (getattr(_settings, "LIABILITY_MODE", "off") or "off").lower()
        if mode not in ("shadow", "enforce"):
            return
        logger.info("[LIABILITY-%s] hand_action principal=%s hand=%s action=%s ref=%s",
                    mode.upper(), principal_did, hand_did, action, action_ref)
        mrow = (await db.execute(text(
            "SELECT id FROM liability_mandates WHERE agent_did = CAST(:a AS VARCHAR) "
            "AND status = 'signed' ORDER BY issued_at DESC LIMIT 1"), {"a": principal_did})).first()
        if not mrow:
            return  # principal not under-written → the log line is the whole record in shadow
        mid = mrow[0]
        try:
            async with db.begin_nested():  # SAVEPOINT — isolate the evidence write from the money leg
                await append_evidence(db, mid, "hand_action",
                                      {"hand": hand_did, "action": action},
                                      action_ref=action_ref)
        except Exception:
            logger.warning("[LIABILITY] hand_action evidence append failed principal=%s (isolated, "
                           "money leg unaffected)", principal_did, exc_info=True)
    except Exception:
        logger.warning("[LIABILITY] record_hand_action non-fatal error", exc_info=True)


# ---------------------------------------------------------------------------
# §PROOFBIND (2026-08-31) — what a presence proof is allowed to be
# ---------------------------------------------------------------------------
# 🔴 WHAT THIS REPLACED, AND WHY IT HAD TO GO.
#
# The previous `_presence_ok()` verified the enclave branch using the public key,
# the facts and the nonce **taken from the proof the caller supplied**:
#
#     facts, nonce = presence["facts"], presence["nonce"]
#     pubkey, sig  = presence["pubkey_jwk"], presence["signature"]
#     return verify_es256_signature(pubkey, challenge_hash_for(facts, nonce), sig)
#
# It never checked that the key belonged to an enrolled, unrevoked device of that
# developer, and never checked that the facts matched the challenge or the action
# being gated. The party that sets `X-Presence-Proof` is the ACTING AGENT — the very
# party the step-up exists to interpose a human in front of — so an agent could mint
# a keypair, sign facts it chose, and be recorded as a present human. Proven in
# `scratchpad/cockpit/probe_p0_proofbind.py`: a wholly attacker-generated proof over
# a fabricated mandate and amount 999999 was ACCEPTED, with controls showing the
# verifier does reject a corrupted signature and a bogus TOTP.
#
# It had never bitten because `needs_presence` requires a positive threshold and
# `LIABILITY_PRESENCE_THRESHOLD_AVT` was 0 on all 16 nodes, so the branch was
# unreachable. §COCKPIT P6 lifts that threshold, which is exactly what would have
# made it live: `gate_pass` evidence stamped `presence_stepped_up: true` for a human
# who was never asked.
#
# THE NEW RULE — one shape, and the server owns every part of it:
#
#     X-Presence-Proof: {"method": "challenge", "challenge_id": "lch_…"}
#
# The gate does not verify signatures at all any more. It verifies that a challenge
# WAS APPROVED through `POST /liability/challenges/{id}/approve`, which already does
# the work properly: it loads the enrolled `device_push_registrations` row, refuses a
# revoked key, requires the WebAuthn UV bit, watches sign-count regression, and
# verifies against the SERVER's stored `challenge_hash`. One rail, one truth
# (strategy §15.5) — rather than a second, weaker copy of presence verification
# living in the gate where nothing audits it.
#
# The citation is bound on eight axes, all server-side:
#   owner      — the challenge belongs to this developer
#   mandate    — …and to the mandate that underwrites this agent
#   verb       — …and to the gate's own verb, never the self-test's (V0683 83-DZ)
#   action     — …and to THIS action_ref, so an approval for one milestone cannot
#                release another
#   origin     — …and the gate itself asked for it: one made through the create route
#                carries a caller's facts, never the gate's question (V0683 83-DZ)
#   facts      — …and its facts are this act's, key for key (amount, unit, counterparty,
#                the acting hand), its hash made over them (gate_facts, V0683 83-DZ)
#   state      — …and it is `approved`, not pending/denied/expired
#   exactly-once — …and no earlier `gate_pass` already spent it. That is enforced by
#                reading the evidence chain rather than by a new column: the chain is
#                already the record, and a receipt that says which approval paid for
#                it is worth more than a boolean.
#
# TOTP and raw enclave signatures are NO LONGER accepted here. Both still work — as
# methods on `approve_challenge`, where they are verified against enrolled material.
# A TOTP code proves a human is present SOMEWHERE; it does not say what they agreed
# to. Under a live threshold that is precisely the "authorised something other than
# what they read" failure this whole rail exists to prevent.
#
# ⚠ Nothing live sent the old shapes: a tree-wide grep found the header only in
# scratchpad probes, planning docs, and `admin_jurisdiction.py`, which merely NOTES
# its presence without verifying it. So this narrows what passes and breaks nothing.

_PRESENCE_SHAPE_HINT = (
    'X-Presence-Proof: {"method":"challenge","challenge_id":"<id>"} — approve the '
    'challenge first via POST /api/v1/liability/challenges/{id}/approve'
)


async def verify_presence_citation(db: AsyncSession, dev, presence: Optional[dict], *,
                                   mandate_id: str, action_ref: Optional[str], needed: str, facts: dict
                                   ) -> tuple[bool, Optional[str], str]:
    """Is this proof a valid, unspent citation of an approved challenge for THIS action?

    Returns (ok, challenge_id, reason). `reason` is always populated so the denial can
    say which axis failed — a 403 that cannot explain itself trains people to retry
    blindly. A refusal is never an exception: a malformed proof is a denial, not a 500.
    V0684 83-EA: a database error is not a refusal (a refusal would ask the person again for an act they may have
    approved); it propagates, and the transaction it broke passes nothing.

    V0683 83-DZ: `needed` is the gate's verb and `facts` this act's facts (gate_facts). A citation passes only for a
    confirmation the gate itself asked for that verb (never the self-test's, never one made through the create
    route), whose facts are this act's, key for key, and whose hash is made over them.
    """
    if dev is None:
        return False, None, "no_developer"
    if not presence or not isinstance(presence, dict):
        return False, None, "no_presence_proof"
    method = (presence.get("method") or "").lower()
    if method in ("totp", "enclave"):
        # Named explicitly rather than falling through to "unknown method": whoever
        # sends these is following the old, unbound contract and deserves to be told
        # where the rail moved.
        return False, None, f"method_retired:{method}"
    if method != "challenge":
        return False, None, f"unsupported_method:{method or 'none'}"
    chid = (presence.get("challenge_id") or "").strip()
    if not chid:
        return False, None, "no_challenge_id"

    await _hold_cited(db, chid, mandate_id)
    row = (await db.execute(text(
        "SELECT id, mandate_id, developer_id, action_type, action_ref, facts, nonce, challenge_hash, status, "
        "method, device_id FROM liability_challenges WHERE id = :c LIMIT 1"), {"c": chid})).mappings().first()
    if not row:
        return False, None, "challenge_not_found"
    if int(row["developer_id"]) != int(getattr(dev, "id", -1)):
        # Same answer as "not found" would be safer against enumeration, but this is
        # a developer citing their OWN mandate's challenge; naming the axis is worth
        # more here than hiding the existence of an id the caller already guessed.
        return False, None, "challenge_not_yours"
    if row["mandate_id"] != mandate_id:
        return False, None, "challenge_other_mandate"
    if row["action_type"] == SELF_TEST_VERB:
        return False, None, "challenge_self_test"
    if row["action_type"] != needed:
        return False, None, "challenge_other_verb"
    if (row["action_ref"] or None) != (action_ref or None):
        return False, None, "challenge_other_action"
    cited = row["facts"]
    if isinstance(cited, str):
        try:
            cited = json.loads(cited)
        except ValueError:
            cited = None
    if not isinstance(cited, dict) or cited.get("auto_stepped_up") is not True:
        # made through the create route (or another rail): its facts are a caller's, never this gate's question
        return False, None, "challenge_not_from_the_gate"
    axes = facts_axes(cited, facts)
    if axes:
        return False, None, "challenge_other_facts:" + ",".join(axes)
    if challenge_hash_for(facts, row["nonce"] or "") != row["challenge_hash"]:
        return False, None, "challenge_hash_other_facts"
    if row["status"] != "approved":
        return False, None, f"challenge_{row['status']}"

    # exactly-once, read off the chain that already exists
    spent = (await db.execute(text(
        "SELECT 1 FROM liability_evidence WHERE mandate_id = :m "
        "AND event_type = 'gate_pass' AND payload->>'presence_challenge_id' = :c LIMIT 1"),
        {"m": mandate_id, "c": chid})).first()
    if spent:
        return False, chid, "challenge_already_spent"
    return True, chid, f"approved:{row['method'] or 'unknown'}"


async def _hold_cited(db: AsyncSession, chid: str, mandate_id: str) -> None:
    """V0684 83-EA: the cited approval's row, held until the citing transaction ends (its gate pass commits with the act
    it pays for). A second citation of one approval waits here for the first, then reads the first's pass and is
    refused as spent; the database's unique index (GATE_PASS_ONCE) refuses a second pass on any other path.

    The row is held under its mandate's own lock, taken first (hold_mandate), and only when it is this gate's mandate:
    a confirmation of another mandate, or of none, is refused by the checks that follow and holds nothing."""
    owner = (await db.execute(text("SELECT mandate_id FROM liability_challenges WHERE id = :c"), {"c": chid})).scalar()
    if not owner or owner != mandate_id:
        return
    await hold_mandate(db, owner)
    await db.execute(text("SELECT id FROM liability_challenges WHERE id = :c FOR UPDATE"), {"c": chid})


def presence_from_request(request) -> Optional[dict]:
    """Extract an optional per-action presence proof from `X-Presence-Proof: <json>`. Returns None
    when absent/unparseable — the gate treats None as 'no proof' (a denial only when a step-up is
    actually required). Never raises."""
    try:
        raw = request.headers.get("X-Presence-Proof") if request is not None else None
        if not raw:
            return None
        val = json.loads(raw)
        return val if isinstance(val, dict) else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The gate — first consumers: contracts_v2 money actions (shadow-safe)
# ---------------------------------------------------------------------------
# V0684 83-EA: the prompts a mandate's gate asks in an hour (a blocked act asks once; its retries are answered with the
# prompt already waiting): an agent retrying act after act cannot fill its human's queue and phone.
def _prompts_per_hour() -> int:
    try:
        return max(1, int(os.getenv("LIABILITY_GATE_PROMPTS_PER_HOUR") or 10))
    except ValueError:      # a setting that is not a number keeps the default rather than stopping the registry
        return 10


GATE_PROMPTS_PER_MANDATE_HOUR = _prompts_per_hour()


async def _waiting_gate_prompt(db: AsyncSession, mid: str, dev_id: int, needed: str, action_ref: Optional[str],
                               facts: dict) -> Optional[str]:
    """V0684 83-EA: the gate's prompt already waiting for this act (the same mandate, verb, reference and facts, key for
    key, still pending and in time), or None."""
    rows = (await db.execute(text(
        "SELECT id, facts, nonce, challenge_hash FROM liability_challenges WHERE mandate_id = :m AND developer_id = :d "
        "AND action_type = :a AND action_ref IS NOT DISTINCT FROM CAST(:r AS VARCHAR) AND status = 'pending' "
        "AND expires_at > now() ORDER BY created_at DESC LIMIT 5"),
        {"m": mid, "d": dev_id, "a": needed, "r": action_ref})).mappings().all()
    for row in rows or ():
        asked = row["facts"]
        if isinstance(asked, str):
            try:
                asked = json.loads(asked)
            except ValueError:
                continue
        if (isinstance(asked, dict) and asked.get("auto_stepped_up") is True and not facts_axes(asked, facts)
                and challenge_hash_for(facts, row["nonce"] or "") == row["challenge_hash"]):
            return row["id"]
    return None


async def _gate_prompts_last_hour(db: AsyncSession, mid: str) -> dict:
    """V0684 83-EA: the gate's prompts under one mandate in the last hour that count toward its hourly number, by
    status, and when that number next lets one be asked. An approved prompt is not counted (the person's own yes); a
    waiting, declined or lapsed one is."""
    rows = (await db.execute(text(
        "SELECT status, created_at FROM liability_challenges WHERE mandate_id = :m "
        "AND created_at > now() - interval '1 hour' AND facts->>'auto_stepped_up' = 'true' AND status <> 'approved' "
        "ORDER BY created_at"), {"m": mid})).all()
    by_status: dict = {}
    for status, _created in rows:
        by_status[status] = by_status.get(status, 0) + 1
    over = len(rows) - GATE_PROMPTS_PER_MANDATE_HOUR
    opens_at = rows[over][1] + datetime.timedelta(hours=1) if over >= 0 else None
    return {"total": len(rows), "by_status": by_status, "opens_at": opens_at}


_PROMPT_STATES = (("pending", "waiting"), ("denied", "declined"), ("expired", "lapsed"))


def _prompt_limit_words(counted: dict) -> str:
    """V0684 83-EA: what a mandate's gate counted when it asked nobody, and when it can ask again."""
    named = dict(_PROMPT_STATES)
    seen = counted["by_status"]
    order = [s for s, _ in _PROMPT_STATES] + sorted(s for s in seen if s not in named)
    parts = ", ".join(f"{seen[s]} {named.get(s, s)}" for s in order if seen.get(s))
    opens = counted["opens_at"]
    when = (f"; the next can be asked from {opens.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}"
            if opens is not None else "")
    sooner = ", or sooner once one that waits is approved" if seen.get("pending") else ""
    return (f"no confirmation was asked: in the last hour this mandate's gate asked {counted['total']} that are not "
            f"approved ({parts}; an approved one is not counted), and it asks at most {GATE_PROMPTS_PER_MANDATE_HOUR} "
            f"an hour{when}{sooner}.")


# V0689 89-LI (LIABILITY_ABSENT_RING): a question asked while nobody is at a desk or phone waits this long unopened; its own
# time (the posture's) starts when the person opens it.
ABSENT_QUESTION_SECONDS = 86400


def lapse_record(open_seconds: Optional[int]) -> tuple[str, str]:
    """The evidence a confirmation that ran out leaves: (event, reason). One that was never opened was not answered."""
    return ("challenge_unanswered", "not_opened") if open_seconds is not None else ("challenge_denied", "expired")


async def can_ring(db: AsyncSession, dev_id: int) -> bool:
    """Does a push for a confirmation reach this person: an enabled phone or browser push address that takes it. A read
    that fails counts as no (the act is then refused as before, and nobody is asked)."""
    from agentvault_registry.config import settings as _settings
    if not getattr(_settings, "PUSH_NOTIFY_ENABLED", False):
        return False
    from agentvault_registry.background_tasks.push_notify import _device_wants
    try:
        async with db.begin_nested():
            rows = (await db.execute(text(
                "SELECT prefs FROM device_push_registrations WHERE developer_id = :d AND enabled "
                "AND rail IN ('ntfy', 'webpush')"), {"d": dev_id})).all()
    except Exception:  # noqa: BLE001
        logger.warning("[LIABILITY] could not tell whether developer %s can be rung", dev_id, exc_info=True)
        return False
    if str(getattr(_settings, "NOTIFY_V2_MODE", "off") or "off").lower() == "on":
        return bool(rows)                     # a confirmation is a mandatory notice: device preferences do not mute it
    return any(_device_wants(r[0], "LiabilityChallenge", None) for r in rows)


async def _question_waits_unopened(db: AsyncSession, agent_did: str, dev_id: int) -> bool:
    """A question of this agent already waits for the person and has not been opened: they were rung for it."""
    return (await db.execute(text(
        "SELECT 1 FROM liability_challenges c JOIN liability_mandates m ON m.id = c.mandate_id "
        "WHERE m.agent_did = :a AND c.developer_id = :d AND c.status = 'pending' AND c.open_seconds IS NOT NULL "
        "AND c.expires_at > now() LIMIT 1"), {"a": agent_did, "d": dev_id})).first() is not None


# 89-LI: the two acts that reach the phone today, in plain words; any other keeps its verb
_RING_ACTS = {"a2a.pay": "pay an agent", "contracts.engage": "enter a contract"}


async def _ring_words(db: AsyncSession, agent_did: str, needed: str, amount: Any, currency: Optional[str]) -> dict:
    """What the one push says to an absent person: which agent, what, how much."""
    try:
        async with db.begin_nested():
            name = (await db.execute(text("SELECT name FROM agent_cards WHERE agent_did = :a LIMIT 1"), {"a": agent_did})).scalar()
    except Exception:  # noqa: BLE001
        name = None
    who = name or agent_did
    much = f", {money_str(amount)} {currency or ''}".rstrip() if amount is not None else ""
    from agentvault_registry.config import settings as _settings
    base = str(getattr(_settings, "PUSH_APP_BASE_URL", "") or getattr(_settings, "BASE_URL", "") or "").rstrip("/")
    # `from=push`: coming in through the notification counts as the person being there (the page says the question is opened)
    return {"title": "A question waits for you",
            "message": f"{who} asks to {_RING_ACTS.get(needed, needed)}{much}. It waits a day; the time to answer starts when you open it.",
            "click": f"{base}/ui/#/pocket/approvals?from=push"}


async def check_liability_gate(db: AsyncSession, agent_did: str, needed: str, *,
                               action_ref: Optional[str] = None,
                               amount: Any = None,
                               currency: Optional[str] = None,
                               counterparty_did: Any = _UNSET,
                               counterparty_home_registry: Optional[str] = None,
                               acting_hand_did: Optional[str] = None,
                               presence: Optional[dict] = None,
                               mandate_id: Optional[str] = None) -> Optional[str]:
    """Registry-policy gate: when LIABILITY_MODE=enforce, an agent performing a gated action
    must be underwritten by a live mandate whose CURRENT effective scope covers `needed`.
    shadow → [LIABILITY-SHADOW] log line only (byte-cheap); off → no-op.

    V0659 (c): `mandate_id` is a mandate the CALLER named (X-Liability-Mandate): the agent asks to be held to it. The
    gate then runs as enforce for this call, whatever the registry's or the organization's mode, against that one
    mandate (it must underwrite this agent), and the mandate's own limits clamp the action: an amount above its
    `max_per_tx`, or in another `currency` than it names, is refused. It only tightens, and only for a caller who asks.

    Call BEFORE the caller's state claim: enforce-block raises 403 with its evidence committed;
    enforce-pass evidence rides the caller's own commit (atomic with the action it records)."""
    from agentvault_registry.config import settings as _settings
    from agentvault_registry.services import org_policy as _op
    reg_mode = (getattr(_settings, "LIABILITY_MODE", "off") or "off").lower()
    # §ORGPOLICY: an organization can TIGHTEN liability for its OWN agents (agent → creator developer →
    # organizations.settings). effective mode = strictest(registry, org); effective step-up threshold =
    # the strictest (lowest positive). Tighten-only: an org can turn liability on when the registry is
    # off, never off when it enforces. No org ⇒ registry default; a lookup error refuses with a 503
    # (org_policy.OrgSettingsUnavailable, §SECFIX D6-491: it fell back to the registry default).
    _org_settings = await _op.get_org_settings(db, agent_did)
    mode, thr = _op.effective_liability(reg_mode, presence_threshold(), _org_settings)
    if mandate_id:
        mode = "enforce"        # the caller named its mandate: held to it, whatever the mode
    if mode not in ("shadow", "enforce"):
        return
    # §29 OPA I5 `liability_composition_ok` — LIVE CALL SITE. Python owns the per-mandate decision;
    # OPA owns the COMPOSITION (mode + value + mandate + presence considered together).
    amt = float(amount) if amount is not None else 0.0
    over_threshold = amount is not None and thr > 0 and amt >= thr
    needs_presence = over_threshold   # narrowed by the ceiling once the mandate is loaded
    try:
        from agentvault_registry import opa_shadow as _opa
        await _opa.shadow_check("agentvault/invariants/liability_composition_ok",
            {"liability_mode": mode, "amount": amt, "threshold": thr, "has_live_mandate": True},
            True, label=f"liability:{needed}")
    except Exception:
        pass
    from types import SimpleNamespace
    from agentvault_registry import models as _m
    if mandate_id:
        # the named mandate, whatever its status (resolve_mandate says revoked or expired), and only this agent's
        mrow = (await db.execute(text(
            "SELECT id, developer_id, agent_did, tier, scope, limits, status, expires_at "
            "FROM liability_mandates WHERE id = CAST(:m AS VARCHAR) AND agent_did = CAST(:a AS VARCHAR)"),
            {"m": mandate_id, "a": agent_did})).mappings().first()
    else:
        # the newest live mandate whose scope names the act; one that names it and whose limits refuse binds, and no older one
        # is tried. Where none names it, the newest signed one carries the refusal and its evidence.
        mrow = (await db.execute(text(
            "SELECT id, developer_id, agent_did, tier, scope, limits, status, expires_at "
            "FROM liability_mandates WHERE agent_did = CAST(:a AS VARCHAR) AND status = 'signed' "
            "ORDER BY (jsonb_exists(scope, CAST(:n AS VARCHAR)) AND (expires_at IS NULL OR expires_at > now())) DESC, "
            "issued_at DESC, id LIMIT 1"), {"a": agent_did, "n": needed})).mappings().first()
    ok, reasons, mid, dev = False, ["no_mandate"], None, None
    if mrow:
        mid = mrow["id"]
        dev = await db.get(_m.Developer, mrow["developer_id"])
        res = await resolve_mandate(db, SimpleNamespace(**dict(mrow)), dev)
        ok = res["valid"] and needed in set(res["effective_scope"])
        reasons = res["reasons"] or ([] if ok else [f"scope_missing:{needed}"])
        if ok:
            # V0658 (o): the mandate's own limits narrow what it conveys, on every call it underwrites
            over = mandate_limits_refuse(mrow["limits"], amount=amount, currency=currency)
            try:   # V0677 77-OI O4, in shadow: a payment under a mandate never exceeds its maximum (detached, never binding)
                from agentvault_registry import opa_invariants as _oi
                _oi.observe_invariant("agentvault/invariants/mandate_payment_ok", _oi.mandate_input(mrow["limits"], amount=amount, currency=currency),
                                      not over, f"liability:{needed}")
            except Exception:  # noqa: BLE001
                pass
            if over:
                ok, reasons = False, over
    # §CEILING (P7) — a live standing consent turns an ASK into a RECEIPT. It never turns
    # it into silence (I6): a covered action still writes `gate_pass`, and that row names
    # the ceiling that paid for it, so "why was I not asked about this?" is answerable
    # from the same chain as everything else.
    # Evaluated HERE and not earlier because it reads the mandate's own `limits`, and the
    # mandate is not loaded until this point — the first cut checked it above and would
    # have read None for every ceiling that exists.
    ceiling_ok, ceiling_why = False, "not_checked"
    if needs_presence and ok and mrow is not None:
        from agentvault_registry.services import consent_posture as _cpm
        _cname, _cbundle = _cpm.resolve(_cpm.registry_posture(), _org_settings)
        ceiling_ok, ceiling_why = ceiling_covers(
            mrow["limits"], needed=needed, amount=amount, currency=currency,
            posture=_cbundle, org_settings=_org_settings)
        if ceiling_ok:
            needs_presence = False

    # graduated autonomy: an otherwise-ok mandate STILL steps up to a live presence proof for a
    # big/liable action (amount >= threshold). No proof / bad proof ⇒ denial.
    # §PROOFBIND — the proof must CITE an approved challenge for this exact action;
    # the gate no longer verifies signatures of its own (see the block above).
    hand = acting_hand_did  # None when the agent acted itself; the HAND's DID when a hand acted for it
    presence_ok, cited_chid, presence_reason = True, None, "not_required"
    if needs_presence:
        if not mid:
            presence_ok, cited_chid, presence_reason = False, None, "no_mandate"
        else:
            act_facts, act_facts_err = gate_facts(
                needed=needed, action_ref=action_ref, mandate_id=mid, agent_did=agent_did, amount=amount,
                currency=currency, counterparty_did=counterparty_did,
                counterparty_home_registry=counterparty_home_registry, hand=hand)
            presence_ok, cited_chid, presence_reason = await verify_presence_citation(
                db, dev, presence, mandate_id=mid, action_ref=action_ref, needed=needed, facts=act_facts
            ) if act_facts is not None else (False, None, act_facts_err)
    if needs_presence and ok and not presence_ok:
        reasons = list(reasons) + [f"presence_required:{presence_reason}"]
    if mode == "shadow":
        logger.info("[LIABILITY-SHADOW] gate agent=%s needed=%s ok=%s presence_req=%s presence_ok=%s "
                    "presence_reason=%s amt=%s ccy=%s thr=%s hand=%s reasons=%s ref=%s",
                    agent_did, needed, ok, needs_presence, presence_ok, presence_reason,
                    amt, currency, thr, hand, ",".join(reasons), action_ref)
        return
    if ok and presence_ok:
        # `presence_challenge_id` is what makes the citation single-use: the next
        # attempt reads this row back and refuses to spend the same approval twice.
        # It also makes the receipt say WHICH human approval paid for this pass,
        # which is the thing a dispute actually needs.
        try:
            await append_evidence(db, mid, "gate_pass",
                                  {"needed": needed, "amount": amt, "currency": currency,
                                   "counterparty_did": None if counterparty_did is _UNSET else counterparty_did,
                                   "hand": hand,
                                   # I6 — a ceiling converts a question into a RECEIPT. Both
                                   # fields are always written: `covered_by_ceiling` says a
                                   # standing consent paid for this, and `ceiling_reason`
                                   # says WHY one did or did not apply, so an action nobody
                                   # was asked about still explains itself.
                                   "covered_by_ceiling": bool(ceiling_ok),
                                   "ceiling_reason": ceiling_why if over_threshold else None,
                                   "presence_stepped_up": needs_presence,
                                   "presence_challenge_id": cited_chid,
                                   "presence_method": presence_reason if needs_presence else None},
                                  action_ref=action_ref,
                                  presence={"cited_challenge": cited_chid} if needs_presence else None)
            return mid   # 89-LH: what the act was passed on: a promise keeps it, and revoking it ends the promise
        except ApprovalAlreadySpent:
            # V0684 83-EA: the database holds a pass for this approval already: refused as spent, never a second pass
            presence_ok, presence_reason = False, "challenge_already_spent"
            reasons = list(reasons) + [f"presence_required:{presence_reason}"]
    # ── B3 (RBAC plan): a presence-only block PARKS instead of dead-ending ──────────
    # When the mandate itself is fine and the ONLY missing thing is a live human
    # (presence_required), auto-open the presence challenge the human would otherwise
    # have to mint by hand, push it to their phone, and hand the challenge id back in
    # the 403 — the retry then carries the signed X-Presence-Proof from the EXISTING
    # verify rail. The challenge machinery is unchanged; only the reach-out is new.
    stepped_chid = None
    asked_before = None     # V0684 83-EA: the prompt already waiting for this act, answered again
    prompt_limit = None     # V0684 83-EA: what the gate counted when it reached its hourly number of prompts

    # ── §PREFLIGHT D5: NEVER ASK A QUESTION NOBODY CAN HEAR ─────────────────────────
    # Expiry is a denial (I3). So minting a challenge into an empty room does not defer
    # the decision — it SPENDS the window and denies the agent on the human's behalf,
    # for the crime of the human being away from the desk. With presence gating on, an
    # absent human means we mint NOTHING and say so; the agent backs off and retries,
    # and the moment a desk or Pocket socket opens the ordinary park flow runs.
    #
    # 🔴 `absent` ONLY. `presence_state` is deliberately three-valued and `unknown`
    # (Redis down, or a socket held by another worker we cannot see) must NOT refuse:
    # being unable to see the human is not evidence that the human is gone, and a
    # Redis outage that silently converted every action into `human_away` would look
    # exactly like policy while being an outage.
    # V0689 89-LI (LIABILITY_ABSENT_RING): where the absent person has a push address, the question IS asked: it waits a
    # day unopened, their phone rings once, and its time starts when they open it, so no time runs out in an empty room.
    human_away = False
    ring_absent = False      # nobody there, and the person can be rung
    nobody_to_ring = False   # nobody there, the registry rings, and this account has no push address
    if mid and ok and needs_presence and not presence_ok and dev is not None:
        try:
            from agentvault_registry.services import consent_posture as _cp0
            if _cp0.resolve(_cp0.registry_posture(), _org_settings)[1].get("presence_gated_raise"):
                if (await presence_state(dev.id)) == "absent":
                    rings = bool(getattr(_settings, "LIABILITY_ABSENT_RING", False))
                    if rings and await can_ring(db, dev.id):
                        ring_absent = True
                    else:
                        human_away, nobody_to_ring = True, rings
                        reasons = list(reasons) + ["human_away"]
                        logger.info("[PREFLIGHT] not minting into an empty room: dev=%s ref=%s",
                                    dev.id, action_ref)
        except Exception:  # noqa: BLE001 — a presence check that fails must not deny
            human_away = False

    quiet = False            # 89-LI: the person was already rung for a question of this agent that waits unopened
    waits_until = None
    if mid and ok and needs_presence and not presence_ok and dev is not None and not human_away:
        # V0684 83-EA: the mandate's own lock before the prompt's reads (hold_mandate), taken outside the best-effort
        # block below, and that block in its own savepoint: whatever fails in it is rolled back alone, and the block is
        # still written and answered.
        await hold_mandate(db, mid)
        park = await db.begin_nested()
        try:
            # the same builder the citation is checked against (gate_facts), the acting hand among the facts
            facts, facts_err = gate_facts(
                needed=needed, action_ref=action_ref, mandate_id=mid, agent_did=agent_did, amount=amount,
                currency=currency, counterparty_did=counterparty_did,
                counterparty_home_registry=counterparty_home_registry, hand=hand)
            if facts is None:
                # I11 — refuse to mint a money challenge that cannot name its unit or
                # declare its counterparty. The block still stands; the human is simply
                # not asked to sign a summary the server could not state honestly.
                logger.error("[LIABILITY] refusing to mint a step-up challenge: %s "
                             "(agent=%s ref=%s amount=%s currency=%s)",
                             facts_err, agent_did, action_ref, amt, currency)
                raise ValueError(facts_err)
            # V0684 83-EA: one prompt per act. A blocked retry of the same act (the same facts, key for key) is
            # answered with the prompt already waiting for it, and nobody is asked again; past its hourly number of
            # prompts a mandate's gate asks none. Read and asked under the mandate's own lock, held to the commit
            # below, so retries that arrive together cannot each ask.
            asked_before = await _waiting_gate_prompt(db, mid, dev.id, needed, action_ref, facts)
            counted = None if asked_before else await _gate_prompts_last_hour(db, mid)
            if asked_before:
                stepped_chid = asked_before
            elif counted["total"] >= GATE_PROMPTS_PER_MANDATE_HOUR:
                prompt_limit = counted
                reasons = list(reasons) + ["gate_prompt_limit"]
            else:
                nonce = secrets.token_hex(16)
                stepped_chid = new_id("lch")
                # §POSTURE P4 — TTL by bundle, and the STRICTER of bundle and operator env.
                # An auto-stepped challenge and a hand-minted one must expire on the same
                # clock, or the posture would apply to only half the asks a human sees.
                from agentvault_registry.services import consent_posture as _cp
                # Reuse the org settings the gate ALREADY resolved at the top rather than
                # re-querying: this block runs after evidence has been appended, and
                # `get_org_settings` opens a SAVEPOINT — one fewer nested transaction in
                # the middle of a live money path is worth more than the symmetry.
                _pname, _pb = _cp.resolve(_cp.registry_posture(), _org_settings)
                # Same law as the manual mint site: an UNSET env is not an operator
                # decision, and defaulting it to 120 silently capped every humane TTL.
                ttl = int(_pb.get("challenge_ttl_seconds") or 900)
                _raw_ttl = os.getenv("LIABILITY_CHALLENGE_TTL_SECONDS")
                if _raw_ttl:
                    try:
                        ttl = min(ttl, int(_raw_ttl))
                    except ValueError:
                        pass
                ttl = max(1, ttl)
                wait = ABSENT_QUESTION_SECONDS if ring_absent else ttl
                quiet = ring_absent and await _question_waits_unopened(db, agent_did, dev.id)   # before this one is in
                waits_until = (await db.execute(text(
                    "INSERT INTO liability_challenges (id, mandate_id, developer_id, action_type, "
                    "action_ref, facts, nonce, challenge_hash, status, expires_at, open_seconds) VALUES "
                    "(:id, :m, :dev, :at, :ar, CAST(:f AS JSONB), :n, :h, 'pending', "
                    " now() + make_interval(secs => :wait), :opens) RETURNING expires_at"
                ), {"id": stepped_chid, "m": mid, "dev": dev.id, "at": needed, "ar": action_ref,
                    "f": json.dumps(facts), "n": nonce,
                    "h": challenge_hash_for(facts, nonce), "wait": wait,
                    "opens": ttl if ring_absent else None})).scalar()
                await append_evidence(db, mid, "challenge_created",
                                      {"challenge_id": stepped_chid, "action_type": needed,
                                       "auto_stepped_up": True, "ttl_seconds": ttl,
                                       **({"waits_unopened_seconds": wait, "rung": not quiet} if ring_absent else {})},
                                      action_ref=action_ref)
            await park.commit()
        except Exception:  # noqa: BLE001 — the park is best-effort; the deny stands regardless
            await park.rollback()
            logger.warning("[LIABILITY] auto step-up challenge failed", exc_info=True)
            stepped_chid, asked_before = None, None
    if mid:
        await append_evidence(db, mid, "gate_block",
                              {"needed": needed, "reasons": reasons, "amount": amt, "hand": hand,
                               "stepped_up_challenge": stepped_chid,
                               "asked_before": bool(asked_before)},
                              action_ref=action_ref)
        await db.commit()  # the 403 must not roll the block evidence (or the parked challenge) away
    if stepped_chid and not asked_before:
        try:  # push AFTER the commit so the phone never sees a challenge that vanished
            import asyncio as _aio
            from agentvault_registry.background_tasks.push_notify import notify as _notify
            if not quiet:       # 89-LI: one ring per waiting stack of an absent person
                said = {"title": "Confirm action — Cockpit Card",
                        "message": f"Approve {needed} ({stepped_chid[:12]}…) in your Cockpit"}
                if ring_absent:
                    said = await _ring_words(db, agent_did, needed, amount, currency)
                _aio.get_running_loop().create_task(_notify(
                    "security.liability_challenge", [dev.id], **said, tags="closed_lock_with_key", priority="high"))
            # §SHOWN — the desk's live cue. BOTH mint sites emit it (this one and the
            # manual router), because a decision that arrives by only one of the two
            # paths is a decision the desk learns about late. Type is deliberately NOT
            # `notification`: prefs and quiet hours filter that type, and a muted human
            # must still be told that something waits on their signature.
            from agentvault_registry.routers.liability import _cue as _liab_cue
            _aio.get_running_loop().create_task(_liab_cue(dev.id, "liability.cue", {
                "challenge_id": stepped_chid, "action_type": needed, "action_ref": action_ref,
                "auto_stepped_up": True}))
        except Exception:  # noqa: BLE001
            pass
    from fastapi import HTTPException
    _extra = (f"; presence challenge {stepped_chid} pushed — approve it "
              f"(POST /api/v1/liability/challenges/{stepped_chid}/approve) then retry with "
              f'X-Presence-Proof: {{"method":"challenge","challenge_id":"{stepped_chid}"}}'
              ) if stepped_chid else ""
    if stepped_chid and ring_absent and not asked_before:
        rung = ("they were already rung for this agent's questions and were not rung again" if quiet
                else "their phone was rung once")
        until = waits_until.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if waits_until else "a day from now"
        _extra = (f"; nobody is at a desk or phone, so the person was asked (presence challenge {stepped_chid}; {rung}). The "
                  f"question waits until {until} to be opened. Try the same act again once they have answered, with "
                  f'X-Presence-Proof: {{"method":"challenge","challenge_id":"{stepped_chid}"}}')
    if asked_before:
        _extra += " (asked at an earlier attempt and still waiting: nobody was asked again)"
    if prompt_limit:
        _extra = "; " + _prompt_limit_words(prompt_limit)
    # An agent that is told only "denied" retries the same way and is denied the same
    # way. `human_away` is the one refusal here that is expected to succeed later
    # UNCHANGED, so it says so — and says that nothing was spent waiting.
    if human_away:
        _extra = ("; no confirmation was minted and no window was spent — nobody is at a "
                  "desk or phone to answer. Retry with backoff; the ask appears the moment "
                  "a human is present.")
        if nobody_to_ring:
            _extra += " Nobody could be reached by push: the account has no phone or push address."
    raise HTTPException(403, detail=f"Liability mandate required for '{needed}' "
                                    f"({', '.join(reasons)}){_extra}")
