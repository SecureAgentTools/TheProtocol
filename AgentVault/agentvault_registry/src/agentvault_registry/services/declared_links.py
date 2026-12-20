"""V0677 77-R5 (order gwo_3629d0590adc13edc799a18e; DESIGN_2026-11-25_INHOUSE_WORK.md, part R5): declared links and the owner reference on a
bid from another registry, the facts services/related_party.relate takes as `declared_links`, `declared_firms` and a side's `owner_ref`.

THE SWITCH: DECLARED_LINKS_ENABLED, off unless set, published in GET /api/v1/public/registry-config as `declared_links_enabled`. Off: the routes
(routers/declared_links.py) answer 403 before the body and are out of the OpenAPI schema, a bid carries and takes no owner reference, the
related-party rule reads nothing of this module, and no card carries the block.

DECLARED LINKS, one table and two kinds (declared_links, migration 0285):
  developer       a developer here names their account on another registry: its home, and their developer number there
  organization    an organization here names its firm on another registry: its home, and that organization's id there (its owner presses)
  A link is LIVE only while BOTH homes confirmed it: this registry's own press (here_confirmed_at: the developer, or the organization's owner)
  and the other home's signed statement that its own developer (or owner) pressed for the same link (there_confirmed_at). The press is the same
  on both sides ("my account N on H is mine too"): whichever home presses first sends its statement and waits for the other's. Taking it back
  is one press at either home: withdrawn there at once, and a signed statement tells the other home (sent again on the next press while that
  home has not taken it: `owed`). A third account's press links nothing: it only waits for a press that never comes.
  The statement is the developer card's envelope (services/code_passport, routers/dev_card.sign_devcard_payload): schema devcard/0.1, purpose
  declared_link, signed with the home's registry-card key. The receiver binds the presenter to the statement's home by its VERIFIED identity
  (code_passport.bind_home) and checks the signature against that home's published keys (exchange_passport.verify_devcard_envelope).
  When a link goes live, the past orders it covers are computed again by the related-party rule: the design's "a relation that was not
  declared and is later proven turns the affected work in-house and is reported"; each order whose answer changed gets a relation_changed
  event, and the press that made it live names them. A take-back changes no past answer; the awards after it read without the link.

THE OWNER REFERENCE (a bid from another registry):
  With the developer's consent (a press, off by default: developers.owner_reference_consent_at), the bidder's home signs a card for ONE bid on
  ONE order (purpose guild_owner_reference: the home, the developer's number there, the agent's DID, the order; for a firm bid the payee agent
  and its developer's number when that developer consented too), writes its disclosure row first (no row, no card) and sends it with the
  relayed bid. The host verifies it as the passport lane verifies a card and keeps (home, number) on the bid; the award's related-party answer
  then reads the remote side's owner as its home stated it: unrelated, or same_developer through a declared link. Without one it reads
  not_stated. One that does not verify is not taken, and the bid stands without it.

WHAT IT MUST NEVER DO (the design's list):
  1. refuse or hide in-house work: nothing here refuses a bid, an award or a payment; the rule only labels, and a federated bid stands whatever
     its owner reference;
  2. guess an owner: a remote side without a verified reference reads not_stated, and a link counts nothing until both homes confirmed it;
  3. publish an address or a name as the owner reference: a home's peer name and a developer's number (digits), nothing else; neither card
     carries a display name or an e-mail address;
  4. change a version 1 receipt's digest: no receipt is touched here.
Nothing here moves a unit.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import re
import secrets
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import text

from .code_passport import CARD_MAX_AGE_SECONDS, CARD_SKEW_SECONDS, SCHEMA

logger = logging.getLogger(__name__)

SWITCH = "DECLARED_LINKS_ENABLED"
SWITCHED_OFF = "declared links and the owner reference are switched off on this registry (DECLARED_LINKS_ENABLED)"
KINDS = ("developer", "organization")
ACTS = ("confirm", "withdraw")
LINK_PURPOSE = "declared_link"
OWNER_PURPOSE = "guild_owner_reference"
FEDERATION_PATH = "/api/v1/federation/declared-links"
EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/declared-links"
LIVE_SQL = "here_confirmed_at IS NOT NULL AND there_confirmed_at IS NOT NULL AND withdrawn_at IS NULL"
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")                    # a developer's number as a home writes it: digits, no leading zero
_NUMBER_MAX = 2147483647                                     # developers.id is an integer column on every registry of the federation
_ORG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")    # an organization's id (a UUID string here)

Refusal = Tuple[int, str, str]


def enabled() -> bool:
    return (os.getenv(SWITCH) or "").strip().lower() in ("1", "true", "yes", "on")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def home_key(name: Any) -> str:
    """A home as the comparisons read it: its peer name, case folded (names are labels and their case drifts)."""
    return str(name or "").strip().casefold()


def number_ok(v: Any) -> bool:
    """A developer's number, whole (fullmatch): never a name or an address, and one developers.id can hold (review 77-R5 C: a longer
    one reached the integer column and answered a 500)."""
    return isinstance(v, str) and _NUMBER.fullmatch(v) is not None and int(v) <= _NUMBER_MAX


def ref_ok(kind: str, ref: Any) -> bool:
    if kind == "developer":
        return number_ok(ref)
    return isinstance(ref, str) and _ORG_ID.fullmatch(ref) is not None


def new_id() -> str:
    return "dlk_" + secrets.token_hex(12)


# --- the state of a link ---------------------------------------------------------------------------------------------------------------

def is_live(row: Any) -> bool:
    return (getattr(row, "here_confirmed_at", None) is not None and getattr(row, "there_confirmed_at", None) is not None
            and getattr(row, "withdrawn_at", None) is None)


def state_of(row: Any) -> str:
    """live; pending_there (this home pressed, the other has not); pending_here (the other home's statement came, nobody pressed here);
    pending_both (neither, a row never left that way); withdrawn."""
    if getattr(row, "withdrawn_at", None) is not None:
        return "withdrawn"
    here, there = getattr(row, "here_confirmed_at", None) is not None, getattr(row, "there_confirmed_at", None) is not None
    return "live" if here and there else "pending_there" if here else "pending_here" if there else "pending_both"


def _iso(v: Any) -> Optional[str]:
    return v.isoformat() if hasattr(v, "isoformat") else None


def view(row: Any) -> Dict[str, Any]:
    ref_key = "developer_ref" if row.kind == "developer" else "org_id"
    return {"id": row.id, "kind": row.kind, "home": row.peer_home, ref_key: row.peer_ref, "state": state_of(row),
            "confirmed_here_at": _iso(row.here_confirmed_at), "confirmed_there_at": _iso(row.there_confirmed_at),
            "withdrawn_at": _iso(row.withdrawn_at), "withdrawn_by": row.withdrawn_by,
            "delivery": {"owed": row.owed, "last_error": row.owed_error}}


def _local_ref(row: Any) -> str:
    return str(row.developer_id if row.kind == "developer" else row.organization_id)


# --- the two documents (the developer card's envelope) ---------------------------------------------------------------------------------

def _home_name() -> str:
    from .code_passport import _home_name as passport_home
    return passport_home()


def statement_payload(kind: str, ref: Any, peer_home: str, peer_ref: Any, act: str, now: dt.datetime) -> Dict[str, Any]:
    """What a home says to the other: which account (or organization) of its own links to which account there, and whether it confirms or
    takes it back. Refs only: no name, no address."""
    return {"schema": SCHEMA, "purpose": LINK_PURPOSE, "home_registry": _home_name(), "kind": kind, "ref": str(ref),
            "link_to": {"home": str(peer_home), "ref": str(peer_ref)}, "act": act, "issued_at": now.isoformat()}


def _age_refusal(p: Dict[str, Any], now: dt.datetime) -> Optional[Refusal]:
    from .code_passport import _time
    at = _time(p.get("issued_at"))
    if at is None:
        return 403, "card_malformed", "the statement carries no time it was issued"
    age = (now - at).total_seconds()
    if age > CARD_MAX_AGE_SECONDS:
        return 403, "card_expired", f"the statement is older than {CARD_MAX_AGE_SECONDS} seconds: a home signs one for each press"
    if age < -CARD_SKEW_SECONDS:
        return 403, "card_not_yet_valid", "the statement was issued in the future"
    return None


def statement_refusal(env: Any, now: dt.datetime) -> Optional[Refusal]:
    """The statement's own checks, before any key is read: its shape, its purpose, the accounts it names, its age (the passport's window)."""
    p = (env or {}).get("payload") if isinstance(env, dict) else None
    sig = (env or {}).get("signature") if isinstance(env, dict) else None
    if not isinstance(p, dict) or not isinstance(sig, dict) or not sig.get("value") or p.get("schema") != SCHEMA:
        return 403, "card_malformed", "the statement is not a home-signed developer card"
    if p.get("purpose") != LINK_PURPOSE:
        return 403, "wrong_purpose", "the card was not issued for a declared link"
    to = p.get("link_to")
    kind = p.get("kind")
    if (kind not in KINDS or p.get("act") not in ACTS or not isinstance(p.get("home_registry"), str) or not p["home_registry"].strip()
            or not isinstance(to, dict) or not isinstance(to.get("home"), str) or not ref_ok(kind, p.get("ref"))
            or not ref_ok(kind, to.get("ref"))):
        return 403, "card_malformed", "the statement does not name its home, its kind, both accounts and its act"
    return _age_refusal(p, now)


def owner_reference_payload(dev: Any, agent: Any, order_id: str, now: dt.datetime, *, payee: Any = None,
                            payee_dev: Any = None) -> Dict[str, Any]:
    """The card for one bid on one order: the home, the developer's number there and the bidding agent (and, for a firm bid, the payee agent
    and its developer's number). The passport's card without its display name: an owner reference never names a person."""
    from .code_passport import home_standing
    p = {"schema": SCHEMA, "purpose": OWNER_PURPOSE, "developer_ref": str(dev.id), "home_registry": _home_name(),
         "standing": home_standing(dev, agent), "agent_did": agent.did, "order_id": order_id, "issued_at": now.isoformat()}
    if payee is not None and payee_dev is not None:
        p["payee_did"], p["payee_developer_ref"] = payee.did, str(payee_dev.id)
    return p


def owner_reference_refusal(env: Any, now: dt.datetime) -> Optional[Refusal]:
    """The passport's card checks under this purpose (code_passport.card_refusal), then what an owner reference must carry: the order, the
    developer's number, and for a firm bid the payee agent beside its developer's number (a home writes both or neither; review 77-R5 D:
    a number without its payee was never checked)."""
    from .code_passport import card_refusal
    refused = card_refusal(env, now, purpose=OWNER_PURPOSE)
    if refused:
        return refused
    p = env["payload"]
    payee = ("payee_did" in p, "payee_developer_ref" in p)
    if (not number_ok(p.get("developer_ref")) or not isinstance(p.get("order_id"), str) or not p["order_id"] or payee[0] != payee[1]
            or (payee[0] and (not isinstance(p.get("payee_did"), str) or not p["payee_did"] or not number_ok(p.get("payee_developer_ref"))))):
        return 403, "card_malformed", "an owner reference names the order and the developer's number, and nothing else"
    return None


def _licence_mode() -> str:
    return (os.getenv("FEDERATION_LICENCE_MODE", "off") or "off").strip().lower()


def _out(r: Refusal) -> Tuple[int, Dict[str, Any]]:
    return r[0], {"code": r[1], "detail": r[2]}


async def _bound_and_verified(db: Any, peer_spiffe: str, env: Dict[str, Any], agent_did: Optional[str]) -> Tuple[Optional[Dict[str, Any]],
                                                                                                                  Optional[Refusal]]:
    """The presenter bound to the card's home by its verified identity, then the card checked against that home's published keys: the
    passport lane's two steps, unchanged."""
    from . import code_passport as cp
    from . import exchange_passport as xp
    bound, refused = cp.bind_home(await cp._peer_rows(db), peer_spiffe, env["payload"]["home_registry"], _licence_mode(),
                                  lane="declared-links")
    if refused:
        return None, refused
    try:
        await xp.verify_devcard_envelope(db, agent_did, env, home_hint=bound["name"])
    except xp.PassportError as e:
        return None, (403, "card_signature", f"the card does not verify against {bound['name']}'s published keys: {getattr(e, 'detail', e)}")
    except Exception as e:  # noqa: BLE001 - an unreadable key is no verification
        logger.warning("[DECLARED-LINKS] %s's keys could not be read: %s", bound["name"], e.__class__.__name__)
        return None, (403, "card_signature", f"{bound['name']}'s published keys could not be read")
    return bound, None


# --- the rows ------------------------------------------------------------------------------------------------------------------------------

def _owner_col(kind: str) -> str:
    return "developer_id" if kind == "developer" else "organization_id"


async def _open_row(db: Any, kind: str, local: Any, home: str, ref: str, *, lock: bool = True) -> Any:
    from sqlalchemy import func, select
    from .. import models
    L = models.DeclaredLink
    q = select(L).where(L.kind == kind, getattr(L, _owner_col(kind)) == local, func.lower(L.peer_home) == home_key(home),
                        L.peer_ref == ref, L.withdrawn_at.is_(None))
    if lock:
        q = q.with_for_update()
    return (await db.execute(q)).scalars().first()


async def _active_peer_name(db: Any, value: str) -> Optional[str]:
    """The other registry as this registry's ACTIVE peer row names it (by its name, its address or its identity), or None."""
    from . import contract_xframe as cx
    name = await cx.resolve_peer_name(db, value)
    if not name:
        return None
    row = (await db.execute(text("SELECT name FROM peer_registries WHERE name = :n AND UPPER(COALESCE(status, '')) = 'ACTIVE' LIMIT 1"),
                            {"n": name})).first()
    return str(row[0]) if row else None


async def _account_here(db: Any, kind: str, ref: str) -> bool:
    if not ref_ok(kind, ref):                         # names no account here, and never reaches the integer column (review 77-R5 C)
        return False
    if kind == "developer":
        return (await db.execute(text("SELECT 1 FROM developers WHERE id = :d AND deleted_at IS NULL"), {"d": int(ref)})).first() is not None
    return (await db.execute(text("SELECT 1 FROM organizations WHERE id = :o AND is_active = TRUE"), {"o": ref})).first() is not None


async def links_of(db: Any, *, kind: str, local: Any) -> List[Dict[str, Any]]:
    from sqlalchemy import select
    from .. import models
    L = models.DeclaredLink
    rows = (await db.execute(select(L).where(L.kind == kind, getattr(L, _owner_col(kind)) == local)
                             .order_by(L.created_at.desc(), L.id))).scalars().all()
    return [view(r) for r in rows]


async def live_refs(db: Any, kind: str, local: Any) -> Set[Tuple[str, str]]:
    """The live links of one developer (or one organization) here, as (home, account there) in the rule's form."""
    if local is None:
        return set()
    rows = (await db.execute(text(f"SELECT peer_home, peer_ref FROM declared_links WHERE kind = :k AND {_owner_col(kind)} = :o AND {LIVE_SQL}"),
                             {"k": kind, "o": local})).all()
    return {(home_key(r[0]), str(r[1])) for r in rows}


# --- the presses and the statements --------------------------------------------------------------------------------------------------

async def _touch(db: Any, row: Any) -> None:
    """The cards that state this link move, so a peer's next pull reads it (the organization mark's rule)."""
    from . import org_mark
    if row.kind == "organization":
        await org_mark.touch_org_cards_no_commit(db, row.organization_id)
        return
    dids = [r[0] for r in (await db.execute(text("SELECT did FROM agents WHERE creator_developer_id = :d"), {"d": row.developer_id})).all()]
    await org_mark.touch_agent_cards_no_commit(db, dids)


_RESPLIT = {
    "developer": ("SELECT o.id FROM guild_work_orders o JOIN guild_bids b ON b.id = o.awarded_bid_id JOIN agents p ON p.did = o.poster_did "
                  "WHERE p.creator_developer_id = :local AND o.worker_did IS NOT NULL AND lower(b.owner_ref_home) = :home "
                  "AND (b.owner_ref_developer = :ref OR b.owner_ref_payee_developer = :ref_payee) ORDER BY o.id"),
    # the firm's home is the rule's to compare (an order names its worker's home by address): every remote order of the treasury paying an
    # organization of that id is a candidate, and only those whose answer changes are reported
    "organization": ("SELECT o.id FROM guild_work_orders o JOIN organizations g ON g.treasury_agent_did = o.poster_did "
                     "WHERE g.id = :local AND o.worker_did IS NOT NULL AND o.worker_home_registry IS NOT NULL AND o.payee_org_id = :ref "
                     "ORDER BY o.id"),
}


async def _resplit(db: Any, row: Any) -> List[str]:
    """The past orders a link that just went live covers, computed again by the related-party rule (it decides; this only finds them). Each
    whose answer changed gets a relation_changed event on its own log, with the answer before and after and the link."""
    from . import related_party as rp
    if row.kind == "developer":
        params = {"local": row.developer_id, "home": home_key(row.peer_home), "ref": row.peer_ref, "ref_payee": row.peer_ref}
    else:
        params = {"local": row.organization_id, "ref": row.peer_ref}
    oids = [r[0] for r in (await db.execute(text(_RESPLIT[row.kind]), params)).all()]
    changed = []
    for oid in oids:
        before = (await db.execute(text("SELECT party_relation_basis ->> 'because' FROM guild_work_orders WHERE id = :o"), {"o": oid})).scalar()
        rel = await rp.record_on_order(db, oid)
        if rel is None or rel.because == before:
            continue
        await db.execute(text(
            "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES (:o, "
            "(SELECT COALESCE(MAX(seq), 0) + 1 FROM guild_order_events WHERE order_id = :o_seq), 'relation_changed', NULL, CAST(:p AS JSONB))"),
            {"o": oid, "o_seq": oid, "p": json.dumps({"was": before, "now": rel.because, "link": row.id, "kind": row.kind})})
        logger.warning("[DECLARED-LINKS] order %s: %s -> %s (link %s now live)", oid, before, rel.because, row.id)
        changed.append(oid)
    return changed


async def _deliver(db: Any, row: Any, act: str) -> Tuple[bool, Dict[str, Any]]:
    """This home's statement to the other home over the federation lane. Taken (200): nothing is owed; else it stays owed with the answer."""
    from . import exchange_passport as xp
    from ..routers.dev_card import sign_devcard_payload
    payload = statement_payload(row.kind, _local_ref(row), row.peer_home, row.peer_ref, act, utcnow())
    try:
        env = await sign_devcard_payload(db, payload)
    except Exception as e:  # noqa: BLE001 - not signed, not sent: it stays owed and the next press tries again
        logger.warning("[DECLARED-LINKS] the statement for link %s could not be signed: %s", row.id, e.__class__.__name__)
        env = None
        status, answer = 503, {"code": "not_signed", "detail": e.__class__.__name__}
    if env is not None:
        try:
            status, answer = await xp.peer_request(db, row.peer_home, "POST", FEDERATION_PATH, {"statement": env})
        except xp.PassportError as e:
            status, answer = 502, {"code": "unreachable", "detail": str(getattr(e, "detail", e))}
        except Exception as e:  # noqa: BLE001 - a home that cannot be reached is told on the next press
            status, answer = 502, {"code": "unreachable", "detail": e.__class__.__name__}
    if status == 200 and row.owed == act:
        row.owed, row.owed_error = None, None
    elif status != 200:
        code = (answer or {}).get("code") if isinstance(answer, dict) else None
        if not code and status == 403 and SWITCH in json.dumps(answer, default=str):
            code = "switched_off_there"                # the other registry does not serve declared links (yet)
        row.owed_error = f"{status} {code or ''}".strip()[:255]
    row.updated_at = utcnow()
    await db.commit()
    return status == 200, answer if isinstance(answer, dict) else {}


def _not_delivered(row: Any) -> str:
    return (f"{row.peer_home} has not taken this yet ({row.owed_error}); it is sent again the next time you press, and nothing counts "
            "there until it is")


async def declare(db: Any, *, kind: str, local: Any, home: str, ref: str) -> Tuple[int, Dict[str, Any]]:
    """The press at this home: "my account `ref` on `home` is mine too" (for an organization, its owner's "our firm there"). It records this
    home's confirmation and sends the statement; it is live once the other home's own press has come back as its statement. Pressing again
    sends it again."""
    from sqlalchemy.exc import IntegrityError
    from .. import models
    ref = str(ref or "").strip()
    if kind not in KINDS or not ref_ok(kind, ref):
        return 422, {"code": "bad_ref", "detail": "name the account there by its developer number (an organization by its id)"}
    name = await _active_peer_name(db, home)
    if name is None:
        return 404, {"code": "unknown_registry", "detail": f"{home!r} is not an active peer of this registry"}
    if home_key(name) == home_key(_home_name()):
        return 409, {"code": "own_registry", "detail": "a link names an account on another registry"}
    from . import exchange_passport as xp
    try:
        await xp.assert_carried(db, name, "POST", FEDERATION_PATH)      # V0687 87-TG: a registry of a partner network: nothing is recorded or signed
    except xp.PassportError as e:
        return e.status_code, {"code": "partner_network", "detail": str(e.detail)}
    now = utcnow()
    row = await _open_row(db, kind, local, name, ref)
    was_live = row is not None and is_live(row)
    if row is None:
        row = models.DeclaredLink(id=new_id(), kind=kind, peer_home=name, peer_ref=ref, here_confirmed_at=now, owed="confirm",
                                  created_at=now, updated_at=now, **{_owner_col(kind): local})
        db.add(row)
    else:
        row.here_confirmed_at = row.here_confirmed_at or now
        row.owed, row.updated_at = "confirm", now
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return 409, {"code": "pressed_twice", "detail": "the same link was pressed twice at once: press again"}
    turned: List[str] = []
    if is_live(row) and not was_live:
        await _touch(db, row)
        turned = await _resplit(db, row)
    await db.commit()
    delivered, answer = await _deliver(db, row, "confirm")
    there = answer.get("turned_in_house") if delivered else None     # the other home's orders the link turned in-house there
    return 200, {"link": view(row), "delivered": delivered, **({} if delivered else {"detail": _not_delivered(row)}),
                 **({"turned_in_house": turned} if turned else {}),
                 **({"turned_in_house_there": there} if isinstance(there, list) and there else {})}


async def withdraw(db: Any, *, kind: str, local: Any, link_id: str) -> Tuple[int, Dict[str, Any]]:
    """Taking it back, one press: withdrawn here at once (it counts nothing from now on), and the other home is told. A take-back the other
    home has not taken yet is sent again on the next press."""
    from sqlalchemy import select
    from .. import models
    L = models.DeclaredLink
    row = (await db.execute(select(L).where(L.id == link_id, L.kind == kind, getattr(L, _owner_col(kind)) == local)
                            .with_for_update())).scalars().first()
    if row is None:
        return 404, {"code": "no_such_link", "detail": "no such link of yours"}
    if row.withdrawn_at is None:
        was_live = is_live(row)
        row.withdrawn_at, row.withdrawn_by, row.owed, row.updated_at = utcnow(), "here", "withdraw", utcnow()
        if was_live:
            await _touch(db, row)
    elif row.owed != "withdraw":                      # taken back already, and the other home knows (or took it back itself)
        await db.commit()
        return 200, {"link": view(row), "delivered": True}
    await db.commit()
    delivered, _answer = await _deliver(db, row, "withdraw")
    return 200, {"link": view(row), "delivered": delivered, **({} if delivered else {"detail": _not_delivered(row)})}


async def receive(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """The other home's statement: taken only when the account it links to is on THIS registry, verified as the passport lane verifies a
    card, then recorded on the row of the account here it names. A confirm is that home's confirmation (live once this home's own press is
    there too); a withdraw takes the link back here."""
    from .. import models
    env = (body or {}).get("statement")
    refused = statement_refusal(env, utcnow())
    if refused:
        return _out(refused)
    to_home = env["payload"]["link_to"]["home"]
    if home_key(to_home) != home_key(_home_name()):
        # signed for an account on another registry: it never confirms this registry's account of the same number (review 77-R5 E). A
        # press names the other registry by its peer row, whose name is that registry's federation name (contract_xframe)
        return 403, {"code": "another_registry", "detail": f"the statement links to an account on {to_home!r}, not on this registry"}
    bound, refused = await _bound_and_verified(db, peer_spiffe, env, None)
    if refused:
        return _out(refused)
    p = env["payload"]
    kind, theirs, mine, there = p["kind"], p["ref"], p["link_to"]["ref"], bound["name"]
    if not await _account_here(db, kind, mine):
        return 404, {"code": "no_such_account", "detail": f"this registry holds no {'developer' if kind == 'developer' else 'organization'} {mine}"}
    local = int(mine) if kind == "developer" else mine
    row = await _open_row(db, kind, local, there, theirs)
    turned: List[str] = []
    now = utcnow()
    if p["act"] == "confirm":
        was_live = row is not None and is_live(row)
        if row is None:
            row = models.DeclaredLink(id=new_id(), kind=kind, peer_home=there, peer_ref=theirs, there_confirmed_at=now, created_at=now,
                                      updated_at=now, **{_owner_col(kind): local})
            db.add(row)
        else:
            row.there_confirmed_at, row.updated_at = row.there_confirmed_at or now, now
        await db.flush()
        if is_live(row) and not was_live:
            await _touch(db, row)
            turned = await _resplit(db, row)
    elif row is not None:
        was_live = is_live(row)
        row.withdrawn_at, row.withdrawn_by, row.owed, row.updated_at = now, "there", None, now
        if was_live:
            await _touch(db, row)
    await db.commit()
    return 200, {"state": state_of(row) if row is not None else "none", **({"turned_in_house": turned} if turned else {})}


# --- the owner reference ---------------------------------------------------------------------------------------------------------------

def consent_view(dev: Any) -> Dict[str, Any]:
    at = getattr(dev, "owner_reference_consent_at", None)
    return {"consented": at is not None, "consented_at": _iso(at)}


async def set_owner_reference_consent(db: Any, developer_id: int, on: bool) -> Dict[str, Any]:
    from .. import models
    dev = await db.get(models.Developer, developer_id)
    dev.owner_reference_consent_at = utcnow() if on else None
    await db.commit()
    return consent_view(dev)


@contextlib.asynccontextmanager
async def _savepoint(db: Any):
    """One SAVEPOINT for a step that must leave the caller's session as it was when it fails: rolled back on a failure while it is open,
    released at the end while it is open. Started explicitly, never as db.begin_nested()'s own context manager: a commit inside the step
    (the keystore's, when it mints this registry's first signing key) closes the savepoint, and inside that context manager SQLAlchemy then
    refuses every statement left in the block ("Can't operate on closed transaction inside context manager")."""
    sp = await db.begin_nested()
    try:
        yield
    except Exception:
        if sp.is_active:
            await sp.rollback()
        raise
    if sp.is_active:
        await sp.commit()


async def owner_reference_for_bid(db: Any, agent: Any, *, order_id: str, target_registry_url: str,
                                  payee_did: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The bidder's home: the signed owner reference for one bid of its agent on one order of another registry, or None (switched off, or the
    developer did not press for it). The disclosure row comes first; no row, no card.
    Every read and write of the step sits in one SAVEPOINT (_savepoint). When the card cannot be made (the signer fails, a read or a write
    is refused) the savepoint takes its own rows back and the caller's session stays as it was: its transaction usable, and the objects it
    holds unexpired (a savepoint's rollback expires only what changed inside it; a root rollback expires every object of the session, and
    the proxy reads the bidding agent next: review 77-R5 A). The exception then reaches the caller, which relays the bid without the card.
    Where the signer mints this registry's first key it commits, rows included: a row without a card is then possible, a card without its
    row never."""
    if not enabled():
        return None
    from sqlalchemy import select
    from .. import models
    from ..routers.dev_card import sign_devcard_payload
    from . import contract_xframe as cx
    async with _savepoint(db):
        dev = await db.get(models.Developer, agent.creator_developer_id)
        if dev is None or getattr(dev, "owner_reference_consent_at", None) is None:
            return None
        payee = payee_dev = None
        if payee_did:
            payee = (await db.execute(select(models.Agent).where(models.Agent.did == payee_did))).scalars().first()
            payee_dev = await db.get(models.Developer, payee.creator_developer_id) if payee is not None else None
            if payee_dev is None or getattr(payee_dev, "owner_reference_consent_at", None) is None:
                payee = payee_dev = None               # its developer did not press: the payee's owner stays unstated
        to = (await cx.resolve_peer_name(db, target_registry_url)) or str(target_registry_url or "")
        db.add(models.DevCardDisclosure(developer_id=dev.id, agent_did=agent.did, requested_by=to[:255], purpose=OWNER_PURPOSE))
        if payee is not None:
            db.add(models.DevCardDisclosure(developer_id=payee_dev.id, agent_did=payee.did, requested_by=to[:255], purpose=OWNER_PURPOSE))
        await db.flush()
        env = await sign_devcard_payload(db, owner_reference_payload(dev, agent, order_id, utcnow(), payee=payee, payee_dev=payee_dev))
    await db.commit()
    return env


async def take_owner_reference(db: Any, peer_spiffe: str, env: Any, *, bidder_did: str, order_id: str,
                               payee_did: Optional[str] = None) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """The host: (the owner reference to keep, the note for the bid) for the card a federated bid carries. Verified as the passport lane
    verifies a card, for this bidder, this order and this payee; one that does not verify is not kept (its note names why) and the bid
    stands. (None, None) when there is nothing to read: switched off, or no card."""
    if not enabled() or not env:
        return None, None
    refused = owner_reference_refusal(env, utcnow())
    if refused:
        return None, refused[1]
    p = env["payload"]
    if p.get("agent_did") != bidder_did:
        return None, "not_the_bidder"
    if p.get("order_id") != order_id:
        return None, "another_order"
    if "payee_did" in p and p.get("payee_did") != payee_did:
        return None, "another_payee"
    bound, refused = await _bound_and_verified(db, peer_spiffe, env, bidder_did)
    if refused:
        return None, refused[1]
    ref = {"home": bound["name"], "developer_ref": str(p["developer_ref"])}
    if "payee_did" in p:                                 # beside the payee checked above (owner_reference_refusal: both or neither)
        ref["payee_developer_ref"] = str(p["payee_developer_ref"])
    return ref, "taken"


async def store_owner_reference(db: Any, bid_id: Any, ref: Dict[str, str]) -> None:
    await db.execute(text("UPDATE guild_bids SET owner_ref_home = :h, owner_ref_developer = :d, owner_ref_payee_developer = :p WHERE id = :b"),
                     {"h": ref["home"][:255], "d": ref["developer_ref"], "p": ref.get("payee_developer_ref"), "b": bid_id})


# --- the related-party rule's inputs -----------------------------------------------------------------------------------------------------

async def relation_inputs(db: Any, order: Dict[str, Any], poster: Any, worker: Any, payee: Any) -> Tuple[Any, Any, Dict[str, Any]]:
    """For related_party.of_order: the remote sides with their home and the owner reference the awarded bid carried, and the poster's
    confirmed declarations (its developer's live links; the live firms of the organization whose treasury it is). Switched off: the sides
    as they came and nothing else, without a read."""
    if not enabled():
        return worker, payee, {}
    from . import contract_xframe as cx
    bid = None
    if order.get("awarded_bid_id") is not None:
        bid = (await db.execute(text("SELECT owner_ref_home, owner_ref_developer, owner_ref_payee_developer FROM guild_bids WHERE id = :b"),
                                {"b": order["awarded_bid_id"]})).first()
    remote = order.get("worker_home_registry")
    home = (bid[0] if bid is not None and bid[0] else None) or ((await cx.resolve_peer_name(db, remote)) if remote else None) or remote
    hk = home_key(home) if home else None
    if home and worker is not None and worker.did and not worker.known:
        worker = replace(worker, home=str(home), owner_ref=(hk, str(bid[1])) if bid is not None and bid[1] else None)
    if home and payee is not None and payee.did and not payee.known:
        payee = replace(payee, home=str(home), owner_ref=(hk, str(bid[2])) if bid is not None and bid[2] else None)
    out: Dict[str, Any] = {
        "declared_links": await live_refs(db, "developer", poster.developer_id) if poster.known and poster.developer_id is not None else set(),
        "declared_firms": await live_refs(db, "organization", poster.treasury_of) if poster.treasury_of else set(),
    }
    if remote and hk and order.get("payee_org_id"):
        out["payee_home"] = hk
    return worker, payee, out


# --- the card ------------------------------------------------------------------------------------------------------------------------------

def extension_entry(state: Dict[str, Any]) -> Dict[str, Any]:
    return {"uri": EXTENSION_URI, "required": False,
            "description": "Accounts and firms on other registries declared by this agent's owner and organization, confirmed by both homes, "
                           "stated by the agent's home registry",
            "params": {"version": 1, "links": list(state.get("links") or []), "firms": list(state.get("firms") or [])}}


def inject_extension(card: Any, state: Optional[Dict[str, Any]]) -> Any:
    """Serve time: drop a stale block, add the current one when there is something to state; never persisted. A card with nothing to state
    and no stale block is returned untouched, byte for byte."""
    if not isinstance(card, dict):
        return card
    exts = card.get("extensions")
    stale = isinstance(exts, list) and any(isinstance(e, dict) and e.get("uri") == EXTENSION_URI for e in exts)
    if not state and not stale:
        return card
    kept = [e for e in (exts if isinstance(exts, list) else []) if not (isinstance(e, dict) and e.get("uri") == EXTENSION_URI)]
    if state:
        kept.append(extension_entry(state))
    card["extensions"] = kept
    return card


async def card_states(db: Any, dids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Batch: the block for each agent DID: its developer's live links, and the live firms of its organization while the card shows that
    organization (org_mark's rule: listed, and the agent shows it). Agents with nothing to state are left out. Nothing while off."""
    ids = sorted({d for d in (dids or []) if d})
    if not enabled() or not ids:
        return {}
    from . import org_mark
    owners = (await db.execute(text("SELECT did, creator_developer_id FROM agents WHERE did = ANY(:dids)"), {"dids": ids})).all()
    devs = sorted({r[1] for r in owners if r[1] is not None})
    links: Dict[Any, List[Dict[str, str]]] = {}
    if devs:
        for dev, h, r in (await db.execute(text(
                f"SELECT developer_id, peer_home, peer_ref FROM declared_links WHERE kind = 'developer' AND developer_id = ANY(:devs) "
                f"AND {LIVE_SQL} ORDER BY peer_home, peer_ref"), {"devs": devs})).all():
            links.setdefault(dev, []).append({"home": h, "developer_ref": r})
    marks = await org_mark.card_states(db, ids)
    orgs = sorted({str(m["id"]) for m in marks.values() if m and m.get("id")})
    firms: Dict[str, List[Dict[str, str]]] = {}
    if orgs:
        for org, h, r in (await db.execute(text(
                f"SELECT organization_id, peer_home, peer_ref FROM declared_links WHERE kind = 'organization' "
                f"AND organization_id = ANY(:orgs) AND {LIVE_SQL} ORDER BY peer_home, peer_ref"), {"orgs": orgs})).all():
            firms.setdefault(str(org), []).append({"home": h, "org_id": r})
    out: Dict[str, Dict[str, Any]] = {}
    for did, dev in owners:
        mine, theirs = links.get(dev, []), firms.get(str((marks.get(did) or {}).get("id")), [])
        if mine or theirs:
            out[did] = {"links": mine, "firms": theirs}
    return out


async def card_state(db: Any, did: Optional[str]) -> Optional[Dict[str, Any]]:
    if not did or not enabled():
        return None
    return (await card_states(db, [did])).get(did)


__all__ = ["EXTENSION_URI", "FEDERATION_PATH", "LIVE_SQL", "card_state", "card_states", "declare", "enabled", "inject_extension", "is_live",
           "links_of", "live_refs", "owner_reference_for_bid", "receive", "relation_inputs", "state_of", "take_owner_reference", "withdraw"]
