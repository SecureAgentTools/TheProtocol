"""V0688 87-HK and 87-KS: the key an agent made itself, as far as this registry knows it (migrations 0326 and 0327).

There is one record for it, with at most one key in force per agent, in one of two ways:

- **noted** (`note`): the agent sent a certificate request instead of taking a key pair (services/agent_certificate), and the key
  is the one its latest certificate is for. An enrollment without a request ends it, because the certificate the agent then has is
  for a key that came from the registry or from SPIRE's agent;
- **held** (`take`): the agent handed its key over and proved that it has it (services/agent_sign_in.proof). From then on this
  registry holds the key for the agent: it signs the agent's sign-in, and it is the only key that gets a certificate for this
  agent (`certificate_for`). Nothing but the agent's owner ends that (`release`), for both uses at once. A released key is never
  taken again for this agent, neither for the sign-in nor for a certificate.

What the record says: this registry never saw the private key. It does not say where the agent keeps it; that would take the
chip's own proof.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Tuple

from sqlalchemy import text

from agentvault_registry.core.typed_refusal import TypedRefusal

# earlier keys kept per agent: an agent that sent another key every time would grow the table otherwise. A key its owner
# released is not one of them: it stays, so that it is never taken again.
KEPT = 20
BY_AGENT = "agent"
BY_OWNER = "owner"


class KeyHeld(TypedRefusal):
    """409: this registry holds a key for the agent, and what was asked for is for another one, or for none."""

    def __init__(self, key_id: str):
        super().__init__(409, f"This registry holds this agent's own key, {key_id}, and no other: a certificate is issued on a "
                              f"certificate request for that key alone, and another key is taken only after the agent's owner has "
                              f"released this one (on the agent's page).", "own_key_held")
        self.context = {"key_id": key_id}


class KeyReleased(TypedRefusal):
    """The agent's owner released this key: 409 for a certificate or for taking it again, 401 at the sign-in."""

    def __init__(self, key_id: str, status_code: int = 409):
        super().__init__(status_code, f"The owner of this agent released its key {key_id}. A released key signs the agent in no "
                                      f"more, gets no certificate and is not taken again: the agent needs a new key.",
                         "own_key_released", headers={"WWW-Authenticate": "Bearer"} if status_code == 401 else None)
        self.context = {"key_id": key_id}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


async def _lock(db: Any, did: str) -> None:
    """One change at a time to an agent's keys: two of them would both find none in force."""
    await db.execute(text("SELECT 1 FROM agents WHERE did = :d FOR UPDATE"), {"d": did})


async def held(db: Any, did: str, *, lock: bool = False) -> Any:
    """The key this registry holds for the agent, or None. lock: with the agent's row locked until the caller's transaction
    ends, so the answer still holds when the caller writes."""
    if lock:
        await _lock(db, did)
    return (await db.execute(text(
        "SELECT id, alg, key_id, public_key, held_at, signed_in_at FROM agent_own_keys "
        "WHERE agent_did = :d AND held_at IS NOT NULL AND ended_at IS NULL"), {"d": did})).first()


async def holders(db: Any) -> FrozenSet[str]:
    """The agents whose own key this registry holds."""
    return frozenset((await db.execute(text(
        "SELECT agent_did FROM agent_own_keys WHERE held_at IS NOT NULL AND ended_at IS NULL"))).scalars())


async def for_sign_in(db: Any, did: str, key_id: Optional[str]) -> Any:
    """The key a sign-in is to be checked with: the one it names, held now or released by the owner since, or the one held now
    when it names none."""
    if key_id is None:
        named, more = "ended_at IS NULL", {}
    else:
        named, more = "key_id = :k", {"k": key_id}
    return (await db.execute(text(
        f"SELECT id, key_id, public_key, ended_at FROM agent_own_keys WHERE agent_did = :d AND held_at IS NOT NULL AND {named}"),
        {"d": did, **more})).first()


async def signed_in(db: Any, row_id: int, now: dt.datetime) -> Optional[bool]:
    """Write down that this held key signed its agent in. Answers whether it was the first time; None when the key was released
    meanwhile. The caller commits before it hands out a token."""
    row = (await db.execute(text(
        "UPDATE agent_own_keys SET signed_in_at = COALESCE(signed_in_at, :t), last_signed_in_at = :t "
        "WHERE id = :i AND ended_at IS NULL RETURNING signed_in_at = :t"), {"t": now, "i": row_id})).first()
    return None if row is None else bool(row[0])


async def _released(db: Any, did: str, key_id: str) -> bool:
    return (await db.execute(text("SELECT 1 FROM agent_own_keys WHERE agent_did = :d AND key_id = :k AND ended_by = :by"),
                             {"d": did, "k": key_id, "by": BY_OWNER})).first() is not None


async def certificate_for(db: Any, did: str, csr: Any, *, lock: bool = False) -> bool:
    """Whether this registry holds the agent's own key, once the certificate that is asked for may be issued. `csr` is the
    agent's certificate request, or None when it wants a key pair or the Workload API instead. While a key is held only a request
    for that key is answered (KeyHeld), and one for a released key never is (KeyReleased).

    Signing takes a moment, and a key can be taken or released meanwhile: the caller asks once before it, and once more with
    `lock` before it writes or hands anything out."""
    from agentvault_registry.services import agent_certificate
    from agentvault_registry.services.agent_spire import _build_spiffe_id
    key = await held(db, did, lock=lock)
    if csr is None:
        if key is not None:
            raise KeyHeld(key.key_id)
        return False
    asked = agent_certificate.describe(agent_certificate.read(csr, _build_spiffe_id(did))[0])
    if key is not None and key.public_key != asked["public_key"]:
        raise KeyHeld(key.key_id)
    if key is None and await _released(db, did, asked["key_id"]):
        raise KeyReleased(asked["key_id"])
    return key is not None


async def identity(db: Any, did: str, register: Callable[[str], str]) -> str:
    """The agent's SPIFFE ID, with its entry at SPIRE, which `register` makes. While this registry holds the agent's own key there
    is none: an entry hands a key of SPIRE's making to the container that wears the agent's label, and the held key is the only
    one that gets a certificate. The agent's row stays locked until the caller's transaction ends."""
    if await held(db, did, lock=True) is None:
        return register(did)
    from agentvault_registry.services.agent_spire import _build_spiffe_id
    return _build_spiffe_id(did)


async def take(db: Any, did: str, public: Any) -> Tuple[Any, bool]:
    """Hold this key for the agent from now on: the caller has checked the agent's proof that it has it, and commits. Answers
    the record and whether it is new here; the same key again changes nothing."""
    from agentvault_registry.services import agent_certificate
    key, now = agent_certificate.describe(public), _now()
    there = await held(db, did, lock=True)
    if there is not None:
        if there.public_key != key["public_key"]:
            raise KeyHeld(there.key_id)
        return there, False
    if await _released(db, did, key["key_id"]):
        raise KeyReleased(key["key_id"])
    await _end_noted(db, did, now, but=key["key_id"])
    await db.execute(text(
        "INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, held_at) VALUES (:d, :a, :k, :p, :t) "
        "ON CONFLICT ON CONSTRAINT uq_agent_own_keys_key DO UPDATE SET public_key = :p, "
        "held_at = :t, signed_in_at = NULL, last_signed_in_at = NULL, ended_at = NULL, ended_by = NULL"),
        {"d": did, "a": key["alg"], "k": key["key_id"], "p": key["public_key"], "t": now})
    await _prune(db, did)
    return await held(db, did), True


async def release(db: Any, agent: Any) -> Any:
    """End the key this registry holds for the agent, for the sign-in and for certificates, and every token the agent has
    (security.agent_credential_version). Answers the record, None when no key is held. The caller has locked the agent's row
    (`agent` is that row as it is now) and commits."""
    row = (await db.execute(text(
        "UPDATE agent_own_keys SET ended_at = :t, ended_by = :by WHERE agent_did = :d AND held_at IS NOT NULL AND ended_at IS NULL "
        "RETURNING id, key_id, held_at, ended_at"), {"t": _now(), "by": BY_OWNER, "d": agent.did})).first()
    if row is not None:
        agent.credential_epoch = (agent.credential_epoch or 0) + 1
    return row


async def _end_noted(db: Any, did: str, now: dt.datetime, but: Optional[str] = None) -> bool:
    """End the noted key in force, unless it is `but`. A held key is the owner's to end."""
    return (await db.execute(text(
        "UPDATE agent_own_keys SET ended_at = :t, ended_by = :by WHERE agent_did = :d AND ended_at IS NULL AND held_at IS NULL"
        + (" AND key_id <> :k" if but else "") + " RETURNING id"),
        {"t": now, "by": BY_AGENT, "d": did, **({"k": but} if but else {})})).first() is not None


async def _prune(db: Any, did: str) -> None:
    await db.execute(text(
        "DELETE FROM agent_own_keys WHERE agent_did = :d AND ended_by = :by AND id NOT IN ("
        "SELECT id FROM agent_own_keys WHERE agent_did = :d AND ended_by = :by ORDER BY ended_at DESC, id DESC LIMIT :n)"),
        {"d": did, "by": BY_AGENT, "n": KEPT})


async def note(db: Any, did: str, issued: Optional[Mapping[str, Any]], now: Optional[dt.datetime] = None) -> bool:
    """After an enrollment: `issued` is the certificate that was delivered, with `own_key` when it is for the agent's own key;
    None, or one without it, for every other way. Answers whether anything was written. The caller commits."""
    now = now or _now()
    key = (issued or {}).get("own_key")
    if key is None:
        return await _end_noted(db, did, now)
    there = await held(db, did, lock=True)
    if there is not None and there.key_id != key["key_id"] or there is None and await _released(db, did, key["key_id"]):
        return False                        # another key was taken, or this one released, since the certificate was asked for
    await _end_noted(db, did, now, but=key["key_id"])
    await db.execute(text(
        "INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, first_certificate_at, last_certificate_at, certificate_until) "
        "VALUES (:d, :a, :k, :p, :t, :t, :u) ON CONFLICT ON CONSTRAINT uq_agent_own_keys_key DO UPDATE SET "
        "first_certificate_at = COALESCE(agent_own_keys.first_certificate_at, :t), last_certificate_at = :t, certificate_until = :u, "
        "ended_at = NULL, ended_by = NULL"),
        {"d": did, "a": key["alg"], "k": key["key_id"], "p": key["public_key"], "t": now,
         "u": dt.datetime.fromisoformat(str(issued["expires_at"]))})
    await _prune(db, did)
    return True


async def in_force(db: Any, agent: Any) -> Optional[Dict[str, Any]]:
    """The agent's own key as its page and the agent itself are shown it: the one this registry holds (`held_at`), else the one its
    latest certificate is for; None when there is neither, and for a key without `held_at` while the agent is not enrolled."""
    row = (await db.execute(text(
        "SELECT alg, key_id, public_key, held_at, signed_in_at, last_signed_in_at, first_certificate_at, last_certificate_at, "
        "certificate_until FROM agent_own_keys WHERE agent_did = :d AND ended_at IS NULL"), {"d": agent.did})).mappings().first()
    if row is None or (row["held_at"] is None and not agent.mtls_enabled):
        return None
    return {k: stamp(v) if isinstance(v, dt.datetime) else v for k, v in row.items()}


def stamp(at: Optional[dt.datetime]) -> Optional[str]:
    return at.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if at else None
