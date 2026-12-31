"""V0680 80-PT (order gwo_8e3e51c54934c369b54777c4): a peer is known by its trust domain, not by the name a row happens to carry.

Found twice on 2026-11-29, on EU and on Sandbox Gallery. A frame's federation row is named by whatever wrote it: the federate step's
invitation names it by the stack's slug ('rosa', 'sbx-alpha'). What the frame publishes names it by its card ('Rosa Regulator',
'Sandbox Alpha'): its cards' origin and the source they carry, and its own entry in the registry-card fan-out. Within two minutes the
fan-out inserted a second, card-named 'discovered' row for the frame (a twin), and every lookup that matched names answered by which
row was active. Measured on Gallery: the Guild's home check refused Alpha's bid while the twin was active; once it was not, the
cross-registry transfer's receiver lookup found no 'Sandbox Alpha' ("Target registry ... is not reachable in the federation"), and
discover's currency map counted 57 foreign cards instead of 3261.

THE RULE, here and in no other place (CLAUDE.md §SLUGCONVERGE: one rule at the source, never a per-surface map):
  * within a trust domain, the FRAME is the registry whose signed card says so (federation.is_sovereign_frame, or an identity.tier
    naming a mainframe). This registry knows it as the ONE ACTIVE frame or direct_peer row of that trust domain, whatever the row is
    named, and a frame's service identity (spiffe://<td>/service/...) is that row by construction;
  * every other registry under the trust domain (its cloud operators) is known by its own row: the row's name, or the registry name
    its signed card bears;
  * a name is matched within its own trust domain only: a row of another trust domain under the same name is never the peer, and a
    card cached on a row of another trust domain names nothing;
  * an unknown name is never taken for the frame: it may be an operator this registry holds no row for (the caller's older passes
    decide then, as before).
Rows that exist stay as they are: nothing here writes, renames, deletes or reactivates a row, and an inactive twin stays inactive.

The readers: the registry-card fan-out's receiver (background_tasks/federation_sync: the frame's own card is the frame's row, so no
twin is inserted), the Guild's home check (routers/guild._caller_is) and chat federation's (services/chat_federation.caller_is, the
same question), the cross-registry transfer's receiver lookup (routers/teg_integration._resolve_receiver_registry) and the currency
maps of agent_cards (discover, the plain list, the focused subset); and (V0681 80-PP, peer_for_name: a name that comes with no trust
domain) the passport's peer lookup (exchange_passport._peer_base, which a cross-frame contract envelope's home reaches), the IRONHAND
probe's source home (agent_mtls), the contract resolver's first pass (contract_xframe, through it chat federation's home key and
declared links), an audit grant's remote registry, smart transfer's trust domain, the code authority's link, the public registry card
view and a federation ballot's host. The logic is pure, over row-shaped objects (id, name, status,
peer_type, trust_domain, cached_registry_card); the async readers load those columns of the peer table's few dozen rows and ask it.
A reader whose table read fails answers as before: the home check fails closed, the lookups give no answer.
"""
from __future__ import annotations

import logging
import os
import re
from urllib.parse import urlsplit
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

FRAME_ROW_TYPES = ("frame", "direct_peer")
OPERATOR_ROW_TYPES = ("cloud_operator",)


def _low(v: Any) -> str:
    return str(v or "").strip().lower()


def name_forms(name: Any) -> set:
    """The spellings one registry name takes in what is published: as written (lowercased), its spaces as hyphens (a SPIFFE path
    segment, `spiffe://<td>/registry/sandbox-alpha` for 'Sandbox Alpha'), and with no hyphens (§pass73.3.6's compact form)."""
    n = _low(name)
    if not n:
        return set()
    hy = re.sub(r"\s+", "-", n)
    return {n, hy, hy.replace("-", "")}


def _block(card: Any, key: str) -> dict:
    b = card.get(key) if isinstance(card, dict) else None
    return b if isinstance(b, dict) else {}


def card_trust_domain(card: Any) -> str:
    return _low(_block(card, "identity").get("trust_domain"))


def card_registry_name(card: Any) -> str:
    return str(_block(card, "identity").get("registry_name") or "").strip()


def card_currency(card: Any) -> Optional[str]:
    s = _block(card, "fees").get("settlement_currency")
    return s.strip().upper() if isinstance(s, str) and s.strip() else None


def card_is_frame(card: Any) -> bool:
    """A registry card that declares itself its trust domain's frame (a cloud operator's says it is not)."""
    if _block(card, "federation").get("is_sovereign_frame") is True:
        return True
    return "mainframe" in _low(_block(card, "identity").get("tier"))


def _active(row: Any) -> bool:
    return _low(getattr(row, "status", "")) == "active"


def _ptype(row: Any) -> str:
    return _low(getattr(row, "peer_type", ""))


def _key(row: Any) -> Any:
    rid = getattr(row, "id", None)
    return rid if rid is not None else id(row)


def _own_card(row: Any) -> Optional[dict]:
    """The row's cached card when it was signed for the row's own trust domain; else None."""
    card = getattr(row, "cached_registry_card", None)
    td = _low(getattr(row, "trust_domain", ""))
    return card if isinstance(card, dict) and td and card_trust_domain(card) == td else None


def frame_row_among(rows: Iterable[Any], trust_domain: Any) -> Optional[Any]:
    """The ONE ACTIVE frame/direct_peer row of the trust domain; None when there is none, or two that claim it (never guessed)."""
    td = _low(trust_domain)
    if not td:
        return None
    hits = [r for r in rows if _active(r) and _ptype(r) in FRAME_ROW_TYPES and _low(getattr(r, "trust_domain", "")) == td]
    return hits[0] if len(hits) == 1 else None


def is_frame_twin(row: Any, rows: Iterable[Any]) -> bool:
    """A row that is neither a frame/direct_peer nor an operator row, of a trust domain that has ONE active frame row, and whose name that frame
    row answers to (by its own name, or by the registry name of its own signed card): the fan-out's twin of the frame, active or not. What
    makes it the frame's twin is what the FRAME's row says, a row an administrator wrote and a card fetched from the frame itself; the card
    the twin caches is its own word about itself and is never asked (a registry that publishes a card calling itself a frame is not its trust
    domain's frame)."""
    if _ptype(row) in FRAME_ROW_TYPES + OPERATOR_ROW_TYPES:
        return False
    frame = frame_row_among(rows, getattr(row, "trust_domain", None))
    return frame is not None and _answers_to(frame, name_forms(getattr(row, "name", None)))


def canonical_among(rows: List[Any], row: Any) -> Optional[Any]:
    """The row that stands for `row`'s peer: a twin is its trust domain's frame row (when there is exactly one); any other row is
    itself."""
    if row is None:
        return None
    if is_frame_twin(row, rows):
        return frame_row_among(rows, getattr(row, "trust_domain", None))
    return row


def _answers_to(row: Any, forms: set) -> bool:
    if name_forms(getattr(row, "name", None)) & forms:
        return True
    card = _own_card(row)
    return bool(card is not None and name_forms(card_registry_name(card)) & forms)


def answers_to_name(row: Any, name: Any) -> bool:
    """Does `row` answer to `name` in any way a registry is named: its own name or its signed card's in a published spelling, its
    name as a slug, or the operator segment of its SPIFFE id."""
    from agentvault_registry.core.federation_auth import _norm_slug
    forms, slug = name_forms(name), _norm_slug(str(name or ""))
    if not forms:
        return False
    if _answers_to(row, forms) or (slug and _norm_slug(str(getattr(row, "name", "") or "")) == slug):
        return True
    m = _SPIFFE.match(str(getattr(row, "spiffe_id", "") or ""))
    parts = m.group(2).split("/") if m else []
    return len(parts) >= 2 and parts[0].lower() == "operator" and bool(slug) and _norm_slug(parts[1]) == slug


def peer_named_among(rows: List[Any], trust_domain: Any, name: Any, *also: Any) -> Optional[Any]:
    """The ACTIVE row for the registry `name` of `trust_domain`: among that trust domain's rows (any state), those whose own name, or
    whose signed card's registry name, is `name` in any published spelling; a frame (its row, or a twin carrying its card) is the
    trust domain's frame row. None when no row of that trust domain answers to the name, or when two different peers would.
    `also` are further names of the same registry, asked together with `name` (V0691 90-SM)."""
    td, forms = _low(trust_domain), name_forms(name).union(*(name_forms(n) for n in also))
    if not td or not forms:
        return None
    found: List[Any] = []
    for row in rows:
        if _low(getattr(row, "trust_domain", "")) != td or not _answers_to(row, forms):
            continue
        peer = canonical_among(rows, row)
        if peer is not None and _active(peer) and all(_key(peer) != _key(f) for f in found):
            found.append(peer)
    return found[0] if len(found) == 1 else None


_SPIFFE = re.compile(r"^spiffe://([^/]+)/(.+?)/?$", re.IGNORECASE)


def peer_for_source_among(rows: List[Any], source: Any) -> Optional[Any]:
    """The ACTIVE row a mirrored card's source (federation_metadata.source_registry) stands for, or None:
      * spiffe://<td>/service/...          a frame's own service identity: the trust domain's frame row;
      * spiffe://<td>/registry/<name>      the card spiffe a registry stamps on what it publishes: the row answering to <name>;
      * spiffe://<td>/operator/<op>/...    an operator's identity: the row answering to <op>.
    Any other shape is None (the legacy /ns/.../sa/registry-<name> presenter template names Frame A's trust domain whoever presents
    it, §DIDWIDEN-1; a frame licence's identity lives under a namespace that is nobody's trust domain, V0677 77-XP)."""
    raw = str(source or "").strip()
    from agentvault_registry.services.contract_xframe import service_svid_trust_domain
    svc_td = service_svid_trust_domain(raw)
    if svc_td:
        return frame_row_among(rows, svc_td)
    m = _SPIFFE.match(raw)
    if not m:
        return None
    td, parts = m.group(1).lower(), m.group(2).split("/")
    head = parts[0].lower()
    if head == "registry" and len(parts) >= 2:
        return peer_named_among(rows, td, "/".join(parts[1:]))
    if head == "operator" and len(parts) >= 2:
        return peer_named_among(rows, td, parts[1])
    return None


def row_named_among(rows: List[Any], name: Any) -> Optional[Any]:
    """The row named `name` (case-insensitive; an ACTIVE one first, then by id), as resolve_peer_name answers names."""
    n = _low(name)
    hits = sorted((r for r in rows if _low(getattr(r, "name", "")) == n),
                  key=lambda r: (0 if _active(r) else 1, _key(r) if isinstance(_key(r), int) else 0))
    return hits[0] if hits else None


def peer_for_name_among(rows: List[Any], name: Any) -> Optional[Any]:
    """V0681 80-PP: the ACTIVE row for the registry a NAME stands for when no trust domain comes with it (a cross-frame contract
    envelope's home, a mirrored card's origin, a registry a person types). An ACTIVE row of that very name (case-insensitive) is the
    answer, as every name lookup gave it before; else the one peer whose row's own name, or whose signed card's registry name, is the
    name in any published spelling (a frame row named by its slug answers to its card name; a twin stands for its frame). Never an
    inactive row; None when no peer answers, or two different peers would."""
    n = _low(name)
    if not n:
        return None
    exact = sorted((r for r in rows if _active(r) and _low(getattr(r, "name", "")) == n),
                   key=lambda r: _key(r) if isinstance(_key(r), int) else 0)
    if exact:
        return exact[0]
    forms = name_forms(name)
    found: List[Any] = []
    for row in rows:
        if not _answers_to(row, forms):
            continue
        peer = canonical_among(rows, row)
        if peer is not None and _active(peer) and all(_key(peer) != _key(f) for f in found):
            found.append(peer)
    return found[0] if len(found) == 1 else None


def same_peer_among(rows: List[Any], name_a: Any, name_b: Any) -> bool:
    """Do two peer NAMES (as resolve_peer_name answers them) stand for one peer? The same name, or names whose rows stand for one
    row under the rule (a frame's row and the fan-out's twin of it, whichever a lookup answered)."""
    if not _low(name_a) or not _low(name_b):
        return False
    if _low(name_a) == _low(name_b):
        return True
    a = canonical_among(rows, row_named_among(rows, name_a))
    b = canonical_among(rows, row_named_among(rows, name_b))
    return a is not None and b is not None and _key(a) == _key(b)


def fanout_frame_row_among(rows: List[Any], card: Any, entry_trust_domain: Any = None) -> Optional[Any]:
    """The row a registry-card fan-out entry carrying a FRAME's own card stands for: that trust domain's frame row. None for an
    operator's card, a card with no trust domain, an entry whose trust domain is not its card's, or when no single frame row holds
    the trust domain (the caller decides as before, and may insert)."""
    if not card_is_frame(card):
        return None
    td = card_trust_domain(card)
    if not td or (entry_trust_domain and _low(entry_trust_domain) != td):
        return None
    return frame_row_among(rows, td)


def currency_map_among(rows: List[Any]) -> Dict[str, Tuple[str, Optional[str]]]:
    """lower name -> (settlement currency, trust domain), for every name a peer's cards carry as their origin: each ACTIVE row's own
    name and the registry name its signed card bears (a frame row named by a slug answers to its card name too); a twin answers for
    its frame. The currency is the signed card's of the row that stands for the peer. A name two different peers answer to (a card
    name another trust domain also bears) is left out: the origin it labels cannot say which peer it is."""
    claims: Dict[str, Dict[Any, Tuple[str, Optional[str]]]] = {}
    for row in rows:
        if not _active(row):
            continue
        peer = canonical_among(rows, row)
        if peer is None or not _active(peer):
            continue
        ccy = card_currency(getattr(peer, "cached_registry_card", None)) or card_currency(getattr(row, "cached_registry_card", None))
        if not ccy:
            continue
        names = [getattr(row, "name", None)]
        card = _own_card(row)
        if card is not None:
            names.append(card_registry_name(card))
        for n in names:
            k = _low(n)
            if k:
                claims.setdefault(k, {})[_key(peer)] = (ccy, getattr(peer, "trust_domain", None))
    return {k: next(iter(by_peer.values())) for k, by_peer in claims.items() if len(by_peer) == 1}


# ── V0690 90-RM: the networks that are gone, as the mirrored cards' sources name them ────────────────────────────────────────

def _url_origin(row: Any) -> str:
    u = urlsplit(str(getattr(row, "base_url", "") or "").strip())
    return f"{u.scheme}://{u.netloc}".lower() if u.scheme and u.netloc else ""


def _taken_down(row: Any) -> bool:
    """INACTIVE with a recorded reason, as peer_revival_prober reads it: somebody decided this, it is no missed sync."""
    return not _active(row) and bool(str(getattr(row, "deactivated_reason", "") or "").strip())


def _source_names(row: Any) -> set:
    """The names a row's registry may stamp on its cards' sources: the row's, its signed card's, its SPIFFE id's operator segment."""
    forms = name_forms(getattr(row, "name", None))
    card = _own_card(row)
    if card is not None:
        forms |= name_forms(card_registry_name(card))
    m = _SPIFFE.match(str(getattr(row, "spiffe_id", "") or ""))
    parts = m.group(2).split("/") if m else []
    if len(parts) >= 2 and parts[0].lower() == "operator":
        forms |= name_forms(parts[1])
    return forms


def gone_source_patterns(rows: List[Any], own_trust_domain: Any, own_url: Any = "") -> Tuple[Optional[str], Optional[str]]:
    """The mirrored cards whose network is gone, as two regular expressions over a card's source (lowercased): the first matches
    them, the second takes back what is alive under a gone network's trust domain. (None, None): nothing is gone.

    A network is gone only on positive evidence: a row of it was taken down with a recorded reason and no row of it is up. A
    network is told by its trust domain and by the origin of its address, never by the name of one row (a frame has a twin
    under its card's name that is inactive while the frame is up). Our own trust domain is never gone; an operator under it
    can be. A source no row speaks about stays listed."""
    own_td = _low(own_trust_domain)
    u = urlsplit(str(own_url or "").strip())
    own_origin = f"{u.scheme}://{u.netloc}".lower() if u.scheme and u.netloc else ""
    rows = [r for r in rows if not own_origin or _url_origin(r) != own_origin]     # a row that names us says nothing about another
    up = {_url_origin(r) for r in rows if _active(r)} - {""}
    by_td: Dict[str, List[Any]] = {}
    for r in rows:
        td = _low(getattr(r, "trust_domain", ""))
        if td:
            by_td.setdefault(td, []).append(r)

    def alternatives(forms: set) -> str:
        return "|".join(sorted(re.escape(f) for f in forms))

    gone: List[str] = []
    alive: List[str] = []
    for td in sorted(by_td):
        here = by_td[td]
        frames = [r for r in here if _ptype(r) not in OPERATOR_ROW_TYPES]
        operators = [r for r in here if _ptype(r) in OPERATOR_ROW_TYPES]
        frame_gone = (td != own_td and not any(_active(r) for r in frames) and any(_taken_down(r) for r in frames)
                      and not any(_url_origin(r) in up for r in frames if _taken_down(r)))
        up_forms = set().union(*[_source_names(r) for r in operators if _active(r)]) if operators else set()
        if frame_gone:
            gone.append(f"spiffe://{re.escape(td)}/")
            if up_forms:
                alive.append(f"spiffe://{re.escape(td)}/(operator|registry)/({alternatives(up_forms)})(/|$)")
        for r in operators:
            if not _taken_down(r) or _url_origin(r) in up:
                continue
            forms = _source_names(r) - up_forms
            if forms:
                gone.append(f"spiffe://{re.escape(td)}/(operator|registry)/({alternatives(forms)})(/|$)")

    def joined(parts: List[str]) -> Optional[str]:
        return "^(" + "|".join(parts) + ")" if parts else None
    return joined(gone), joined(alive)


async def gone_source_binds(db: Any, rows: Optional[List[Any]] = None) -> Dict[str, Optional[str]]:
    """The two binds GONE_SOURCE_SQL reads. An unreadable peer table hides nothing."""
    from agentvault_registry.services.chat_federation import self_base_url
    try:
        rows = rows if rows is not None else await peer_rows(db)
        gone, alive = gone_source_patterns(rows, os.environ.get("SPIRE_TRUST_DOMAIN"), self_base_url())
    except Exception as e:  # noqa: BLE001 — a listing that cannot judge lists: nothing is hidden on a failed read
        logger.warning("[PEER-ID] the gone networks were not worked out (%s)", e)
        gone = alive = None
    return {"gone_sources": gone, "alive_sources": alive}


#: the condition for a listing of cards: `source` is the SQL expression of a card's source_registry. A local card has none
GONE_SOURCE_SQL = ("(CAST(:gone_sources AS text) IS NULL OR {source} IS NULL "
                   "OR NOT (lower({source}) ~ CAST(:gone_sources AS text)) "
                   "OR COALESCE(lower({source}) ~ CAST(:alive_sources AS text), FALSE))")


# ── the readers' doors: the peer table (its few dozen rows, the columns the rule reads) ─────────────────────────────────────────

async def peer_rows(db: Any) -> List[Any]:
    """Every peer row, any state (an inactive twin's card still says which name is the frame's), as the columns the rule reads."""
    from sqlalchemy import select
    from agentvault_registry import models
    P = models.PeerRegistry
    return list((await db.execute(select(P.id, P.name, P.status, P.peer_type, P.trust_domain, P.cached_registry_card, P.base_url,
                                         P.spiffe_id, P.deactivated_reason))).all())


async def same_peer(db: Any, name_a: Any, name_b: Any) -> bool:
    """Do two peer names stand for one peer? Fails closed: when the peer table cannot be read, two different names stay two."""
    if not _low(name_a) or not _low(name_b):
        return False
    if _low(name_a) == _low(name_b):
        return True
    try:
        rows = await peer_rows(db)
    except Exception as e:  # noqa: BLE001 — an unreadable table proves nothing: the names differ, so they are not one peer
        logger.warning("[PEER-ID] %r and %r compared as different peers: the peer table could not be read (%s)", name_a, name_b, e)
        return False
    return same_peer_among(rows, name_a, name_b)


async def peer_for_name(db: Any, name: Any) -> Optional[Any]:
    """The peer row (models.PeerRegistry) a name stands for under peer_for_name_among, or None. An unreadable table answers None: the
    caller then refuses, or keeps its own older pass, as for a name it could not find."""
    if not _low(name):
        return None
    try:
        row = peer_for_name_among(await peer_rows(db), name)
        if row is None:
            return None
        from agentvault_registry import models
        return await db.get(models.PeerRegistry, row.id)
    except Exception as e:  # noqa: BLE001 — no answer here: the caller refuses or keeps its older pass, as before
        logger.warning("[PEER-ID] the name %r was not resolved to a peer: the peer table could not be read (%s)", name, e)
        return None


async def peer_name_for_source(db: Any, source: Any) -> Optional[str]:
    """The name of the row a mirrored card's source stands for, or None (no answer: the caller's older passes decide)."""
    try:
        row = peer_for_source_among(await peer_rows(db), source)
    except Exception as e:  # noqa: BLE001 — no answer here leaves the caller's own passes to decide, as before
        logger.warning("[PEER-ID] the source %r was not resolved: the peer table could not be read (%s)", source, e)
        return None
    return getattr(row, "name", None) if row is not None else None


async def fanout_frame_row_id(db: Any, card: Any, entry_trust_domain: Any = None) -> Optional[int]:
    """The id of the frame row a fan-out entry carrying a frame's own card stands for, or None (the fan-out decides as before)."""
    if not card_is_frame(card):
        return None
    try:
        row = fanout_frame_row_among(await peer_rows(db), card, entry_trust_domain)
    except Exception as e:  # noqa: BLE001 — no answer here leaves the fan-out's own match to decide, as before
        logger.warning("[PEER-ID] the fan-out entry of %s was not matched by trust domain: the peer table could not be read (%s)",
                       card_trust_domain(card), e)
        return None
    return getattr(row, "id", None) if row is not None else None


async def currency_map(db: Any) -> Dict[str, Tuple[str, Optional[str]]]:
    """The currency map over the peer table (its callers keep their own fallback when this raises)."""
    return currency_map_among(await peer_rows(db))
