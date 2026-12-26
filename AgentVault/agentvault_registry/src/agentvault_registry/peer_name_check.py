"""Does every identity, name and address this registry knows name the same peer in V0687 as in V0686? (V0687 87-TG)

From V0687 on the registry named inside an identity is looked for in that identity's own trust domain (services/contract_xframe.registry_in_identity).
This asks both ways of looking, side by side, for every value it can derive from this registry's own rows:

    python -m agentvault_registry.peer_name_check

  - run it before the registry is moved, in a one-off container of the new image with the registry's own settings. It only reads, in one
    transaction that is set read only, and it calls no other service;
  - the values: every peer's name, addresses and the identities a registry of its kind presents; every licence's identity; and the registries that
    the contracts, orders, bids, rooms, delegations and mirrored agent cards of this database name;
  - exit 0: both ways name the same peer for every value; 1: at least one value is answered differently, or an active peer has no trust domain on
    record (its identity names nobody from V0687 on), so do not move this registry; 2: it could not read what it needs, which is not a pass.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import sys
from typing import Any, List, NamedTuple, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .core.licence_identity import NESTED_FRAME_LICENCE_PREFIX, frame_licence_trust_domain, licence_identity, parse_frame_licence_identity
from .services import contract_xframe, peer_identity

FRAME_TYPES = ("frame", "direct_peer", "partner")

PEERS = "SELECT name, status, peer_type, trust_domain, spiffe_id, base_url, cached_registry_card FROM peer_registries ORDER BY name"
LICENCES = "SELECT operator_did, licensee_type FROM federation_licenses ORDER BY operator_did"
STORED = (
    ("contracts", "SELECT DISTINCT counterparty_home_registry FROM contracts"),
    ("orders", "SELECT DISTINCT worker_home_registry FROM guild_work_orders"),
    ("bids", "SELECT home_registry_url FROM guild_bids UNION SELECT owner_ref_home FROM guild_bids"),
    ("rooms", "SELECT DISTINCT host_registry FROM conversations"),
    ("delegations", "SELECT DISTINCT delegate_registry FROM xreg_revokes_owed"),
    ("agent cards", "SELECT card_data #>> '{federation_metadata,source_registry}' FROM agent_cards UNION "
                    "SELECT card_data #>> '{federation_metadata,origin_registry_name}' FROM agent_cards"),
)


class Answer(NamedTuple):
    about: str                  # where the value comes from: a peer's name, "licences", or one of STORED
    value: str
    before: Optional[str]
    now: Optional[str]


# ── the two ways of looking ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def before(db: AsyncSession, value: Optional[str]) -> Optional[str]:
    """The peer V0686 named for `value`: its contract_xframe._resolve_peer_name(licence_ok=True), kept here as it was."""
    if not value:
        return None
    v = value.strip()
    active_first = "ORDER BY CASE WHEN UPPER(COALESCE(status, '')) = 'ACTIVE' THEN 0 ELSE 1 END, name"
    row = (await db.execute(text(f"SELECT name, status FROM peer_registries WHERE LOWER(name) = LOWER(:v) {active_first} LIMIT 1"), {"v": v})).first()
    if row and str(row[1] or "").upper() == "ACTIVE":
        return row[0]
    peer = await peer_identity.peer_for_name(db, v)
    if peer is not None:
        return peer.name
    if row:
        return row[0]

    def forms(u: str) -> set:
        u = u.rstrip("/").lower()
        return {u} | {u[: -len(port)] for port in (":443", ":8443", ":8000", ":8100", ":8101") if u.endswith(port)}
    for name, base in (await db.execute(text(f"SELECT name, base_url FROM peer_registries WHERE base_url IS NOT NULL {active_first}"))).all():
        if forms(str(base)) & forms(v):
            return name
    row = (await db.execute(text(f"SELECT name FROM peer_registries WHERE LOWER(spiffe_id) = LOWER(:v) {active_first} LIMIT 1"), {"v": v})).first()
    if row:
        return row[0]
    m = re.match(r"^spiffe://([^/]+)/registry/([A-Za-z0-9._-]+)/?$", v, re.IGNORECASE)
    if m:
        row = (await db.execute(text(
            "SELECT name FROM peer_registries WHERE (LOWER(name) = LOWER(:c) OR LOWER(REPLACE(name, ' ', '-')) = LOWER(:c)) "
            f"AND LOWER(COALESCE(trust_domain, '')) = LOWER(:td) {active_first} LIMIT 1"), {"c": m.group(2), "td": m.group(1)})).first()
        if row:
            return row[0]
    licence = parse_frame_licence_identity(value)
    if licence:
        return await contract_xframe._resolve_frame_licence(db, value, licence.trust_domain)

    names = []
    # V0688 88-WA: "operator" is the first path step of the identity (spiffe://<td>/operator/<op>/...), never any "/operator/" inside a longer path
    m = re.match(r"^spiffe://[^/]+/operator/([A-Za-z0-9._-]+)(?:/|$)", v, re.IGNORECASE)
    if m:
        names.append(m.group(1))
    m = re.search(r"/service/registry-(.+)$", v)
    if m:
        names += [m.group(1).rsplit(":", 1)[-1], m.group(1)]
    m = re.search(r"https?://([A-Za-z0-9-]+)\.", v)
    if m:
        names.append(m.group(1))
    for name in names:
        row = (await db.execute(text(f"SELECT name FROM peer_registries WHERE LOWER(name) = LOWER(:c) {active_first} LIMIT 1"), {"c": name})).first()
        if row:
            return row[0]
    td = contract_xframe.service_svid_trust_domain(v)
    frames = await contract_xframe._active_frame_rows(db, td) if td else []
    return frames[0] if len(frames) == 1 else None


async def now(db: AsyncSession, value: Optional[str]) -> Optional[str]:
    return await contract_xframe._resolve_peer_name(db, value, licence_ok=True)


# ── the values ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def values_of(peer: Any) -> List[str]:
    """What names this peer: its name as written and as a slug, its addresses, and the identities a registry of its kind presents. Its kind and its
    trust domain are the row's, and what its own signed card says where the two differ."""
    card = peer.cached_registry_card if isinstance(peer.cached_registry_card, dict) else {}
    identity = card.get("identity") if isinstance(card.get("identity"), dict) else {}
    slug = "-".join(str(peer.name).lower().split())
    out = [peer.name, peer.name.lower(), peer.name.upper(), slug, identity.get("registry_name"), peer.spiffe_id]
    for address in (peer.base_url, identity.get("public_url")):
        host = urlsplit(str(address or "")).hostname
        if host:
            out += [address, f"https://{host}", f"https://{host}:8443"]
    frame = str(peer.peer_type or "").lower() in FRAME_TYPES or peer_identity.card_is_frame(card)
    for td in {str(t).strip().lower() for t in (peer.trust_domain, identity.get("trust_domain")) if t}:
        out += [f"spiffe://{td}/registry/{slug}", f"spiffe://{td}/service/registry-{slug}"]
        out += ([f"spiffe://{td}/service/registry", f"spiffe://{td}/service/registry-a", f"spiffe://{td}/service/{slug}-registry"] if frame
                else [f"spiffe://{td}/operator/{slug}/registry", f"spiffe://{td}/operator/{slug}/teg"])
    return list(dict.fromkeys(v for v in out if v))


def identities_of(licensee_did: str, licensee_type: Optional[str]) -> List[str]:
    worn = licence_identity(licensee_did, licensee_type or "operator")
    td = frame_licence_trust_domain(worn)
    return [worn, NESTED_FRAME_LICENCE_PREFIX + td] if td else [worn]


# ── the check ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _only_reading():
    """No other service is asked and nothing is logged while both ways are asked for the same value; and a name is looked up by the columns the rule
    reads, so that a column the new image adds to a table it has not migrated yet is never asked for."""
    from . import opa_shadow

    async def no_opa(policy_path, input_data, python_decision, label):
        return python_decision

    async def by_name(db, name):
        return peer_identity.peer_for_name_among(await peer_identity.peer_rows(db), name)
    kept = opa_shadow.shadow_check, peer_identity.peer_for_name, contract_xframe.logger.disabled
    opa_shadow.shadow_check, peer_identity.peer_for_name, contract_xframe.logger.disabled = no_opa, by_name, True
    try:
        yield
    finally:
        opa_shadow.shadow_check, peer_identity.peer_for_name, contract_xframe.logger.disabled = kept


async def compare(db: AsyncSession) -> Tuple[List[Answer], List[str]]:
    """Both answers for every value, and the active peers without a trust domain. The transaction is set read only first."""
    await db.execute(text("SET TRANSACTION READ ONLY"))
    peers = (await db.execute(text(PEERS))).all()
    asked = [(p.name, v) for p in peers for v in values_of(p)]
    asked += [("licences", v) for did, kind in (await db.execute(text(LICENCES))).all() for v in identities_of(did, kind)]
    for about, sql in STORED:
        asked += [(about, v) for (v,) in (await db.execute(text(sql))).all() if v]
    answers, seen = [], set()
    with _only_reading():
        for about, value in asked:
            if value not in seen:
                seen.add(value)
                answers.append(Answer(about, value, await before(db, value), await now(db, value)))
    nowhere = [p.name for p in peers if str(p.status or "").upper() == "ACTIVE" and not str(p.trust_domain or "").strip()]
    return answers, nowhere


def report(answers: List[Answer], nowhere: List[str]) -> int:
    for a in answers:
        print(f"{'same     ' if a.before == a.now else 'DIFFERENT'}  {a.about:<24}  {a.value:<96}  V0686: {a.before or '-':<20}  V0687: {a.now or '-'}")
    for name in nowhere:
        print(f"NO TRUST DOMAIN  the active peer {name} has none on record: its identity names nobody from V0687 on")
    different = sum(1 for a in answers if a.before != a.now)
    own = (os.environ.get("SPIRE_TRUST_DOMAIN") or "").strip() or "a registry without SPIRE_TRUST_DOMAIN"
    print(f"{own}: {len(answers)} values asked both ways, {different} answered differently, {len(nowhere)} active peers without a trust domain")
    if not answers:
        print("NOT MEASURED: this registry has no peer, no licence and no stored registry to ask about")
        return 2
    return 1 if different or nowhere else 0


async def main() -> int:
    from .database import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            answers, nowhere = await compare(db)
            await db.rollback()
    except Exception as e:  # noqa: BLE001 - whatever kept it from reading, the check did not happen
        print(f"NOT MEASURED: {type(e).__name__}: {str(e)[:300]}")
        return 2
    return report(answers, nowhere)


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    sys.exit(asyncio.run(main()))
