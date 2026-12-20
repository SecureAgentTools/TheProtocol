"""V0677 77-A5 (order gwo_78d08b79dcef09af95d6a1cf): the Guild's receipt and work credential at version 2, one version step for
DESIGN_2026-11-25_AGREED_TESTS.md part A5 and DESIGN_2026-11-25_INHOUSE_WORK.md part R4.

Version 1 is `guild.receipt.v1` (services/track_record.build_receipt_subset: an engagement's facts, digested so a browser recomputes them) and
`guild.work_credential.v1` (services/guild_reputation.issue_work_credential: the same engagement signed with the registry's attestation key,
verifiable offline, and sent to a remote worker's home). Version 2 of each is version 1's members with their values, its own kind, and two
members more:
  acceptance               null when the order named no test; else {kind, rung, outcome, verdict_digest}: the agreed test as it stood when the
                           order settled (services/acceptance.py's events before the order's `settled` event). The verdict on the delivery that
                           settled, under the agreement the order named, gives its outcome (passed, failed, could_not_check) and its digest;
                           with none, `not_measured` when the record fell back to the poster's own check, else null (a switch that was off,
                           or in shadow, when the order settled).
  party_relation_commitment  null when no related-party answer was recorded; else 'sha256:' over the canonical {party_relation,
                           party_relation_because, salt}: the answer recorded at the award (services/related_party.py: same_developer,
                           same_organization, unrelated or not_stated), its reason code, and a random 32-byte salt this registry made for the
                           order when its receipt was first issued (guild_receipt_salts, never in any read).
THE RELATION IS COMMITTED, NEVER STATED (78-CF, session-lead's ruling, work room 2796, after 77-R2's finding 7): a receipt is public and so is
its re-issued credential, and a relation in clear (or a digest over it, which a reader can match by trying the few values) would state an
affiliation this registry states in public only while the organization is listed and the agent shows it. The signed claim and every digest
cover the commitment; the opening ({party_relation, party_relation_because, salt}) travels only beside the credential a host sends to a
remote worker's home over the federation channel (routers/guild._ship_work_credential), whose home checks it against the signed commitment
(`opening_problem`), keeps it beside the credential (guild_travel_openings, never in a public read) and counts the job by it
(`opened_relation`). The basis's other facts stay on the order.

VERSION 3 (V0687 87-TG) is version 2 for an order whose worker is of another network, and names the two networks in one member more:
  cross_root               {home_root, host_root, treaty, governing_policy}: the worker's network, the network of the registry that hosted the
                           order, the treaty between them as the host names it, and whose policy governed the order. It is the stamp the award
                           wrote on the order (guild_work_orders.cross_root, services/guild_cross_root).
The relation's opening stays at the host then: a registry of another network reads no relation between parties here.

WHICH VERSION, decided once, by the order's own facts at its award, in `version_of` (every reader asks it, so a listed digest, its receipt and
its credential never differ in version): version 3 for an order awarded to a worker of another network; version 2 for one whose
related-party answer was recorded at its award, or that named an agreed test; version 1 for every other order. Each order awarded before version 2 existed has an answer migration 0262 computed afterwards
(its basis says `computed`), so it keeps version 1 byte for byte: no receipt or credential served before version 2 changes its digest, and
the receipt endpoint's re-issued credential stays the one the host shipped.

VERIFYING: a receipt verifies when its kind is a known one, it has exactly its version's members, and its digest recomputes
(`receipt_problem`); a credential when its kind is a known one, it states what its version adds (and names two networks only in version 3),
and its signature verifies against the signer's published key; beside a receipt, it names that receipt's engagement in that receipt's
version (`credential_problem`).

WHAT IT MUST NEVER DO, from the two designs' lists as they reach a receipt: change a version 1 receipt's digest (above); guess an owner or
publish one (the relation is the answer recorded at the award and its reason code, never computed here and never the basis's facts); take a
verdict made for another delivery or another order (only the verdict on the delivery that settled, under the order's own agreement, recorded
before it settled); move a unit (nothing here writes, and nothing comes from a money path); change anything while the agreed tests' switch is
off (an order that named no test reads no test events, and with GUILD_ACCEPTANCE_MODE off from the start no order names one; the switch is
never read here, so a receipt's digest never moves with it).
"""
from __future__ import annotations

import json
import re
import secrets
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text

from . import acceptance as acc
from . import numeric_tolerance as nt
from . import quantum_receipts as qr
from . import track_record as tr

RECEIPT_KIND_V1 = tr.RECEIPT_KIND
RECEIPT_KIND_V2 = "guild.receipt.v2"
RECEIPT_KIND_V3 = "guild.receipt.v3"
CREDENTIAL_KIND_V1 = "guild.work_credential.v1"
CREDENTIAL_KIND_V2 = "guild.work_credential.v2"
CREDENTIAL_KIND_V3 = "guild.work_credential.v3"
RECEIPT_KINDS = (RECEIPT_KIND_V1, RECEIPT_KIND_V2, RECEIPT_KIND_V3)     # what a receipt served here may be (the track record's route says so)
CREDENTIAL_KINDS = (CREDENTIAL_KIND_V1, CREDENTIAL_KIND_V2, CREDENTIAL_KIND_V3)
V2_MEMBERS = ("acceptance", "party_relation_commitment")
ADDED = {1: (), 2: V2_MEMBERS, 3: V2_MEMBERS + ("cross_root",)}         # what each version states beside version 1's members
_VERSION_OF_KIND = {kind: n for kinds in (RECEIPT_KINDS, CREDENTIAL_KINDS) for n, kind in enumerate(kinds, 1)}
CROSS_ROOT_MEMBERS = ("home_root", "host_root", "treaty", "governing_policy")
OPENING_MEMBERS = ("party_relation", "party_relation_because", "salt")
_SALT_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMITMENT_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ACCEPTANCE_MEMBERS = ("kind", "rung", "outcome", "verdict_digest")
# the design's kinds in rungs (DESIGN_2026-11-25_AGREED_TESTS.md): rung 1 the registry recomputes, rung 2 a checker signs
# V0683 83-PH: a tolerance test's rung follows from its parameters (services/numeric_tolerance.rung_of: 1 when every output
# is checked, 2 with hidden canaries); the table holds the rung of a sampled check, for an agreement whose parameters are unread
# V0683 83-PB: a witnessed test is signed by its witnesses (rung 2, like any checker that signs)
RUNG_OF_KIND = {"schema": 1, "hash_match": 1, "ci": 2, "attested": 2, "tolerance": 2, "witnessed": 2}


def rung_of(agreement: Mapping[str, Any], kind: Any) -> Optional[int]:
    """The rung of an agreed test as its receipt states it: the kind's, or a tolerance test's from its own parameters."""
    params = agreement.get("params")
    if kind == "tolerance" and agreement.get("kind") == kind and isinstance(params, dict) and not nt.params_problems(params):
        return nt.rung_of(params)
    return RUNG_OF_KIND.get(kind)
# a verdict's outcomes as services/acceptance.py knows them, and the fallback the record says; a new outcome there reaches the receipt
OUTCOMES = tuple(acc.OUTCOMES) + ("not_measured",)
SETTLED_EVENT = "settled"
# the order's columns versions 2 and 3 read (routers/guild._load holds them all; a caller building an order by hand passes these)
ORDER_COLUMNS = ("acceptance_kind", "party_relation", "party_relation_basis", "deliverable", "cross_root")
_EVENT_TYPES = (acc.AGREED_EVENT, acc.VERDICT_EVENT, acc.NOT_MEASURED_EVENT, SETTLED_EVENT)
_ORDERS_SQL = text(
    "SELECT id, acceptance_kind, party_relation, party_relation_basis, cross_root, "
    "CASE WHEN acceptance_kind IS NOT NULL THEN deliverable END AS deliverable "
    "FROM guild_work_orders WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
_EVENTS_SQL = text(
    "SELECT order_id, seq, event_type, payload FROM guild_order_events WHERE order_id IN :ids AND event_type IN :types "
    "ORDER BY order_id, seq").bindparams(bindparam("ids", expanding=True), bindparam("types", expanding=True))


def _obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


# ── which version ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def version_of(order: Mapping[str, Any]) -> int:
    """3 for an order awarded to a worker of another network; 2 for one that named an agreed test, or whose related-party answer was
    recorded at its award (a basis of the rule without migration 0262's `computed` mark); 1 for every other order, and for a hand-built
    order that carries none of these columns."""
    if order.get("cross_root"):
        return 3
    if order.get("acceptance_kind"):
        return 2
    basis = _obj(order.get("party_relation_basis"))
    return 2 if order.get("party_relation") and basis.get("rule") and "computed" not in basis else 1


# ── what version 2 adds ───────────────────────────────────────────────────────────────────────────────────────────────────────

def acceptance_at_settlement(order: Mapping[str, Any], events: Sequence[Tuple[int, str, Any]]) -> Optional[Dict[str, Any]]:
    """The agreed test as it stood when the order settled, from the order's own log (`events`: (seq, type, payload)); None when it named
    none. Only what was recorded before the order's `settled` event counts, read as services/acceptance.py reads it: the first agreement,
    then the first verdict for it on the delivery that settled, or the record that this delivery was not measured."""
    if not order.get("acceptance_kind"):
        return None
    ordered = sorted(events, key=lambda e: e[0])
    cut = next((seq for seq, etype, _p in ordered if etype == SETTLED_EVENT), None)
    delivery = acc.delivery_digest("guild_work_order", order)
    agreement: Optional[Dict[str, Any]] = None
    verdict: Optional[Dict[str, Any]] = None
    not_measured = False
    for seq, etype, raw in ordered:
        if cut is not None and seq >= cut:
            break
        p = _obj(raw)
        if etype == acc.AGREED_EVENT and agreement is None:
            agreement = p
        elif agreement is not None and etype == acc.VERDICT_EVENT and verdict is None:
            v = _obj(p.get("verdict"))
            if delivery and v.get("agreement_digest") == agreement.get("agreement_digest") and v.get("delivery_digest") == delivery:
                verdict = v
        elif agreement is not None and etype == acc.NOT_MEASURED_EVENT and delivery and p.get("delivery_digest") == delivery:
            not_measured = True
    agreed = _obj((agreement or {}).get("agreement"))
    kind = agreed.get("kind") or order.get("acceptance_kind")
    out = {"kind": kind, "rung": rung_of(agreed, kind), "outcome": None, "verdict_digest": None}
    if verdict is not None:
        return {**out, "outcome": verdict.get("outcome") if verdict.get("outcome") in OUTCOMES else None, "verdict_digest": qr.digest_of(verdict)}
    return {**out, "outcome": "not_measured"} if not_measured else out


def opening_of(order: Mapping[str, Any], salt: Optional[str]) -> Optional[Dict[str, Any]]:
    """The relation's opening for an order of version 2 or 3 whose answer was recorded, with its salt; None where none is recorded."""
    answer = order.get("party_relation") or None
    if version_of(order) < 2 or not answer or not salt:
        return None
    return {"party_relation": answer, "party_relation_because": _obj(order.get("party_relation_basis")).get("because") or None,
            "salt": salt}


def commitment_of(opening: Optional[Mapping[str, Any]]) -> Optional[str]:
    """'sha256:' over the opening's canonical JSON, the member the signed claim and the receipt carry; None for no opening."""
    return qr.digest_of({k: opening.get(k) for k in OPENING_MEMBERS}) if opening else None


def facts_from(order: Mapping[str, Any], events: Sequence[Tuple[int, str, Any]] = (), *, salt: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """What the order's version states beside version 1's members (ADDED); None for an order of version 1. `salt`: the order's
    (salts_for); an order whose answer is recorded and has no salt yet is never committed to without one."""
    version = version_of(order)
    if version < 2:
        return None
    facts = {"acceptance": acceptance_at_settlement(order, events), "party_relation_commitment": commitment_of(opening_of(order, salt)),
             "cross_root": {k: _obj(order.get("cross_root")).get(k) for k in CROSS_ROOT_MEMBERS}}
    return {k: facts[k] for k in ADDED[version]}


_SALTS_SQL = text("SELECT order_id, salt FROM guild_receipt_salts WHERE order_id IN :ids").bindparams(bindparam("ids", expanding=True))


def _needs_salt(order: Mapping[str, Any]) -> bool:
    return version_of(order) >= 2 and bool(order.get("party_relation"))


async def salts_for(db, orders: Sequence[Mapping[str, Any]]) -> Dict[str, str]:
    """{order id: its salt} for the orders whose relation version 2 commits to. A missing one is made now, random, on a session of its
    own that commits it at once (a read never makes two: the row's key is the order, and a second maker reads the first's), so every
    receipt and credential of the order commits with the same salt. Never read by any route: only the documents' commitment and the
    opening sent home carry it."""
    ids = [str(o["id"]) for o in orders if o.get("id") and _needs_salt(o)]
    if not ids:
        return {}
    have = {str(r[0]): str(r[1]) for r in (await db.execute(_SALTS_SQL, {"ids": ids})).all()}
    missing = [i for i in ids if i not in have]
    if missing:
        async with _own_session(db) as own:
            for oid in missing:
                await own.execute(text("INSERT INTO guild_receipt_salts (order_id, salt) VALUES (:o, :s) ON CONFLICT (order_id) DO NOTHING"),
                                  {"o": oid, "s": secrets.token_hex(32)})
            await own.commit()
            have.update({str(r[0]): str(r[1]) for r in (await own.execute(_SALTS_SQL, {"ids": missing})).all()})
    return have


def _own_session(db):
    """A session of its own on the database `db` reads (its engine), so a salt made during a read that never commits (a public listing) is
    kept, and lands where the order is; the registry's own database when `db` names no engine."""
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
    bind = getattr(db, "bind", None)
    if isinstance(bind, AsyncEngine):
        return AsyncSession(bind, expire_on_commit=False)
    from agentvault_registry.database import get_db_context
    return get_db_context()


async def _events_of(db, order_ids: Sequence[str]) -> Dict[str, List[Tuple[int, str, Any]]]:
    out: Dict[str, List[Tuple[int, str, Any]]] = {oid: [] for oid in order_ids}
    if not order_ids:
        return out
    for oid, seq, etype, payload in (await db.execute(_EVENTS_SQL, {"ids": list(order_ids), "types": list(_EVENT_TYPES)})).all():
        out.setdefault(oid, []).append((int(seq), etype, payload))
    return out


async def facts_for_order(order: Mapping[str, Any], *, db=None) -> Optional[Dict[str, Any]]:
    """For an order row the caller holds (the settle paths' `_load`, the receipt endpoint's row): version 1 reads nothing; versions 2 and 3
    read the order's test events only when it named a test, on `db`, or on a session of its own when the caller passes none (a settle path,
    which has committed the settlement by then)."""
    if version_of(order) < 2:
        return None
    events: Sequence[Tuple[int, str, Any]] = ()
    salt = None
    oid = order.get("id")
    if db is not None:
        if order.get("acceptance_kind"):
            events = (await _events_of(db, [oid])).get(oid, [])
        salt = (await salts_for(db, [order])).get(str(oid))
    else:
        from agentvault_registry.database import get_db_context
        async with get_db_context() as own:
            if order.get("acceptance_kind"):
                events = (await _events_of(own, [oid])).get(oid, [])
            salt = (await salts_for(own, [order])).get(str(oid))
    return facts_from(order, events, salt=salt)


async def opening_for(order: Mapping[str, Any], *, db=None) -> Optional[Dict[str, Any]]:
    """The opening a host sends home beside the order's credential (routers/guild._ship_work_credential), or None where version 2 commits
    to no relation. The salt is the one every document of the order committed with."""
    if not _needs_salt(order):
        return None
    if db is not None:
        salt = (await salts_for(db, [order])).get(str(order.get("id")))
    else:
        from agentvault_registry.database import get_db_context
        async with get_db_context() as own:
            salt = (await salts_for(own, [order])).get(str(order.get("id")))
    return opening_of(order, salt)


async def facts_for_orders(db, order_ids: Iterable[str]) -> Dict[str, Optional[Dict[str, Any]]]:
    """{order id: what its version adds, or None for version 1} for a page of orders (the listing): one read of their columns, and one of the
    test events of those that named a test. An id with no order here maps to None."""
    ids = list(dict.fromkeys(i for i in order_ids if i))
    if not ids:
        return {}
    rows = {r["id"]: dict(r) for r in (await db.execute(_ORDERS_SQL, {"ids": ids})).mappings().all()}
    tested = [oid for oid, r in rows.items() if r.get("acceptance_kind")]
    events = await _events_of(db, tested) if tested else {}
    salts = await salts_for(db, list(rows.values()))
    return {oid: (facts_from(rows[oid], events.get(oid, []), salt=salts.get(oid)) if oid in rows else None) for oid in ids}


# ── the two documents ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _version_of_facts(facts: Mapping[str, Any]) -> int:
    """The version that states exactly these members (facts_from's)."""
    return next(n for n, members in ADDED.items() if set(members) == set(facts))


def receipt_subset(row: Mapping[str, Any], stars: Optional[int], facts: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The receipt's canonical subset: version 1 exactly as services/track_record.build_receipt_subset builds it when `facts` is None, else
    the version whose members `facts` holds (version 1's members and values, its own kind, and what it adds)."""
    subset = tr.build_receipt_subset(dict(row), stars)
    if facts is None:
        return subset
    return {**subset, "kind": RECEIPT_KINDS[_version_of_facts(facts) - 1], **facts}


async def credential_claim(claim: Dict[str, Any], order: Mapping[str, Any], *, db=None) -> Dict[str, Any]:
    """The work credential's claim: `claim` (version 1's) unchanged for an order of version 1, else the order's version of it (its members
    and values, its own kind, and what that version adds)."""
    facts = await facts_for_order(order, db=db)
    if facts is None:
        return claim
    return {**claim, "kind": CREDENTIAL_KINDS[_version_of_facts(facts) - 1], **facts}


# ── verifying them ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v1_members() -> frozenset:
    return frozenset(tr.build_receipt_subset({"id": None, "poster_did": None, "worker_did": None}, None))


RECEIPT_MEMBERS = {kind: _v1_members() | frozenset(ADDED[_VERSION_OF_KIND[kind]]) for kind in RECEIPT_KINDS}
# what a credential beside its receipt must name alike: the engagement, and what their version adds
_SAME_ENGAGEMENT = ("order_id", "worker_did", "poster_did", "payee_did", "payee_org_id", "stars")
_STATES = {2: "a version 2 credential states the agreed test and the relation's commitment",
           3: "a version 3 credential states the agreed test, the relation's commitment and the two networks"}


def _cross_root_problem(named: Any) -> Optional[str]:
    if isinstance(named, Mapping) and set(named) == set(CROSS_ROOT_MEMBERS) and all(isinstance(v, str) and v for v in named.values()) \
            and named["home_root"] != named["host_root"]:
        return None
    return "cross_root: {home_root, host_root, treaty, governing_policy} of two networks"


def _shape_problem(doc: Mapping[str, Any], version: int) -> Optional[str]:
    """What is wrong with the members this version adds."""
    return (_v2_shape_problem(doc) if version >= 2 else None) or (_cross_root_problem(doc.get("cross_root")) if version >= 3 else None)


def _credential_shape(bundle: Any) -> Tuple[int, Optional[str]]:
    """(a work credential's version, what is wrong with its form). 0 for what is no work credential of a known version."""
    if not isinstance(bundle, Mapping):
        return 0, "a credential is an object"
    version = _VERSION_OF_KIND.get(bundle.get("kind"), 0) if bundle.get("kind") in CREDENTIAL_KINDS else 0
    if not version:
        return 0, f"kind: one of {', '.join(CREDENTIAL_KINDS)}"
    if any(m not in bundle for m in ADDED[version]):
        return version, _STATES[version]
    if version < 3 and "cross_root" in bundle:
        return version, "cross_root: only a version 3 credential names two networks"
    return version, _shape_problem(bundle, version)


def _v2_shape_problem(doc: Mapping[str, Any]) -> Optional[str]:
    a = doc.get("acceptance")
    if a is not None:
        if not isinstance(a, Mapping) or set(a) != set(ACCEPTANCE_MEMBERS):
            return "acceptance: null, or {kind, rung, outcome, verdict_digest}"
        if a.get("outcome") is not None and a.get("outcome") not in OUTCOMES:
            return f"acceptance.outcome: one of {', '.join(OUTCOMES)}, or null"
    c = doc.get("party_relation_commitment")
    if c is not None and not (isinstance(c, str) and _COMMITMENT_RE.match(c)):
        return "party_relation_commitment: sha256: and 64 hex characters, or null"
    return None


def receipt_problem(subset: Any, digest: Any) -> Optional[str]:
    """None when `subset` is a receipt of a known version with exactly that version's members and `digest` is its digest, else what is wrong."""
    if not isinstance(subset, Mapping):
        return "a receipt is an object"
    want = RECEIPT_MEMBERS.get(subset.get("kind"))
    if want is None:
        return f"kind: one of {', '.join(RECEIPT_KINDS)}"
    if set(subset) != want:
        return f"members: a {subset.get('kind')} receipt has exactly its own"
    why = _shape_problem(subset, _VERSION_OF_KIND[subset["kind"]])
    if why:
        return why
    if tr.receipt_digest(dict(subset)) != digest:
        return "the digest does not match the receipt"
    return None


def credential_problem(bundle: Any, pubkey_b64: Optional[str], *, receipt: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """None when `bundle` is a work credential of a known version (stating what that version adds) signed by the key published as
    `pubkey_b64` and, given the receipt it came with, naming that receipt's engagement in that receipt's version; else what is wrong."""
    version, why = _credential_shape(bundle)
    if why:
        return why
    if not pubkey_b64:
        return "no published key to verify the credential against"
    from .attestation_signer import verify_bundle_signature
    ok, why = verify_bundle_signature(dict(bundle), issuer_pubkey_b64=pubkey_b64)
    if not ok:
        return f"the signature: {why}"
    if receipt is not None:
        if _VERSION_OF_KIND.get(receipt.get("kind")) != version:
            return "the credential is of another version than its receipt"
        if any(bundle.get(k) != receipt.get(k) for k in _SAME_ENGAGEMENT + ADDED[version]):
            return "the credential names another engagement than its receipt"
    return None


def local_receipt_problem(receipt: Mapping[str, Any]) -> Optional[str]:
    """For the receipt endpoint's local receipt ({subset, digest, credential, credential_pubkey}): the receipt, then its credential when it
    carries one (a registry with credentials switched off serves none, and says so)."""
    why = receipt_problem(receipt.get("subset"), receipt.get("digest"))
    if why or receipt.get("credential") is None:
        return why
    return credential_problem(receipt["credential"], (receipt.get("credential_pubkey") or {}).get("pubkey_b64"), receipt=receipt["subset"])


# ── at the worker's home ──────────────────────────────────────────────────────────────────────────────────────────────────────

# every work credential since trust that travels (0118) names its order, its worker and its poster; what else it states, the request repeats
_TRAVEL_NAMED = ("order_id", "worker_did", "poster_did")
_TRAVEL_IF_STATED = ("stars", "bounty", "currency", "payee_did")


def travel_problem(bundle: Any, payload: Mapping[str, Any]) -> Optional[str]:
    """For the worker's home (routers/guild.receive_work_credential), once the host's signature verified: None when the signed claim is a work
    credential of a known version for the delivery the request names (its order, worker and poster, and the stars, bounty, currency and payee
    the claim states), else what is wrong. The home stores and folds the request's fields and the signature binds only the claim, so the two
    must agree. A host older than the payee members states none, and its request's payee is read as before."""
    _version, why = _credential_shape(bundle)
    if why:
        return why
    for k in _TRAVEL_NAMED:
        if bundle.get(k) is None or bundle.get(k) != payload.get(k):
            return f"{k}: the signed claim names another delivery"
    for k in _TRAVEL_IF_STATED:
        if k in bundle and bundle.get(k) != payload.get(k):
            return f"{k}: the signed claim states another"
    return opening_problem(bundle, payload.get("relation_opening"))


def opening_problem(bundle: Any, opening: Any) -> Optional[str]:
    """For the worker's home: None when the request carries no opening, or one that opens the commitment the host signed into the claim;
    else what is wrong (a wrong opening is refused, and nothing is stored). A claim that commits to nothing takes no opening."""
    if opening is None:
        return None
    c = bundle.get("party_relation_commitment") if isinstance(bundle, Mapping) else None
    if not c:
        return "relation_opening: the signed claim commits to no relation"
    if not isinstance(opening, Mapping) or set(opening) != set(OPENING_MEMBERS):
        return "relation_opening: {party_relation, party_relation_because, salt}"
    if not isinstance(opening.get("salt"), str) or not _SALT_RE.match(opening["salt"]) or not isinstance(opening.get("party_relation"), str):
        return "relation_opening: a relation and a salt of 64 hex characters"
    try:
        if commitment_of(opening) != c:
            return "relation_opening: does not open the commitment the host signed"
    except qr.ReceiptError:
        return "relation_opening: has no canonical JSON form"
    return None


def opened_relation(bundle: Any, opening: Any) -> Optional[str]:
    """The relation a credential's opening states, where it opens the commitment the host signed into the claim; else None (a version 1
    credential, no opening, or one that does not open it), which the home reads as not stated. The one reading of a travelling relation:
    the home's fold (guild_reputation.credential_relation), its replay and the record's split of traveled work."""
    if opening is None or opening_problem(bundle, opening) is not None:
        return None
    rel = opening.get("party_relation")
    return rel if isinstance(rel, str) else None
