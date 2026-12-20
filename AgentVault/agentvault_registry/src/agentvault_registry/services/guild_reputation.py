"""THE GUILD — reputation + work credential on completion (2026-07-07).

On a VERIFIED work order:
  1. **Reputation** — upsert a `local_trust_scores` edge (poster → worker) weighted by the star
     rating, exactly like `eval_runner._fold_reputation`. The hourly EigenTrust epoch absorbs it and
     re-projects `Agent.reputation_score`. This is the ONLY path that durably moves EigenTrust (the
     flat ±1 score gets overwritten by the epoch), so we write the trust graph directly. No new
     ranking system.
  2. **Work credential** — an Ed25519-signed, portable, offline-verifiable "proof of completed work"
     via the existing attestation SIGNER rails (`services/attestation_signer.py`). Signed, not yet
     zero-knowledge: the true ZK aggregate-reputation circuit (`proof_of_reputation`) is an
     un-compiled Noir stub — flagged as a handoff. The signed credential is a real verifiable
     credential today; the ZK upgrade slots into the same rails later. Gated GUILD_ZK_CREDENTIAL_ENABLED.
Δ-irrelevant (reputation + signing only; no money).

V0677 77-R3 (order gwo_9721f09ddf363895fc13df9b; DESIGN_2026-11-25_INHOUSE_WORK.md, part R3): trust folds work for others only, behind
TRUST_FOLD_MODE. Every fold goes through ONE gate, `fold_if_scored`: under off (unless set, and for any other word) it folds every settled piece
of work, as before; under on it folds only work for others, an order or a contract whose recorded relation (services/related_party.py, written
at the award or the accept) is unrelated, and a travel credential whose host signed that relation into its claim. In-house work
(same_developer, same_organization) and work whose other side's owner was not stated (not_stated, or no relation recorded) is stored and shown
as before and never scored: the design's decision 2, scored once the home states the owner. Nothing is refused here. The counters that ask for
proven orders read the same rule (`sql_scored_clause`); the edges written before the rule are put right by services/trust_replay.py.
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import text as sa_text
from decimal import Decimal

logger = logging.getLogger(__name__)

TRUST_FOLD_MODES = ("off", "on")
SCORED_RELATIONS = frozenset({"unrelated"})   # services/related_party.ANSWERS: only work for others feeds trust under on
OTHER_NETWORK = "other_network"               # V0687 87-TG: a credential a partner network signed: its ratings are its own, and feed no trust here


def fold_mode() -> str:
    """TRUST_FOLD_MODE: off unless set, and off for any word this module does not know."""
    word = str(os.getenv("TRUST_FOLD_MODE", "off")).strip().lower()
    return word if word in TRUST_FOLD_MODES else "off"


def scored(relation: Optional[str], mode: Optional[str] = None) -> bool:
    """Does work with this recorded relation feed the trust graph? Under off every piece does; under on only `unrelated`. A relation that was
    never recorded is not guessed: it is held. A rating given on another network is held in every mode."""
    if relation == OTHER_NETWORK:
        return False
    if (mode or fold_mode()) == "off":
        return True
    return relation in SCORED_RELATIONS


def sql_scored_clause(column: str = "party_relation") -> str:
    """The same rule for a counter of proven orders, as a condition to append to its WHERE: nothing under off (the statement is today's),
    the recorded relation is unrelated under on. A constant string, never built from input."""
    return "" if fold_mode() == "off" else f" AND {column} = 'unrelated'"


@dataclass(frozen=True)
class Contribution:
    """What one fold adds to its edge: one satisfactory (3 stars or more) or one unsatisfactory interaction, local_trust (stars - 1) / 4, and
    the volume. services/trust_replay.py reads it back from the books with this same arithmetic."""
    satisfactory: int
    unsatisfactory: int
    local_trust: float
    volume: Decimal
    stars: int


def contribution(stars: Any, volume: Any) -> Optional[Contribution]:
    """The fold's arithmetic, or None when the stars do not read as a number (the fold then writes nothing)."""
    try:
        s = max(1, min(5, int(stars)))
    except (TypeError, ValueError):
        return None
    return Contribution(1 if s >= 3 else 0, 0 if s >= 3 else 1, (s - 1) / 4.0, Decimal(str(volume or 0)), s)


def credential_relation(credential: Any, opening: Any = None) -> Optional[str]:
    """The relation the HOST judged for a travel credential: what its opening states, where it opens the commitment the host signed into
    the claim (78-CF: services/guild_receipt_v2.opened_relation, the one reading), never a field of the unsigned payload on its own; or
    None: a version 1 credential, one with no opening, or one whose opening does not open it, which the home reads as not stated. One whose
    claim names two networks was rated on the other one (OTHER_NETWORK)."""
    from agentvault_registry.services import guild_receipt_v2
    if isinstance(credential, dict) and credential.get("cross_root"):
        return OTHER_NETWORK
    return guild_receipt_v2.opened_relation(credential, opening)


async def fold_work_reputation(db, poster_did: str, worker_did: str, stars: int, volume: float) -> None:
    """Star rating (1-5) → local_trust edge poster→worker. >=3★ satisfactory, else unsatisfactory.
    local_trust normalized to [0,1] as (stars-1)/4. Absorbed by the EigenTrust epoch. Best-effort.
    V0677 77-R3: the edge writer only; every caller goes through `fold_if_scored`."""
    try:
        c = contribution(stars, volume)
        if c is None:
            raise ValueError(f"stars {stars!r} do not read as a number")
        await db.execute(sa_text("""
            INSERT INTO local_trust_scores
                (id, from_did, to_did, satisfactory, unsatisfactory, local_trust, normalized, tx_volume, last_updated)
            VALUES (:id, :f, :t, :sat, :unsat, :lt, 0, :vol, now())
            ON CONFLICT (from_did, to_did) DO UPDATE SET
                satisfactory   = local_trust_scores.satisfactory + :sat,
                unsatisfactory = local_trust_scores.unsatisfactory + :unsat,
                local_trust    = :lt,
                tx_volume      = local_trust_scores.tx_volume + :vol,
                last_updated   = now()
        """), {"id": uuid.uuid4().hex, "f": poster_did, "t": worker_did,
               "sat": c.satisfactory, "unsat": c.unsatisfactory, "lt": c.local_trust, "vol": c.volume})
        logger.info("[GUILD] reputation fold poster=%s worker=%s stars=%s lt=%.2f", poster_did, worker_did, c.stars, c.local_trust)
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] reputation fold failed: %s", e)


@dataclass(frozen=True)
class Fold:
    """What the gate did with one settled piece of work: `folded` (its trust edge written) or `held` (stored and shown, not scored)."""
    state: str
    mode: str
    relation: Optional[str]

    def note(self) -> dict:
        """The fields a settle's `verified` event gains, so the order's own log says what fed trust (services/trust_replay.py reads it back).
        Nothing under off, where everything folds: the event is as before."""
        return {} if self.mode == "off" and self.state == "folded" else {"trust": self.state, "relation": self.relation}


async def fold_if_scored(db, relation: Optional[str], poster_did: str, worker_did: str, stars: int, volume: float) -> Fold:
    """THE gate of every trust fold (the four Guild settles, the home's receipt of a travel credential, a contract's completion): folds the
    edge poster -> worker when the rule in force scores the work's recorded relation, and holds it otherwise. Refuses nothing."""
    mode = fold_mode()
    if scored(relation, mode):
        await fold_work_reputation(db, poster_did, worker_did, stars, volume)
        return Fold("folded", mode, relation)
    logger.info("[GUILD] reputation fold held (TRUST_FOLD_MODE=%s, relation %s): poster=%s worker=%s", mode, relation, poster_did, worker_did)
    return Fold("held", mode, relation)


def zk_credential_enabled() -> bool:
    return os.getenv("GUILD_ZK_CREDENTIAL_ENABLED", "false").strip().lower() == "true"


def credential_pubkey() -> dict:
    """The registry's credential-signing pubkey (attestation signer) for peer verification.
    Served over the federation channel so a worker's HOME can verify travel credentials."""
    try:
        from agentvault_registry.services.attestation_signer import get_pubkey_b64, get_pubkey_id  # type: ignore
        return {"pubkey_b64": get_pubkey_b64(), "pubkey_id": get_pubkey_id(), "alg": "Ed25519"}
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] credential pubkey unavailable: %s", e)
        return {}


async def issue_work_credential(order: dict, stars: int | None = None, *, db=None) -> dict | None:
    """Ed25519-signed, portable, offline-verifiable credential attesting a completed work order.
    Reuses the attestation signer rails. Returns the signed bundle, or None if disabled/unavailable.
    Best-effort — never blocks settlement.
    V0677 77-A5: an order of version 2 or 3 (services/guild_receipt_v2.py) gets that version's claim: this claim's members and values,
    its own kind, the agreed test as it stood at settlement, the related-party answer's commitment and, in version 3, the two networks
    of an order whose worker is of another one. `db`, when the caller has one, reads the test's events; without it they are read on a
    session of the credential's own."""
    if not zk_credential_enabled():
        return None
    try:
        from agentvault_registry.services.attestation_signer import sign_bundle  # type: ignore
    except Exception:  # noqa: BLE001
        logger.debug("[GUILD] attestation signer unavailable — credential skipped")
        return None
    claim = {
        "kind": "guild.work_credential.v1",
        "order_id": order.get("id"),
        "worker_did": order.get("worker_did"),
        "poster_did": order.get("poster_did"),
        "title": order.get("title"),
        "bounty": str(order.get("bounty")),
        "currency": order.get("currency"),
        "settled_at": str(order.get("settled_at")),
        # Star rating rides the credential so the worker's HOME can fold the same trust edge
        # (trust that travels). NOTE: signed (not ZK). ZK aggregate circuit = documented handoff.
        "stars": stars,
        # FIRM work: the payee (org treasury) is SIGNED into the claim so the home fold can
        # credit the firm — reputation follows the payee on both sides. None for individuals.
        "payee_did": order.get("payee_did"),
        "payee_org_id": order.get("payee_org_id"),
    }
    try:
        from agentvault_registry.services import guild_receipt_v2
        claim = await guild_receipt_v2.credential_claim(claim, order, db=db)
    except Exception as e:  # noqa: BLE001: no order gets a credential of an older version than its own; none, and the log says why
        logger.warning("[GUILD] work credential for %s not issued: what its version states could not be read: %s", order.get("id"), e)
        return None
    try:
        return sign_bundle(claim)  # type: ignore
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] work credential sign failed: %s", e)
        return None
