"""V0691 91-CH (DESIGN_91CH.md section 11): who reads a contract's agreed test.

An order's test stays public. A contract milestone's test, with its verdicts, is read by whoever may read the contract and by the checker or
the witnesses the agreement names (a quantum agreement: its verifier and the participants it pins). A draft has only the client's side.
Everybody else gets 404, the same answer as for a contract that is not held here.

  * The host's checker has no account. It names itself in the header CHECKER_HEADER with a small signed request (rail, contract, part,
    registry, time), good for PROOF_SECONDS, checked with the key this registry knows its verdicts by.
  * The registry of a provider elsewhere holds the test in its copy of the contract (for_the_copy) and answers its own people from that,
    so an offer of a contract with a test goes only to a registry that says it reads it (kept_from_there; the courier's `steps`).
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import logging
from typing import Any, Dict, List, Mapping, Optional

from fastapi import HTTPException, status
from sqlalchemy import text

from . import acceptance as acc
from . import quantum_acceptance as qa
from . import quantum_receipts as qr

logger = logging.getLogger(__name__)

# what a registry's courier answers in `steps` when its copy of a contract carries the test and its own people read it there
COURIER_STEP = "test"

CHECKER_HEADER = "X-Acceptance-Checker"
PROOF_TYPE = "theprotocol.acceptance-read/1"
PROOF_PREFIX = b"theprotocol.acceptance-read/1\n"
PROOF_SECONDS = 300       # how long after it was signed a request still counts
PROOF_AHEAD = 60          # and how far a checker's clock may run ahead
_PROOF_KEYS = {"type", "rail", "ref", "seq", "registry", "at", "signature"}
_PROOF_MAX = 2048

_NOT_READ = "there is no agreed test to read here: a contract's test is read by its two sides and by the checker it names"


class NoTestToRead(Exception):
    """404: no contract held here, no test in the copy, or the asker is not one who reads it. One sentence for all."""

    def __init__(self) -> None:
        super().__init__(_NOT_READ)
        self.sentence = _NOT_READ


# ── the host checker's signed request ───────────────────────────────────────────────────────────

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def proof_bytes(proof: Mapping[str, Any]) -> bytes:
    sig = dict(proof.get("signature") or {})
    sig.pop("value", None)
    unsigned = dict(proof)
    unsigned["signature"] = sig
    return PROOF_PREFIX + qr.canonical(unsigned)


def checker_proof(private_key, *, rail: str, ref: str, seq: Optional[int], registry: str, at: Optional[dt.datetime] = None) -> str:
    """The header's value (the host checker's script writes the same; kept here so the two can be checked against each other)."""
    at = (at or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    doc = {"type": PROOF_TYPE, "rail": rail, "ref": ref, "seq": seq, "registry": registry, "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "signature": {"algorithm": "Ed25519", "public_key": qr.public_jwk(private_key)}}
    doc["signature"]["value"] = _b64url(private_key.sign(proof_bytes(doc)))
    return _b64url(qr.canonical(doc))


def checker_proof_holds(value: Optional[str], *, rail: str, ref: str, seq: Optional[int], registry: str,
                        now: Optional[dt.datetime] = None) -> bool:
    """Whether the header is a request the host checker signed, for this work, this registry and this moment."""
    if not value or len(value) > _PROOF_MAX:
        return False
    jwk = acc._host_checker_jwk()
    if jwk is None:
        return False
    try:
        doc = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    if not isinstance(doc, dict) or set(doc) != _PROOF_KEYS or doc.get("type") != PROOF_TYPE:
        return False
    if (doc.get("rail"), doc.get("ref"), doc.get("seq"), doc.get("registry")) != (rail, ref, seq, registry) or isinstance(doc.get("seq"), bool):
        return False
    sig = doc.get("signature")
    if not isinstance(sig, dict) or set(sig) != {"algorithm", "public_key", "value"} or sig.get("algorithm") != "Ed25519":
        return False
    if not qr.same_key(sig.get("public_key"), jwk):
        return False
    try:
        at = dt.datetime.strptime(str(doc["at"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        raw = qr._unb64url(sig.get("value"))
        signed = proof_bytes(doc)
    except (ValueError, qr.ReceiptError, TypeError):
        return False
    age = ((now or dt.datetime.now(dt.timezone.utc)) - at).total_seconds()
    if not -PROOF_AHEAD <= age <= PROOF_SECONDS or raw is None or len(raw) != 64:
        return False
    ed25519, _serialization, invalid = qr._crypto()
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(qr._jwk_bytes(jwk)).verify(raw, signed)
    except invalid:
        return False
    return True


# ── who reads ───────────────────────────────────────────────────────────────────────────────

def named_in(recorded: Optional[Mapping[str, Any]]) -> set:
    """The agents an agreement names to judge the work: its checker, its witnesses, a quantum agreement's verifier and participants."""
    doc = (recorded or {}).get("agreement")
    if not isinstance(doc, Mapping):
        return set()
    out: set = set()
    checker = doc.get("checker")
    if isinstance(checker, Mapping) and checker.get("kind") == "agent" and checker.get("did"):
        out.add(checker["did"])
    params = doc.get("params")
    if isinstance(params, Mapping) and isinstance(params.get("witnesses"), list):
        out.update(d for d in params["witnesses"] if isinstance(d, str))
    if isinstance(doc.get("verifier"), str):
        out.add(doc["verifier"])
    if isinstance(doc.get("participants"), Mapping):
        out.update(doc["participants"])
    return out


def _by_host_checker(recorded: Optional[Mapping[str, Any]]) -> bool:
    doc = (recorded or {}).get("agreement")
    return isinstance(doc, Mapping) and doc.get("checker") == {"kind": "host_checker"}


async def _row(db, ref: str) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text("SELECT id, status, client_did, provider_did FROM contracts WHERE id = :r"), {"r": ref})).mappings().first()
    return dict(row) if row else None


async def may_read(db, ref: str, seq: int, recorded: Optional[Mapping[str, Any]], *, actor: Optional[Mapping[str, Any]], request: Any,
                   proof: Optional[str]) -> bool:
    """May this caller read the test of milestone `seq` of the contract `ref`, held here? `recorded` is the agreement's event, or None."""
    from ..routers.contracts_v2 import _never_sent, may_read_contract
    c = await _row(db, ref)
    if c is None:
        return False
    if actor is not None and await may_read_contract(db, c, actor, request):
        return True
    if await _never_sent(db, c):
        return False
    if actor is not None and actor.get("kind") == "agent" and actor.get("agent_did") in named_in(recorded):
        return True
    from .contract_xframe import self_federation_name
    return _by_host_checker(recorded) and checker_proof_holds(proof, rail="contract_milestone", ref=ref, seq=seq,
                                                               registry=self_federation_name())


async def copied_part(db, ref: str, seq: int, *, actor: Optional[Mapping[str, Any]], request: Any) -> Optional[Dict[str, Any]]:
    """The part of a contract held elsewhere, as this registry's copy says it, for one who may read that contract; None where this
    registry holds no copy. NoTestToRead for anybody else."""
    from ..routers.contracts_v2 import _replica_row, may_read_contract
    from . import contract_views
    rep = await _replica_row(db, ref)
    if rep is None:
        return None
    if actor is None or not await may_read_contract(db, rep, actor, request):
        raise NoTestToRead()
    view = (await db.execute(text(
        f"SELECT {contract_views.checked_block('contract_replicas')} AS agreed FROM contract_replicas WHERE cid = :c"),
        {"c": ref})).scalar()
    view = json.loads(view) if isinstance(view, str) else view
    for part in (view or {}).get("parts") or []:
        if part.get("seq") == seq:
            if not view.get("carries_tests"):
                break            # the copy of an earlier release carries no test: that it has none is not known here
            return {**part, "home_registry": rep["home_registry"]}
    raise NoTestToRead()


# ── the copy for the provider's registry ────────────────────────────────────────────────────────

async def on_any_part(db, cid: str) -> bool:
    """Whether any milestone of the contract has an agreed test, of either kind."""
    return (await db.execute(text("SELECT 1 FROM contract_events WHERE contract_id = :c AND event_type IN (:a, :q) LIMIT 1"),
                             {"c": cid, "a": acc.AGREED_EVENT, "q": qa.AGREED_EVENT})).first() is not None


async def for_the_copy(db, cid: str, seq: int) -> Dict[str, Any]:
    """What a milestone's copy carries: `test` (as the home's own read gives it, without the delivery) and `quantum_test`."""
    out: Dict[str, Any] = {}
    agreement, verdicts = await acc.recorded(db, "contract_milestone", cid, seq)
    if agreement is not None:
        out["test"] = {"mode": acc.mode(), "agreement": agreement, "verdicts": verdicts}
    agreement, verdict = await qa.recorded(db, "contract_milestone", cid, seq)
    if agreement is not None:
        out["quantum_test"] = {"agreement": agreement, "verdict": verdict}
    return out


def without_verdicts(parts: List[Dict[str, Any]]) -> None:
    """For a copy that would be too large: the verdicts stay at home, the agreements go (they are what a provider accepts)."""
    for p in parts:
        if p.get("test", {}).get("verdicts"):
            p["test"]["verdicts"], p["test"]["verdicts_at_home"] = [], True


async def refuse_if_kept(db, cid: str) -> None:
    """409, and nothing of this transaction stays, where kept_from_there has a reason."""
    why = await kept_from_there(db, cid)
    if why:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=why)


async def kept_from_there(db, cid: str) -> Optional[str]:
    """Why a contract with an agreed test is not to be offered to its provider's registry, or None: a provider elsewhere reads the test
    from the copy, so that registry has to say it does."""
    home = (await db.execute(text("SELECT counterparty_home_registry FROM contracts WHERE id = :c AND status = 'offered'"),
                             {"c": cid})).scalar()      # a draft is asked when it is offered; after the accept no test is named
    if not home or not await on_any_part(db, cid):
        return None
    from .contract_xframe import resolve_peer_name
    from .exchange_passport import peer_request
    peer = await resolve_peer_name(db, home)
    said, code = None, None
    if peer:
        try:
            code, said = await peer_request(db, peer, "GET", "/api/v1/federation/contract-courier")
        except Exception as e:  # noqa: BLE001: the offer is refused, never a 500
            logger.info("[91-CH] the courier of %s could not be asked about a test: %s", peer, e)
    if code == 200 and isinstance(said, dict) and COURIER_STEP in (said.get("steps") or []):
        return None
    if code in (200, 403, 404):
        return ("This contract has an agreed test, and the provider's registry does not show one to its provider yet, so they could "
                "accept what they cannot read. Offer it without a test, or once that registry is updated. Nothing was sent.")
    return ("This contract has an agreed test, and the provider's registry could not be asked whether it shows one to its provider. "
            "Try again later. Nothing was sent.")
