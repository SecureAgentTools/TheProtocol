"""V0688 88-WA: ONE answer to whose agent a DID is, for every route that takes a registry's word for an agent.

A route between registries that names an agent asks this module one question: is the registry that is calling the home of that agent, or the
frame of the operator that is? Before this module the question was asked in six places, each a little differently (a name compared with a
name, a trust domain compared with a row, an address read from the request); a route that asked none of them believed the caller.

THE CALLER is the one ACTIVE peer row the presented identity is (`bind_caller`). A licence identity, an internal-secret identity and an
agent's identity are no caller; two rows answering for one identity is no caller either.

THE HOME OF A DID, in this order, the first answer that places it wins:
  1. an `agents` row here that is no mirror: this registry's own agent. No other registry speaks for it.
  2. the origin this registry recorded with the stored card: `first_synced_from` is the identity that presented the card here (a measurement);
     `source_registry` is what the sender wrote (a claim, kept through every relay) and counts only inside the presenter's own trust domain
     (a frame names its operators), or, when it names a registry outside it, only when the DID's own issuer names the same trust domain. A
     presenter whose claim points outside its family is a relay and is never the home.
  3. what the route's own record says (the order's awarded worker, a contract's counterparty, a room's seat), handed in by the route as `recorded`.
     A label a bid carries is not such a record: it is the caller's word that it is the registry it names, never that the bidder is its agent.
  4. the family the DID names: its issuer namespace is a trust domain, the frame's own, shared by the frame and its operators. With no
     card and no record, a caller of that trust domain is believed (`family_word`, counted on its own and logged with caller and DID): an
     agent that is unlisted, or minutes old, is homed on a registry whose card never reaches this one.
  5. none of these: refused.

THE CALLER AGAINST THE HOME: the same registry (a frame and the fan-out's card-named twin of it are one); or the frame of the home's trust
domain when the home is one of its operators (`frame_for_operator`, one way only: never an operator for its frame or for another operator,
never across trust domains). This is a rule for DIDs, which are unique worldwide; developer ids, organisation ids and room references are
unique only per registry and keep the equality of `code_passport.same_home`.

THE ANSWER is a Verdict: allowed, why, the caller's row, the home, and one plain sentence for a 403. `require` raises it, counts every answer
(`federation_agent_home_checks_total{route,verdict,mode}`) and, with AGENT_HOME_MODE=shadow, counts and logs what it would refuse and lets the call
go as before.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy import select

logger = logging.getLogger(__name__)

MODE_ENV = "AGENT_HOME_MODE"
SHADOW, ENFORCE = "shadow", "enforce"

# the verdict words (also the label of the counter)
CALLER_IS_HOME = "caller_is_home"
FRAME_FOR_OPERATOR = "frame_for_operator"
FAMILY_WORD = "family_word"
PARENT_FRAME = "parent_frame"
AT_HOME_HERE = "at_home_here"
OTHER_REGISTRY = "other_registry"
UNKNOWN_HOME = "unknown_home"
CONFLICTING_HOME = "conflicting_home"
NO_CALLER = "no_caller"
AMBIGUOUS_CALLER = "ambiguous_caller"
PARTNER_CALLER = "partner_caller"
UNKNOWN_SUBJECT = "unknown_subject"
NOT_PLACED = "not_placed"
ALLOWED = (CALLER_IS_HOME, FRAME_FOR_OPERATOR, FAMILY_WORD, PARENT_FRAME)

SENTENCES = {
    AT_HOME_HERE: "This agent belongs to this registry: no other registry may ask for it here.",
    OTHER_REGISTRY: "This agent belongs to another registry, and only that registry, or the frame it is an operator of, may ask for it here.",
    UNKNOWN_HOME: "This registry cannot tell whose agent this is: its DID names no registry and nothing held here says, so only the registry it "
                  "belongs to may ask for it, once its card has arrived here.",
    CONFLICTING_HOME: "What this registry holds about this agent names more than one home, so no registry may ask for it until that is settled.",
    NO_CALLER: "This route is for a registry that is a known, active peer of this one, and the identity presented is not one.",
    AMBIGUOUS_CALLER: "More than one peer row answers for the identity presented, so this registry cannot tell which registry is asking.",
    PARTNER_CALLER: "A registry of another network may not ask for this agent on this route.",
    UNKNOWN_SUBJECT: "This registry holds no record of what this call is about, so there is no agent here that a registry could speak for.",
    NOT_PLACED: "This registry holds no card or record that places this agent at the registry asking, and this call is not answered on a registry's word alone: it is answered once the agent's card has reached this registry.",
}

try:  # metrics are best-effort; observability never breaks a call
    from prometheus_client import Counter as _Counter
    _CHECKS = _Counter("federation_agent_home_checks_total", "V0688 88-WA: answers to whose agent a DID is, per route", ["route", "verdict", "mode"])
except Exception:  # pragma: no cover
    _CHECKS = None


_SAID_WORDS: set = set()


def mode() -> str:
    """AGENT_HOME_MODE: `enforce` is the word `enforce` alone (case and surrounding spaces do not matter); `shadow` counts and logs what would be
    refused and lets the call go. Unset, empty, and every other word read `shadow`: a node whose env file was not written, or was written with a
    typo, never starts refusing calls. A word that is neither is said once in the log (each distinct word once per process)."""
    word = _low(os.environ.get(MODE_ENV))
    if word == ENFORCE:
        return ENFORCE
    if word and word != SHADOW and word not in _SAID_WORDS:
        _SAID_WORDS.add(word)
        logger.warning("[AGENT-HOME] %s=%r is neither 'enforce' nor 'shadow': read as shadow (calls are counted and logged, none is refused)", MODE_ENV, word[:40])
    return SHADOW


def _low(v: Any) -> str:
    return str(v or "").strip().lower()


def _count(route: str, verdict: str) -> None:
    if _CHECKS is not None:
        try:
            _CHECKS.labels(route=route[:80], verdict=verdict, mode=mode()).inc()
        except Exception:  # noqa: BLE001
            pass


# ── what a row, a source and a DID say about a trust domain ────────────────────────────────────────────────────────────────────────────

def source_trust_domain(source: Any) -> str:
    """The trust domain of a SPIFFE-shaped source (`spiffe://<td>/...`), or ''."""
    s = str(source or "").strip()
    if not s.lower().startswith("spiffe://"):
        return ""
    return s[len("spiffe://"):].split("/", 1)[0].strip().lower()


def _presented_family(peer_identity: Optional[str], caller_row: Any = None) -> Optional[str]:
    """The family a caller belongs to is the trust domain its certificate names ('' when the identity names none: no family is believed), never
    what its row or its own card says. None for a caller a door knows by another way than an identity."""
    if caller_row is not None or not peer_identity:
        return None
    return source_trust_domain(peer_identity)


def row_trust_domain(row: Any) -> str:
    """The trust domain a peer row belongs to: its own column, else its signed card's, else the one in its SPIFFE id. '' when none says."""
    from .peer_identity import card_trust_domain
    td = _low(getattr(row, "trust_domain", ""))
    if td:
        return td
    td = card_trust_domain(getattr(row, "cached_registry_card", None))
    if td:
        return td
    return source_trust_domain(getattr(row, "spiffe_id", ""))


def did_issuer(did: Any) -> str:
    """The issuer namespace a DID names (a trust domain), or ''."""
    from ..identifiers import agent_did_issuer
    return _low(agent_did_issuer(str(did or "")))


def _is_frame(row: Any) -> bool:
    """A frame is what this registry's own record of the peer says (`peer_type`). What a registry's card says of itself is its word, and a
    cloud operator whose card calls it a sovereign frame is still an operator."""
    from .peer_identity import FRAME_ROW_TYPES
    return _low(getattr(row, "peer_type", "")) in FRAME_ROW_TYPES


def _is_partner(row: Any) -> bool:
    return _low(getattr(row, "peer_type", "")) == "partner"


def _key(row: Any) -> Any:
    rid = getattr(row, "id", None)
    return rid if rid is not None else id(row)


def _same_registry(rows: Sequence[Any], a: Any, b: Any) -> bool:
    """One registry: the same row, or a row and the twin the card fan-out made of the same frame."""
    from .peer_identity import canonical_among
    if a is None or b is None:
        return False
    ca, cb = canonical_among(list(rows), a), canonical_among(list(rows), b)
    return ca is not None and cb is not None and _key(ca) == _key(cb)


# ── the home ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Home:
    kind: str                       # here | row | family | unknown
    row: Any = None                 # the peer row, when the registry is placed
    trust_domain: str = ""          # the family, when it is known
    how: str = ""                   # which of the sources placed it

    @property
    def placed(self) -> bool:
        return self.kind in ("here", "row")


def _row_for_identity(rows: Sequence[Any], identity: Any) -> Optional[Any]:
    """The one row a recorded identity is (the S3 binding's own matcher), an ACTIVE one first; None when none, or two different registries, are."""
    from ..core.federation_auth import identity_is_peer_row
    if not identity:
        return None
    hits = [r for r in rows if identity_is_peer_row(str(identity), r)]
    active = [r for r in hits if _low(getattr(r, "status", "")) == "active"]
    pick = active or hits
    if not pick:
        return None
    first = pick[0]
    return first if all(_same_registry(rows, first, r) for r in pick) else None


def _row_for_claim(rows: Sequence[Any], claim: Any) -> Optional[Any]:
    from .peer_identity import peer_for_source_among
    try:
        return peer_for_source_among(list(rows), claim)
    except Exception:  # noqa: BLE001 - a claim that cannot be read places nothing
        return None


def _is_frame_identity(identity: Any, td: str) -> bool:
    """The registry identity of the frame of `td`, never an operator's."""
    from ..core.federation_auth import _s3_canonical
    canonical = _s3_canonical(str(identity or ""))
    return canonical is not None and bool(td) and canonical[0] == td and canonical[1] == "frame"


def _frames_row(rows: Sequence[Any], identity: Any, td: str) -> bool:
    """Is `identity` the frame of `td` under the name a pull gives it (/registry/<its name>)? Only this registry's row can say that."""
    row = _row_for_identity(rows, identity) if identity else None
    return row is not None and bool(td) and row_trust_domain(row) == td and _is_frame(canon(rows, row))


def _presented_by(identity: Any, presenter_svid: str, presenter: Any) -> bool:
    """Is `identity` the registry that presents? The same certificate identity, or one the presenter's own peer row answers to: a frame's
    /service/registry and its /registry/<name> are one."""
    from ..core.federation_auth import _s3_canonical, identity_is_peer_row
    canonical = _s3_canonical(str(identity or ""))
    if canonical is not None and canonical == _s3_canonical(str(presenter_svid or "")):
        return True
    if presenter is None or not identity:
        return False
    return identity_is_peer_row(str(identity), presenter) or (_is_frame(presenter) and _is_frame_identity(identity, row_trust_domain(presenter)))


def _card_word(meta: Any, issuer: str, rows: Sequence[Any] = ()) -> int:
    """V0689 89-AH: whose word a stored card's origin is: 2 the family's frame presented it, 0 it came through a registry outside
    the family, 1 the rest (an operator of the family, or a DID that names no family)."""
    first = (meta if isinstance(meta, dict) else {}).get("first_synced_from")
    if not issuer:
        return 1
    if _is_frame_identity(first, issuer) or _frames_row(rows, first, issuer):
        return 2
    return 0 if source_trust_domain(first) not in ("", issuer) else 1


def _homes_from_cards(cards: Sequence[Any], did: Any, rows: Sequence[Any]) -> List[Home]:
    """The homes the stored cards place. Where cards disagree the frame's word stands over an operator's, and an operator's over an
    outsider's (V0689 89-AH); two of the same standing stay a conflict."""
    found = [(_card_word(meta, did_issuer(did), rows), home_from_card(meta, did, rows)) for meta in cards]
    found = [(word, home) for word, home in found if home is not None]
    top = max((word for word, home in found if home.kind == "row"), default=None)
    return [home for word, home in found if top is None or home.kind != "row" or word == top]


def home_from_card(meta: Any, did: Any, rows: Sequence[Any]) -> Optional[Home]:
    """What the stored card's federation block places, or None when it places nothing (no origin recorded, or an origin that is not
    of the family the DID names: a card stored before the origin rule can still name a relay outside it, and that relay is no home)."""
    home = _home_from_card_origin(meta, did, rows)
    issuer = did_issuer(did)
    if home is not None and issuer and _low(home.trust_domain) != _low(issuer):
        return None
    return home


def _home_from_card_origin(meta: Any, did: Any, rows: Sequence[Any]) -> Optional[Home]:
    meta = meta if isinstance(meta, dict) else {}
    first, claim = meta.get("first_synced_from"), meta.get("source_registry")
    issuer = did_issuer(did)
    first_td, claim_td = source_trust_domain(first), source_trust_domain(claim)
    presenter = _row_for_identity(rows, first) if first else None
    if first:
        if claim and claim_td and claim_td != first_td:
            # the presenter only relayed this card; the claim names the home only where the DID's own issuer agrees
            if issuer and claim_td == issuer:
                row = _row_for_claim(rows, claim)
                return Home("row", row, claim_td, "claim_outside_relay_issuer_agrees") if row is not None else Home("family", None, claim_td, "claim_outside_relay_issuer_agrees")
            return None
        if claim and claim_td == first_td:
            named = _row_for_claim(rows, claim)
            if named is not None:
                return Home("row", named, first_td, "claim_inside_presenters_family")
        if presenter is not None:
            return Home("row", presenter, row_trust_domain(presenter) or first_td, "first_synced_from")
        return Home("family", None, first_td, "first_synced_from_unplaced") if first_td else None
    if claim and claim_td and issuer and claim_td == issuer:
        row = _row_for_claim(rows, claim)
        return Home("row", row, claim_td, "claim_only_issuer_agrees") if row is not None else Home("family", None, claim_td, "claim_only_issuer_agrees")
    return None


# ── the caller ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _path_of(identity: Optional[str]) -> List[str]:
    try:
        return [s for s in (urlparse(identity or "").path or "").split("/") if s]
    except ValueError:
        return []


async def bind_caller(db: Any, peer_identity: Optional[str], rows: Optional[Sequence[Any]] = None) -> Tuple[Optional[Any], Optional[str]]:
    """(the one ACTIVE peer row the presented registry identity is, None) or (None, the reason word): no_identity, unbound, ambiguous, licence."""
    from ..core.federation_auth import identity_is_peer_row
    from ..models import PeerRegistry
    if not peer_identity:
        return None, "no_identity"
    if rows is None:
        rows = (await db.execute(select(PeerRegistry))).scalars().all()
    bound = [r for r in rows if _low(getattr(r, "status", "")) == "active" and identity_is_peer_row(peer_identity, r)]
    if len(bound) != 1:
        return None, ("unbound" if not bound else "ambiguous")
    if _path_of(peer_identity)[:1] == ["operator"]:
        from ..core.federation_auth import _assert_operator_license_not_revoked
        try:
            await _assert_operator_license_not_revoked(peer_identity)
        except HTTPException:
            return None, "licence"
    return bound[0], None


# ── the verdict ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Verdict:
    allowed: bool
    why: str
    caller: Any = None
    home: Home = Home("unknown")
    sentence: str = ""

    @property
    def refused(self) -> bool:
        return not self.allowed


def _refuse(why: str, caller: Any = None, home: Home = Home("unknown")) -> Verdict:
    return Verdict(False, why, caller, home, SENTENCES[why])


def _against(rows: Sequence[Any], caller: Any, home: Home, caller_td: Optional[str] = None) -> Optional[str]:
    """The word that lets `caller` speak for a placed or family home, or None. `caller_td` is the trust domain of the identity the caller
    presented: the family it belongs to. None where no identity was presented (a caller a door knows another way), and the row's is read."""
    caller_td = row_trust_domain(caller) if caller_td is None else _low(caller_td)
    if home.kind == "row" and home.row is not None:
        if _same_registry(rows, caller, home.row):
            return CALLER_IS_HOME
        if _is_frame(canon(rows, caller)) and caller_td and row_trust_domain(home.row) == caller_td and not _is_frame(canon(rows, home.row)):
            return FRAME_FOR_OPERATOR
        return None
    if home.kind == "family" and home.trust_domain and caller_td == home.trust_domain:
        return FAMILY_WORD
    return None


def decide(did: Any, caller: Any, caller_why: Optional[str], rows: Sequence[Any], *, native_here: bool, cards: Sequence[Any] = (),
           recorded: Sequence[Any] = (), parent_ok: bool = False, caller_td: Optional[str] = None, placed: bool = False) -> Verdict:
    """The pure answer: everything it reads is handed in, so it is tested over plain objects. `cards` are the federation blocks of the stored
    cards of the DID, `recorded` the peer rows the route's own record names as the DID's home, `caller_td` the trust domain of the identity
    the caller presented (None: the row's). `placed`: the door hands out a certificate or a credential, or moves money (the Guild bid and
    submit, the market order, the balance notice), so the family's word is not enough: a card or a record held here has to place the agent, or
    the call is refused as `not_placed`."""
    if not str(did or "").strip():
        return _refuse(UNKNOWN_HOME, caller)
    if native_here:
        if parent_ok:   # this registry is an operator, the caller is its own frame, and the route is one a frame may use for its operators' agents
            return Verdict(True, PARENT_FRAME, caller, Home("here", None, "", "agents_row"), "")
        return _refuse(AT_HOME_HERE, caller, Home("here", None, "", "agents_row"))
    if caller is None:
        return _refuse(NO_CALLER if caller_why in (None, "no_identity", "unbound", "licence") else AMBIGUOUS_CALLER)
    if _is_partner(caller):
        return _refuse(PARTNER_CALLER, caller)
    homes = _homes_from_cards(cards, did, rows)
    for row in recorded:
        if row is not None:
            homes.append(Home("row", row, row_trust_domain(row), "route_record"))
    if not homes:
        issuer = did_issuer(did)
        family = Home("family", None, issuer, "did_issuer") if issuer else Home("unknown")
        word = _against(rows, caller, family, caller_td) if issuer else None
        if word == FAMILY_WORD and placed:
            return _refuse(NOT_PLACED, caller, family)
        return Verdict(True, word, caller, family, "") if word else _refuse(OTHER_REGISTRY if issuer else UNKNOWN_HOME, caller, family)
    in_rows = _agreeing([h for h in homes if h.kind == "row" and h.row is not None], rows)
    if len({_key(canon(rows, h.row)) for h in in_rows}) > 1:
        return _refuse(CONFLICTING_HOME, caller, in_rows[0])
    chosen = in_rows[0] if in_rows else homes[0]
    word = _against(rows, caller, chosen, caller_td)
    if word is None:
        return _refuse(OTHER_REGISTRY, caller, chosen)
    if placed and not in_rows:     # V0689 89-AH: a home that is only a family places the agent at no registry
        return _refuse(NOT_PLACED, caller, chosen)
    return Verdict(True, word, caller, chosen, "")


def _agreeing(found: List[Home], rows: Sequence[Any]) -> List[Home]:
    """V0689 89-AH: a route's record that names a frame and cards that name an operator of that frame agree (the frame wrote its own
    name on work it passed on): the operator is the home, and its frame speaks for it as a frame does. The record is left out."""
    by_card = [h for h in found if h.how != "route_record"]

    def of_its_operator(record: Home) -> bool:
        frame = canon(rows, record.row)
        td = row_trust_domain(frame)
        return bool(by_card and td and _is_frame(frame)
                    and all(not _is_frame(canon(rows, c.row)) and row_trust_domain(c.row) == td for c in by_card))

    return [h for h in found if h.how != "route_record" or not of_its_operator(h)]


def canon(rows: Sequence[Any], row: Any) -> Any:
    from .peer_identity import canonical_among
    return canonical_among(list(rows), row) or row


# ── the doors ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _load(db: Any, did: str) -> Tuple[bool, List[dict], List[Any]]:
    from ..models import Agent, AgentCard, PeerRegistry
    a = (await db.execute(select(Agent.is_federated_mirror).where(Agent.did == did).limit(1))).first()
    native = a is not None and not bool(a[0])
    cards = []
    for (cd,) in (await db.execute(select(AgentCard.card_data).where(AgentCard.agent_did == did))).all():
        meta = (cd or {}).get("federation_metadata") if isinstance(cd, dict) else None
        cards.append(meta if isinstance(meta, dict) else {})
    rows = list((await db.execute(select(PeerRegistry))).scalars().all())
    return native, cards, rows


async def copy_counts(db: Any, did: str, sender: Any) -> bool:
    """V0691 90-SM: an agent is stopped, and freed, by its own network. Does a peer's copied word about `did` come from it?
    Never for an agent registered here."""
    from .federation_licence import normalize_trust_domain
    native, cards, _rows = await _load(db, did)
    td = normalize_trust_domain(sender)
    return not native and any(presenter_is_the_family(did, td, meta) for meta in (cards or [{}]))


async def speaks_for(db: Any, peer_identity: Optional[str], did: str, *, route: str = "?", recorded: Iterable[Any] = (),
                     caller_row: Any = None, parent_may: bool = False, placed: bool = False) -> Verdict:
    """Is the registry presenting `peer_identity` the home of `did`, or the frame of the operator that is? `recorded` are what the route's own
    record holds for the DID (peer rows, or names / addresses that are placed here). `caller_row` is a caller a door knows by another way than
    an identity (the OAuth exchange's trust entry): it stands in for the bound row. `placed`: see decide."""
    native, cards, rows = await _load(db, did)
    if caller_row is not None:
        caller, why = caller_row, None
    else:
        caller, why = await bind_caller(db, peer_identity, rows)
    recorded_rows = []
    for r in recorded or ():
        row = r if hasattr(r, "peer_type") else await _row_for_name(db, rows, r)
        if row is not None:
            recorded_rows.append(row)
    parent_ok = False
    if parent_may and native and peer_identity and caller_row is None:
        from ..core.federation_auth import is_own_frame_identity
        parent_ok = bool(is_own_frame_identity(peer_identity)) and caller is not None
    return decide(did, caller, why, rows, native_here=native, cards=cards, recorded=recorded_rows, parent_ok=parent_ok,
                  caller_td=_presented_family(peer_identity, caller_row), placed=placed)


async def _row_for_name(db: Any, rows: Sequence[Any], name_or_address: Any) -> Optional[Any]:
    from .contract_xframe import resolve_peer_name
    if not name_or_address:
        return None
    try:
        name = await resolve_peer_name(db, str(name_or_address))
    except Exception:  # noqa: BLE001 - a record that cannot be placed names no home
        return None
    if not name:
        return None
    # V0691 91-CH: two rows can carry one name (an old one beside the one in use): an ACTIVE one first, as _row_for_identity, then the lowest id
    hits = [r for r in rows if _low(getattr(r, "name", "")) == _low(name)]
    active = [r for r in hits if _low(getattr(r, "status", "")) == "active"]
    return min(active or hits, key=lambda r: r.id, default=None)


async def operator_behind_frame_label(db: Any, peer_identity: Optional[str], did: Any, label: Any) -> bool:
    """V0689 89-AH: the record names a frame and the cards name the caller, an operator of that frame, as the agent's home. They agree
    (see _agreeing), so a door that compares its record with the caller lets the operator in as well."""
    native, cards, rows = await _load(db, str(did))
    caller, why = await bind_caller(db, peer_identity, rows)
    named = await _row_for_name(db, rows, label)
    if caller is None or named is None or not _is_frame(canon(rows, named)) or _is_frame(canon(rows, caller)):
        return False
    verdict = decide(did, caller, why, rows, native_here=native, cards=cards, recorded=[named],
                     caller_td=_presented_family(peer_identity), placed=True)
    return verdict.why == CALLER_IS_HOME


def decide_registry(caller: Any, caller_why: Optional[str], rows: Sequence[Any], named: Any, caller_td: Optional[str] = None) -> Verdict:
    """The same answer for a route that names a REGISTRY (a peer, an operator, an address) instead of an agent: `named` is the peer row the name
    resolves to, None when it resolves to none. The named registry must be the caller, or the caller must be the frame of the named operator."""
    if caller is None:
        return _refuse(NO_CALLER if caller_why in (None, "no_identity", "unbound", "licence") else AMBIGUOUS_CALLER)
    if _is_partner(caller):
        return _refuse(PARTNER_CALLER, caller)
    if named is None:
        return _refuse(UNKNOWN_HOME, caller)
    home = Home("row", named, row_trust_domain(named), "named")
    word = _against(rows, caller, home, caller_td)
    return Verdict(True, word, caller, home, "") if word else _refuse(OTHER_REGISTRY, caller, home)


async def speaks_for_registry(db: Any, peer_identity: Optional[str], named: Any, *, route: str = "?", caller_row: Any = None) -> Verdict:
    """`named` is a peer name, an address, or a peer row."""
    from ..models import PeerRegistry
    rows = list((await db.execute(select(PeerRegistry))).scalars().all())
    if caller_row is not None:
        caller, why = caller_row, None
    else:
        caller, why = await bind_caller(db, peer_identity, rows)
    row = named if hasattr(named, "peer_type") else await _row_for_name(db, rows, named)
    return decide_registry(caller, why, rows, row, _presented_family(peer_identity, caller_row))


def _settle(verdict: Verdict, *, route: str, who: Any, subject: Any) -> Verdict:
    """Counts the answer and logs it; raises 403 in enforce when it is no (in shadow it only says what it would have done)."""
    _count(route, verdict.why)
    name = getattr(verdict.caller, "name", None) or who
    if verdict.allowed:
        if verdict.why == FAMILY_WORD:
            logger.warning("[AGENT-HOME] family_word route=%s caller=%s did=%s: nothing here places the agent, the caller is of the family its DID names",
                           route, name, subject)
        return verdict
    if mode() == SHADOW:
        logger.warning("[AGENT-HOME] shadow: would refuse %s route=%s caller=%s subject=%s", verdict.why, route, name, subject)
        return verdict
    logger.warning("[AGENT-HOME] refused %s route=%s caller=%s subject=%s", verdict.why, route, name, subject)
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail=verdict.sentence)


async def require(db: Any, peer_identity: Optional[str], did: Any, *, route: str, recorded: Iterable[Any] = (), caller_row: Any = None,
                  parent_may: bool = False, placed: bool = False) -> Verdict:
    """The route's one line: asks, counts, and raises 403 with the sentence when the answer is no (AGENT_HOME_MODE=shadow: logs what it would
    refuse and lets the call go). A DID the route does not carry (None, empty) asks nothing. `placed=True` is for the doors that hand out a
    certificate or a credential and for the ones that move money: the word of the family is not enough there (see decide)."""
    if not did:
        return Verdict(True, "no_did", None, Home("unknown"), "")
    try:
        verdict = await speaks_for(db, peer_identity, str(did), route=route, recorded=recorded, caller_row=caller_row, parent_may=parent_may,
                                  placed=placed)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - a question that cannot be answered is not a yes
        logger.warning("[AGENT-HOME] %s: the answer could not be read (%s): %s", route, type(e).__name__, e)
        verdict = _refuse(UNKNOWN_HOME)
    return _settle(verdict, route=route, who=peer_identity, subject=did)


def refuse_unplaced(*, route: str, who: Any, subject: Any, why: str = UNKNOWN_SUBJECT) -> Verdict:
    """For a route whose DID is not in the request but in a record the route looks up (an order's agent), when that record is not here: no agent is
    placed, so no registry speaks for it. Counted and logged like every answer; refused in enforce (a DID that is simply not carried asks nothing,
    but a record that is missing is not a DID that is not carried)."""
    return _settle(_refuse(why), route=route, who=who, subject=subject)


async def refusal_for(db: Any, peer_identity: Optional[str], did: Any, *, route: str, recorded: Iterable[Any] = ()) -> Optional[Tuple[int, str, str]]:
    """For a service that answers with a refusal tuple instead of raising: None when the registry presenting `peer_identity` may speak for `did`
    (or in shadow mode), else (403, "agent_home", the sentence)."""
    try:
        await require(db, peer_identity, did, route=route, recorded=recorded)
    except HTTPException as e:
        return (e.status_code, "agent_home", str(e.detail))
    return None


def payment_family_ok(receiver_did: Any, source: Any, *, route: str = "payment-receiver") -> bool:
    """A payment to a receiver abroad goes to the registry its stored card names as the source. That registry must be of the DID's own family (its
    issuer namespace is the trust domain of the frame and of its operators), or a card whose recorded source was changed by a registry outside the
    family would route the money to it. True when the source's trust domain is the DID's issuer, or when either says none (a legacy DID, a source
    that is a name and not an identity: nothing to judge, the passes after this one decide as before). False in enforce when they differ; in shadow
    it is logged and counted and the payment goes as before."""
    issuer, std = did_issuer(receiver_did), source_trust_domain(source)
    if not issuer or not std:
        _count(route, "family_unjudged")
        return True
    if std == issuer:
        _count(route, "family_ok")
        return True
    _count(route, "other_family")
    logger.warning("[AGENT-HOME] %s: the card of %s records its source as %s, which is not of the DID's family %s%s", route, receiver_did, source, issuer,
                   " (shadow: the payment goes as before)" if mode() == SHADOW else ": no payment")
    return mode() == SHADOW


async def row_for_trust_entry(db: Any, entry: Any) -> Optional[Any]:
    """The peer row of the registry an OAuth trust entry names (by its address, then by its name), None when this registry holds none."""
    from ..models import PeerRegistry
    rows = list((await db.execute(select(PeerRegistry))).scalars().all())
    row = await _row_for_name(db, rows, getattr(entry, "registry_url", None))
    if row is None:
        row = next((r for r in rows if _low(getattr(r, "name", "")) == _low(getattr(entry, "registry_name", ""))), None)
    return row


async def require_not_at_home(db: Any, did: Any, *, route: str) -> Verdict:
    """The half of the question that needs no caller: the DID is not an agent of THIS registry (no peer speaks for it, whoever it is)."""
    native, _cards, _rows = await _load(db, str(did))
    verdict = _refuse(AT_HOME_HERE) if native else Verdict(True, "not_at_home", None, Home("unknown"), "")
    return _settle(verdict, route=route, who=None, subject=did)


async def require_all(db: Any, peer_identity: Optional[str], dids: Iterable[Any], *, route: str, recorded: Iterable[Any] = (),
                      placed: bool = False) -> None:
    """The same for a route that carries several agents (a bid names the bidder and the payee): each is asked, the first no ends it."""
    for did in dict.fromkeys(d for d in dids if d):
        await require(db, peer_identity, did, route=route, recorded=recorded, placed=placed)


async def require_registry(db: Any, peer_identity: Optional[str], named: Any, *, route: str, caller_row: Any = None) -> Verdict:
    """A route that names a registry: it must be the caller, or the caller must be the frame of the named operator."""
    if not named:
        return Verdict(True, "no_name", None, Home("unknown"), "")
    try:
        verdict = await speaks_for_registry(db, peer_identity, named, route=route, caller_row=caller_row)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("[AGENT-HOME] %s: the answer could not be read (%s): %s", route, type(e).__name__, e)
        verdict = _refuse(UNKNOWN_HOME)
    return _settle(verdict, route=route, who=peer_identity, subject=getattr(named, "name", named))


async def require_key(db: Any, peer_identity: Optional[str], participant_key: Any, *, route: str, recorded: Iterable[Any] = ()) -> Optional[Verdict]:
    """A chat participant key is `id@https://their.registry`. When the id is an agent's DID, the calling registry must be that agent's home (or the
    frame of its operator). The address in the key is the request's own word and is never used to place the agent; `recorded` is what this
    registry stored when the seat was taken (a room's seat). A key of a person names no agent and asks nothing."""
    from .chat_federation import parse_remote_key, remote_key
    parsed = parse_remote_key(str(participant_key or ""))
    if not parsed:
        return None
    did = remote_key(*parsed).rpartition("@")[0]   # V0689 89-AH: the form the acts use: lower case, no `agt:` before a DID
    if not did.startswith("did:"):
        return None
    return await require(db, peer_identity, did, route=route, recorded=recorded)


# ── the origin a stored card records (F10: the door that writes what the function reads) ───────────────────────────────────────────────

# V0688 88-WA. A mirrored card records where it came from in its federation block: `first_synced_from` (the identity that presented it HERE) and
# `source_registry` (what the sender wrote, kept through every relay). The function reads both (home_from_card), so they must come from the family
# that owns the DID, never from whichever registry presented the card last. The rule, smallest first:
#   1. a FIRST card is taken only for a DID of the presenter's own family, or relayed with a claim in the DID's own family; a DID that names no
#      issuer, only from the presenter itself; a claim that names no registry (a ledger, a wallet, a treasury, an agent) is no claim;
#   2. a RECORDED origin is never changed by another feed: an update takes the card's content as it always did, and keeps the origin keys it
#      holds. Only the DID's own family may correct an origin that names another family (it gave the card; an outside registry changed it);
#   3. the card's own word "I am the origin" (`origin_registry_name`) counts for the content only when the presenter is of the DID's family.
# Facts that only take away (a suspension, an unlisting, an erasure) keep their own doors and are not touched by any of it.

ORIGIN_KEYS = ("first_synced_from", "source_registry")

# names that are never a registry: the ledger, a wallet, a treasury, the money services
NOT_A_REGISTRY = frozenset({"treasury", "fee_collector", "fee-collector", "ledger", "wallet", "eventstore", "event-store", "event_store",
                            "teg", "teg-layer", "teg_layer", "treasury-agent"})

ORIGIN_OK_PRESENTERS_FAMILY = "presenters_family"
ORIGIN_OK_CLAIM_IN_FAMILY = "claim_in_dids_family"
ORIGIN_FOREIGN_NAMESPACE = "foreign_namespace"
ORIGIN_ISSUERLESS_RELAY = "issuerless_relay"
ORIGIN_CLAIM_NOT_A_REGISTRY = "claim_not_a_registry"
ORIGIN_KEPT = "kept_recorded_origin"
ORIGIN_CORRECTED = "corrected_by_family"
ORIGIN_CONTENT_DEMOTED = "origin_word_not_believed"
ORIGIN_DID_DIFFERS = "did_differs_from_stored"

try:
    _ORIGIN = _Counter("federation_card_origin_checks_total", "V0688 88-WA: how the origin of an ingested agent card was settled", ["verdict", "mode"])
except Exception:  # pragma: no cover
    _ORIGIN = None


@dataclass(frozen=True)
class OriginVerdict:
    ok: bool
    why: str
    claim: str = ""     # the origin to record: the claim when it is in the DID's family, else the presenter


def claim_is_a_registry(claim: Any) -> bool:
    """A claimed origin is the identity or name of a REGISTRY: a `spiffe://<td>/registry/<name>`, a registry service or an operator; a plain name
    that is not one of the money services' names. An agent, a TEG, a store, a treasury or a wallet is none."""
    c = str(claim or "").strip()
    if not c:
        return False
    if c.lower().startswith("spiffe://"):
        from ..core.federation_auth import _is_peer_registry_identity
        segs = _path_of(c)
        if segs[:1] == ["registry"]:
            return len(segs) >= 2 and _low(segs[1]) not in NOT_A_REGISTRY
        return bool(_is_peer_registry_identity(c)) and not any(_low(x) in NOT_A_REGISTRY for x in segs)
    return _low(c) not in NOT_A_REGISTRY


def count_origin(verdict: str) -> None:
    if _ORIGIN is not None:
        try:
            _ORIGIN.labels(verdict=verdict, mode=mode()).inc()
        except Exception:  # noqa: BLE001
            pass


def first_card_origin(did: Any, presenter_td: Any, claim: Any) -> OriginVerdict:
    """May a card that this registry does not hold yet be stored as presented by a registry of `presenter_td`, with the origin `claim` (None: the
    presenter itself)? Pure."""
    pt = _low(presenter_td)
    if claim and not claim_is_a_registry(claim):
        return OriginVerdict(False, ORIGIN_CLAIM_NOT_A_REGISTRY)
    claim_td = source_trust_domain(claim) if claim else ""
    issuer = did_issuer(did)
    if issuer:
        if pt and pt == issuer:
            return OriginVerdict(True, ORIGIN_OK_PRESENTERS_FAMILY, str(claim) if claim and claim_td == issuer else "")
        if claim_td and claim_td == issuer:
            return OriginVerdict(True, ORIGIN_OK_CLAIM_IN_FAMILY, str(claim))
        return OriginVerdict(False, ORIGIN_FOREIGN_NAMESPACE)
    if not claim_td or not pt or claim_td == pt:
        return OriginVerdict(True, ORIGIN_OK_PRESENTERS_FAMILY, str(claim) if claim and claim_td == pt else "")
    return OriginVerdict(False, ORIGIN_ISSUERLESS_RELAY)


def recorded_origin_domain(stored_meta: Any) -> str:
    """The trust domain the stored card says it came from: the claim's, else the presenter's. '' when none is recorded."""
    m = stored_meta if isinstance(stored_meta, dict) else {}
    return source_trust_domain(m.get("source_registry")) or source_trust_domain(m.get("first_synced_from"))


def presenter_is_the_family(did: Any, presenter_td: Any, stored_meta: Any) -> bool:
    """Does the feed that presents a card speak for the family that gave it? The DID's issuer when it names one, else the family the stored
    card recorded."""
    pt = _low(presenter_td)
    if not pt:
        return False
    issuer = did_issuer(did)
    return pt == (issuer or recorded_origin_domain(stored_meta))


def _on_anothers_word(stored: dict, issuer: str, presenter_svid: str, presenter: Any = None) -> bool:
    """V0689 89-AH: may the family's presentation replace the stored origin? Yes when it names another family, when it came through a
    registry outside the family, or when the family's frame now presents what one of its operators gave."""
    if recorded_origin_domain(stored) not in ("", issuer):
        return True
    first = stored.get("first_synced_from")
    if source_trust_domain(first) not in ("", issuer):
        return True
    if not first or _is_frame_identity(first, issuer):
        return False
    frame = presenter is not None and _is_frame(presenter) and row_trust_domain(presenter) == issuer
    if frame and _presented_by(first, presenter_svid, presenter):
        return False             # the frame's own, under its other name
    return frame or _is_frame_identity(presenter_svid, issuer)


def settle_update_origin(did: Any, presenter_td: Any, presenter_svid: str, stored_meta: Any, incoming_meta: Any,
                         claimed: Any = None, presenter: Any = None) -> Tuple[dict, str]:
    """The origin keys an updated card records: (the keys, the verdict word), pure. `stored_meta` is the federation block we hold,
    `incoming_meta` the one the new copy carries (it replaces the block as a whole, so what it says about the origin is read here and not
    believed). Returns the stored values unless the DID's own family presents the copy and the stored origin is another's word
    (_on_anothers_word). `claimed` is the origin the envelope names: as for a card we did not hold, the block's own word is never
    the claim (it can be an older copy's). `presenter` is the peer row of the registry that presents, which the caller of the ingest
    holds: a pull names a frame /registry/<name>, and only the row says that this is the frame. A DID that names no issuer has no
    family to speak for it; there the registry the STORED claim already names becomes the presenter in place of a relay."""
    stored = stored_meta if isinstance(stored_meta, dict) else {}
    incoming = incoming_meta if isinstance(incoming_meta, dict) else {}
    keep = {k: stored[k] for k in ORIGIN_KEYS if stored.get(k)}
    if not keep:
        return {}, ""        # nothing is recorded: nothing to keep (an old native-shaped card is the ingest's own business)
    issuer = did_issuer(did)
    pt = _low(presenter_td)
    named = stored.get("source_registry")
    if not issuer and pt and source_trust_domain(named) == pt and _presented_by(named, presenter_svid, presenter):
        if not _presented_by(stored.get("first_synced_from"), presenter_svid, presenter):
            return {**keep, "first_synced_from": presenter_svid}, ORIGIN_CORRECTED
    if issuer and pt == issuer and _on_anothers_word(stored, issuer, presenter_svid, presenter):
        fixed = {"first_synced_from": presenter_svid}
        claim = claimed
        fixed["source_registry"] = claim if claim and source_trust_domain(claim) == issuer and claim_is_a_registry(claim) else presenter_svid
        return fixed, ORIGIN_CORRECTED
    changed = any(incoming.get(k) not in (None, "", stored.get(k)) for k in ORIGIN_KEYS)
    return keep, (ORIGIN_KEPT if changed else "")


# ── a DID that becomes a path ───────────────────────────────────────────────────────────────────────────────────────────────────────

# the plain shapes of a DID: did:<method>:<issuer>:<id>, or did:<method>:<id>; the id of letters, digits, '.', '_', '-'. No other colon, no other character.
PLAIN_DID = re.compile(r"^did:[a-z0-9]+:(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?:)?[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")


def is_plain(did: Any) -> bool:
    return isinstance(did, str) and len(did) <= 320 and bool(PLAIN_DID.match(did))


async def refuse_unplain_or_folding(db: Any, did: Any) -> None:
    """403/422 before a DID is turned into a certificate path: it must be of a plain shape, and no other DID on this registry may fold to the
    same path (`did.replace(':', '-')`), or the second would reach the first's entry."""
    if not is_plain(did):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="This is not a DID of a plain shape, so no certificate path is made from it.")
    from ..models import Agent
    folded = str(did).replace(":", "-")
    from sqlalchemy import func
    other = (await db.execute(select(Agent.did).where(func.replace(Agent.did, ":", "-") == folded, Agent.did != did).limit(1))).first()
    if other is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Another agent of this registry has a DID that makes the same certificate path, so none is made for this one.")
