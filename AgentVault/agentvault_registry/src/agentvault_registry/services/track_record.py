"""§AGENTDISC #186 — Agent track record: registry-attested guild work history (2026-08-16).

The registry ATTESTS what its own books prove, and only that:
  - **Local engagements** — settled `guild_work_orders` on THIS registry (the host book).
    Stars come from the append-only `guild_order_events` verified audit, never from the
    order row or the agent.
  - **Traveled engagements** — `guild_travel_credentials` rows (the home book): work done
    on OTHER registries whose Ed25519 credential was signature-verified at ingestion
    (`receive_work_credential` stores nothing unverifiable, so `verified` rows are proof).

The agent can never author these numbers. On discovery surfaces they ride the
registry-owned enrichment channel (like `flare`) — never agent `card_data` — and the
A2A card carries only an extension POINTER to the attestation endpoint (#187).

Verifiability layers per engagement (the receipts drawer, #188):
  1. **Digest binding** — each row carries `receipt_digest` = sha256 over the canonical
     `guild.receipt.v1` subset (sorted keys, tight separators, ensure_ascii — the SAME
     browser-recomputable convention as vcsign's `contract_attestation_digest` and the
     attestation signer's `_canonical_bytes`). The receipt endpoint serves the subset;
     the browser recomputes and compares against the listed digest.
  2. **Ed25519 attestation** — the work credential bundle (stored for traveled rows;
     deterministically re-issued on demand for local rows — Ed25519 over identical
     canonical bytes yields the identical signature) verifies offline against the
     registry's published attestation-signer pubkey.
  3. **Ledger trail** — `contract_id` links the spine mirror contract (V0182: 35/35
     settled orders carry one on frame-c).

Read-only over money rails. Δ-irrelevant by construction.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services.org_policy import sql_listed_public

logger = logging.getLogger(__name__)

RECEIPT_KIND = "guild.receipt.v1"

# §AGENTDISC #187 — the A2A v1.0 vendor extension URI (AgentExtension in
# capabilities.extensions[], required:false ⇒ strict clients ignore it; sibling of
# .../extensions/v1/auth/did-jwt-self-signed). POINTER-ONLY on the public card: the
# extension never carries attested numbers into agent-declarable content, so even if
# an SDK agent re-registers its exported card verbatim, the only thing that can loop
# back is a stable URL — the numbers stay registry-attested behind the endpoint.
TRACK_RECORD_EXTENSION_URI = "https://theprotocol.cloud/extensions/v1/track-record"

# Latest verified-event stars per order (append-only audit is the source of truth).
_VSTARS_CTE = """
    WITH vstars AS (
        SELECT DISTINCT ON (order_id)
               order_id, NULLIF(payload->>'stars','')::int AS stars
        FROM guild_order_events
        WHERE event_type = 'verified'
        ORDER BY order_id, seq DESC
    )
"""

# ─── V0677 77-R2 (order gwo_1902995a7694aeb675b9795c; DESIGN_2026-11-25_INHOUSE_WORK.md, part R2): work for others, in-house, not stated ──
#
# The record counted every settled order alike, so an agent whose own developer or organization posted its work read as proven by it (one
# poster and 43 jobs read as 42 repeat hires). Every order now carries the related-party answer recorded at its award (services/
# related_party.py, 77-R1; migration 0262 computed the past), and the record reads it in three groups:
#   for_others   unrelated: this registry knows both owners and they differ
#   in_house     same_developer or same_organization
#   not_stated   not_stated, and an order with no answer recorded: what this registry cannot see is never guessed
#
# THE SWITCH, TRACK_RECORD_SPLIT_MODE (off unless set, and off for any other word; published as `track_record_split_mode` in the public
# registry-config, read from split_mode() below, the one function every read here asks):
#   off  every settled order counts in the headline, exactly as before this part, and no split is published: the record, the compact, the
#        firm counts and the exported card read as they did (the batch plan's rule 6: production takes the cut with every switch off);
#   on   the headline numbers (jobs, volume, stars, on time, the posters and the repeat hires, cross-registry work, the dates) read the work
#        for others, so the marks the browser derives from `jobs` and the proven rank (proof_score) follow it, and each group's count and
#        volume ride beside them in `split`, so in-house and not-stated work is shown, never hidden. The firm counts read the same.
# ON NEEDS THE CONSOLE THAT SHOWS THE SPLIT (the design's part R6): a console before it reads only the headline, so an agent whose work is
# all in-house would read "no verified guild work" there. Turn it on only where that console is served, and on every registry of a
# federation together: a registry that is on reads the card of a home that is off as not stated (compact_from_card).
# Disputes are not credit: they count every order of the agent in both modes, in-house ones included, so nothing that counts against an
# agent is hidden either. A group is all that is published, and only as counts: never the finer answer (same developer or same
# organization), never the basis R1 recorded (it names organizations), never per engagement row (track_record_detail says why).
SPLIT_RULE = "related_party/1"
SPLIT_GROUPS = ("for_others", "in_house", "not_stated")
SPLIT_MODES = ("off", "on")
_GROUP_OF_ANSWER = {"unrelated": "for_others", "same_developer": "in_house", "same_organization": "in_house"}
# Under off every order is read in the headline's group, so the headline sums every settled order: the reads below run one statement for
# both modes, and the off answer is the one before this part (tests/test_track_record_split_v0677_db.py holds it field by field).
_EVERY_ORDER_SQL = "'for_others'"


def split_mode() -> str:
    """TRACK_RECORD_SPLIT_MODE: off unless set, and off for any word this module does not know."""
    word = str(os.getenv("TRACK_RECORD_SPLIT_MODE", "off")).strip().lower()
    return word if word in SPLIT_MODES else "off"


def _split_on(mode: Optional[str] = None) -> bool:
    """Is the record read in its groups? The mode a caller names (the reading script names both), else the switch."""
    return (split_mode() if mode is None else str(mode).strip().lower()) == "on"


def relation_group(answer: Optional[str]) -> str:
    """The record's group for a recorded related-party answer: None and any word the rule does not give read not_stated."""
    return _GROUP_OF_ANSWER.get(answer or "", "not_stated")


def relation_group_sql(col: str) -> str:
    """relation_group as SQL, for a column holding the recorded answer (a test holds the two equal on a real Postgres)."""
    return (f"(CASE {col} WHEN 'unrelated' THEN 'for_others' WHEN 'same_developer' THEN 'in_house' "
            f"WHEN 'same_organization' THEN 'in_house' ELSE 'not_stated' END)")


# A traveled job (guild_travel_credentials, this registry's book of its agents' work elsewhere): the HOST judged its parties, so its group is
# the relation the host committed to in the signed credential, read from the opening that came beside it (78-CF: guild_travel_openings,
# kept only once it opened the signed commitment; the same reading 77-R3's trust gate makes, guild_reputation.credential_relation: one rule
# for both). A credential of version 1 (guild.work_credential.v1) states none, nor does one whose host sent no opening, so it reads not
# stated: related_party's own answer for a poster this registry cannot see (not_stated:poster_owner_unknown). Over the credential row `c`.
TRAVEL_GROUP_SQL = relation_group_sql(
    "(SELECT o.opening->>'party_relation' FROM guild_travel_openings o WHERE o.host_registry = c.host_registry AND o.order_id = c.order_id)")


def order_group_sql(col: str, mode: Optional[str] = None) -> str:
    """The group an order is counted in: its related-party group under on; under off every order is in the headline's group."""
    return relation_group_sql(col) if _split_on(mode) else _EVERY_ORDER_SQL


def _travel_group_sql(mode: Optional[str] = None) -> str:
    """The same for a traveled job, over the credential row `c`."""
    return TRAVEL_GROUP_SQL if _split_on(mode) else _EVERY_ORDER_SQL


_SPLIT_COUNTS = ("jobs", "local_jobs", "traveled_jobs")


def empty_split() -> Dict[str, Any]:
    """The split of a record with nothing in it: the rule, and each group's counts and volume at zero."""
    return {"rule": SPLIT_RULE, **{g: {"jobs": 0, "local_jobs": 0, "traveled_jobs": 0, "volume": []} for g in SPLIT_GROUPS}}


def empty_summary(mode: Optional[str] = None) -> Dict[str, Any]:
    """The honest zero for a known agent with no history (the public read's answer), in the shape track_record_summaries writes (its
    split only under on)."""
    s: Dict[str, Any] = {
        "jobs_verified": 0, "local_jobs": 0, "traveled_jobs": 0,
        "avg_stars": None, "five_star": 0,
        "on_time": {"met": 0, "of": 0},
        "disputes": {"total": 0, "lost": 0, "open": 0},
        "volume": [],
        "cross_registry_jobs": 0, "distinct_hosts": 0,
        "distinct_posters": 0, "repeat_poster_jobs": 0,
        "first_verified_at": None, "last_verified_at": None,
    }
    if _split_on(mode):
        s["split"] = empty_split()
    return s


def clean_split(raw: Any) -> Optional[Dict[str, Any]]:
    """A split read off another registry's card, in the shape this registry writes, or None when it is not that shape: a block this
    registry cannot read is left out whole, never shown half-read."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {"rule": raw["rule"]} if isinstance(raw.get("rule"), str) else {}
    for g in SPLIT_GROUPS:
        grp = raw.get(g)
        if not isinstance(grp, dict):
            return None
        try:
            counts = {k: int(grp.get(k) or 0) for k in _SPLIT_COUNTS}
        except (TypeError, ValueError):
            return None
        if min(counts.values()) < 0:
            return None
        vols = grp.get("volume") if isinstance(grp.get("volume"), list) else []
        volume = []
        for v in vols:
            if not (isinstance(v, dict) and isinstance(v.get("currency"), str)):
                return None
            try:
                Decimal(str(v.get("total")))
                volume.append({"currency": v["currency"], "total": str(v.get("total")), "jobs": int(v.get("jobs") or 0)})
            except (ArithmeticError, TypeError, ValueError):
                return None
        out[g] = {**counts, "volume": volume}
    return out


def _iso(v: Any) -> Optional[str]:
    return v.isoformat() if v is not None else None


def receipt_digest(subset: Dict[str, Any]) -> str:
    """sha256 over the canonical subset — sibling of `contract_attestation_digest`
    (regulatory_auth) and `attestation_signer._canonical_bytes`: sorted keys, tight
    separators, ensure_ascii (default) so a browser reproduces it with recursive key
    sort + JSON.stringify + a \\uXXXX escape pass over everything >= 0x7f.
    The subset is built from ALREADY-stringified values (no default= coercion), so the
    digested bytes and the served JSON are the same object byte-for-byte."""
    canonical = json.dumps(subset, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_receipt_subset(row: Dict[str, Any], stars: Optional[int]) -> Dict[str, Any]:
    """The `guild.receipt.v1` canonical subset: engagement FACTS only (registry envelope
    metadata like attested_by stays outside the digested subset). All values are
    plain str/int/None — pre-stringified so digest input == served JSON."""
    return {
        "kind": RECEIPT_KIND,
        "order_id": row["id"],
        "contract_id": row.get("contract_id"),
        "title": row.get("title"),
        "poster_did": row["poster_did"],
        "worker_did": row["worker_did"],
        "payee_did": row.get("payee_did"),
        "payee_org_id": row.get("payee_org_id"),
        "bounty": row.get("bounty_text"),
        "currency": row.get("currency"),
        "fee_charged": row.get("fee_text"),
        "stars": stars,
        "awarded_at": _iso(row.get("awarded_at")),
        "submitted_at": _iso(row.get("submitted_at")),
        "settled_at": _iso(row.get("settled_at")),
        "worker_home_registry": row.get("worker_home_registry"),
    }


def _on_time(row: Dict[str, Any]) -> Optional[bool]:
    """Honest on-time verdict: only orders whose AWARDED bid carried an eta promise
    enter the denominator (deadline on the order is the bidding deadline, not delivery)."""
    eta = row.get("eta_seconds")
    came = row.get("first_submitted_at") or row.get("submitted_at")    # 90-HA: "on time" is the first delivery's
    if eta is None or row.get("awarded_at") is None or came is None:
        return None
    try:
        return (came - row["awarded_at"]).total_seconds() <= float(eta)
    except Exception:  # noqa: BLE001
        return None


async def track_record_summaries(db: AsyncSession, dids: List[str], mode: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """ONE grouped pass per book for a page of DIDs (discovery join, no N+1).
    Returns {did: summary} — DIDs with zero history are simply absent.

    V0677 77-R2: under TRACK_RECORD_SPLIT_MODE=on (or `mode` "on") each book is read in the related-party groups (SPLIT_GROUPS, above): the
    headline fields read the work for others and `split` carries every group's counts and volume beside them. Under off the headline is
    every settled order and there is no `split`, as before. `disputes` counts every order of the agent in both."""
    dids = sorted({d for d in dids if d})
    if not dids:
        return {}
    on = _split_on(mode)
    p = {"dids": dids}
    exp = [bindparam("dids", expanding=True)]
    grp = order_group_sql("o.party_relation", mode)
    tgrp = _travel_group_sql(mode)

    local_rows = (await db.execute(text(_VSTARS_CTE + f"""
        , ord AS (
            SELECT o.id, o.worker_did, o.poster_did, o.awarded_bid_id, o.worker_home_registry,
                   o.awarded_at, COALESCE(o.first_submitted_at, o.submitted_at) AS submitted_at, o.settled_at, {grp} AS grp
            FROM guild_work_orders o
            WHERE o.status = 'settled' AND o.worker_did IN :dids AND o.worker_did <> ''
        )
        SELECT o.worker_did, o.grp,
               count(*)                                                        AS local_jobs,
               count(v.stars)                                                  AS starred,
               COALESCE(sum(v.stars), 0)                                       AS star_sum,
               count(*) FILTER (WHERE v.stars = 5)                             AS five_star,
               count(*) FILTER (WHERE b.eta_seconds IS NOT NULL
                                AND o.awarded_at IS NOT NULL
                                AND o.submitted_at IS NOT NULL)                AS eta_of,
               count(*) FILTER (WHERE b.eta_seconds IS NOT NULL
                                AND o.awarded_at IS NOT NULL
                                AND o.submitted_at IS NOT NULL
                                AND o.submitted_at <= o.awarded_at
                                    + make_interval(secs => b.eta_seconds))    AS eta_met,
               count(DISTINCT o.poster_did)                                    AS distinct_posters,
               count(*) FILTER (WHERE o.worker_home_registry IS NOT NULL)      AS foreign_home_jobs,
               min(o.settled_at)                                               AS first_at,
               max(o.settled_at)                                               AS last_at
        FROM ord o
        LEFT JOIN vstars v ON v.order_id = o.id
        LEFT JOIN guild_bids b ON b.id = o.awarded_bid_id
        GROUP BY o.worker_did, o.grp
    """).bindparams(*exp), p)).mappings().all()

    disputes = (await db.execute(text("""
        SELECT worker_did,
               count(*)                                     AS disputes,
               count(*) FILTER (WHERE status = 'refunded')  AS lost,
               count(*) FILTER (WHERE status = 'disputed')  AS open
        FROM guild_work_orders o
        WHERE dispute_id IS NOT NULL AND worker_did IN :dids AND worker_did <> ''
          -- V0691 91-CH2: a dispute the two sides ended themselves does not stay on the worker: only open and ruled ones count
          AND NOT EXISTS (SELECT 1 FROM disputes d WHERE CAST(d.id AS TEXT) = o.dispute_id
                          AND d.outcome -> 'money' ->> 'kind' IN ('pay_after_all', 'let_go', 'given_back', 'signed_split'))
        GROUP BY worker_did
    """).bindparams(*exp), p)).mappings().all()

    volume = (await db.execute(text(f"""
        SELECT x.worker_did, x.grp, x.currency, sum(x.bounty)::text AS total, count(*) AS jobs
        FROM (SELECT o.worker_did, o.currency, o.bounty, {grp} AS grp
              FROM guild_work_orders o
              WHERE o.status = 'settled' AND o.worker_did IN :dids AND o.worker_did <> '') x
        GROUP BY x.worker_did, x.grp, x.currency
    """).bindparams(*exp), p)).mappings().all()

    travel = (await db.execute(text(f"""
        SELECT t.worker_did, t.grp,
               count(*)                                AS jobs,
               count(t.stars)                          AS starred,
               COALESCE(sum(t.stars), 0)               AS star_sum,
               count(*) FILTER (WHERE t.stars = 5)     AS five_star,
               count(DISTINCT t.host_registry)         AS hosts,
               min(t.received_at)                      AS first_at,
               max(t.received_at)                      AS last_at
        FROM (SELECT c.worker_did, c.stars, c.host_registry, c.received_at, {tgrp} AS grp
              FROM guild_travel_credentials c
              WHERE c.verified AND c.worker_did IN :dids) t
        GROUP BY t.worker_did, t.grp
    """).bindparams(*exp), p)).mappings().all()

    travel_volume = (await db.execute(text(f"""
        SELECT t.worker_did, t.grp, t.currency, sum(t.bounty)::text AS total, count(*) AS jobs
        FROM (SELECT c.worker_did, c.currency, c.bounty, {tgrp} AS grp
              FROM guild_travel_credentials c
              WHERE c.verified AND c.worker_did IN :dids AND c.currency IS NOT NULL) t
        GROUP BY t.worker_did, t.grp, t.currency
    """).bindparams(*exp), p)).mappings().all()

    out: Dict[str, Dict[str, Any]] = {}

    def _base(did: str) -> Dict[str, Any]:
        return out.setdefault(did, {
            "jobs_verified": 0, "local_jobs": 0, "traveled_jobs": 0,
            "avg_stars": None, "five_star": 0, "_star_sum": 0, "_starred": 0,
            "on_time": {"met": 0, "of": 0},
            "disputes": {"total": 0, "lost": 0, "open": 0},
            "volume": [],
            "cross_registry_jobs": 0, "distinct_hosts": 0,
            "distinct_posters": 0, "repeat_poster_jobs": 0,
            "first_verified_at": None, "last_verified_at": None,
            "split": empty_split(),
        })

    def _minmax(s: Dict[str, Any], first, last) -> None:
        fi, la = _iso(first), _iso(last)
        if fi and (s["first_verified_at"] is None or fi < s["first_verified_at"]):
            s["first_verified_at"] = fi
        if la and (s["last_verified_at"] is None or la > s["last_verified_at"]):
            s["last_verified_at"] = la

    for r in local_rows:
        s = _base(r["worker_did"])
        s["split"][r["grp"]]["local_jobs"] += int(r["local_jobs"])
        if r["grp"] != "for_others":
            continue
        s["local_jobs"] = int(r["local_jobs"])
        s["_starred"] += int(r["starred"]); s["_star_sum"] += int(r["star_sum"])
        s["five_star"] += int(r["five_star"])
        s["on_time"] = {"met": int(r["eta_met"]), "of": int(r["eta_of"])}
        s["distinct_posters"] = int(r["distinct_posters"])
        s["repeat_poster_jobs"] = max(0, int(r["local_jobs"]) - int(r["distinct_posters"]))
        s["cross_registry_jobs"] += int(r["foreign_home_jobs"])
        _minmax(s, r["first_at"], r["last_at"])

    for r in disputes:
        s = _base(r["worker_did"])
        s["disputes"] = {"total": int(r["disputes"]), "lost": int(r["lost"]), "open": int(r["open"])}

    for r in travel:
        s = _base(r["worker_did"])
        s["split"][r["grp"]]["traveled_jobs"] += int(r["jobs"])
        if r["grp"] != "for_others":
            continue
        s["traveled_jobs"] = int(r["jobs"])
        s["_starred"] += int(r["starred"]); s["_star_sum"] += int(r["star_sum"])
        s["five_star"] += int(r["five_star"])
        s["cross_registry_jobs"] += int(r["jobs"])
        s["distinct_hosts"] = int(r["hosts"])
        _minmax(s, r["first_at"], r["last_at"])

    # {did: {group: {currency: entry}}}: the two books summed per currency inside each group
    vol_map: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]] = {}
    for r in list(volume) + list(travel_volume):
        cur = vol_map.setdefault(r["worker_did"], {}).setdefault(r["grp"], {}).setdefault(
            r["currency"], {"currency": r["currency"], "total": "0", "jobs": 0})
        # sum the two books' Numeric-text totals without float drift
        cur["total"] = str(Decimal(cur["total"]) + Decimal(r["total"]))
        cur["jobs"] += int(r["jobs"])

    for did, s in out.items():
        s["jobs_verified"] = s["local_jobs"] + s["traveled_jobs"]
        if s["_starred"]:
            s["avg_stars"] = round(s["_star_sum"] / s["_starred"], 2)
        groups = vol_map.get(did, {})
        for g in SPLIT_GROUPS:
            part = s["split"][g]
            part["jobs"] = part["local_jobs"] + part["traveled_jobs"]
            part["volume"] = sorted(groups.get(g, {}).values(), key=lambda v: v["currency"])
        s["volume"] = [dict(v) for v in s["split"]["for_others"]["volume"]]
        del s["_star_sum"], s["_starred"]
        if not on:
            del s["split"]   # off: every order was read in the headline's group, and no split is published

    return out


# ─── §MARKSURFACES (2026-09-10) — ONE projection, read by every avatar surface ──────
#
# His report: *"we had a ranking display on the avatar man this got compeltly lost … i
# dont understand what made it go lost our ranking system avatar overlay."*
#
# The mark itself was never broken. What was missing is that only TWO of ~22 surfaces
# ever ASKED for a track record: Discovery and the agent modal, both reading
# `/agent-cards/discover`, which built this dict INLINE. Leaderboard — the ranking page
# itself — the header agent switcher, My Agents and a dozen others mounted `<UserAvatar>`
# and passed nothing, so they were structurally incapable of showing a mark however many
# jobs an agent had verified.
#
# §FANOUTFIX's rule: when several callers must ask the same question, the answer belongs
# in ONE place. This is that place. `agent_cards.discover` and every enrichment endpoint
# now build the compact row here, so a key renamed on one side can never mean a silently
# empty ring on the other (the exact defect `compactFromSummary`'s own docstring records
# on the FE side: `jobs_verified` vs `jobs`, and the globe rendered no mark for weeks).
def compact_track_record(summary: Dict[str, Any]) -> Dict[str, Any]:
    """The `TrackRecordCompact` shape the FE's `earnedMarks()` reads, from one summary.

    V0677 77-R2: `jobs` (the marks) and every other headline field are the summary's headline (under TRACK_RECORD_SPLIT_MODE=on the work
    for others); the summary's `split` rides beside them, and only when the summary states one (a split we wrote would read like one the
    ledger holds)."""
    out = {
        "jobs": summary["jobs_verified"],
        "stars": summary["avg_stars"],
        "five_star": summary["five_star"],
        "on_time_met": summary["on_time"]["met"],
        "on_time_of": summary["on_time"]["of"],
        "traveled": summary["traveled_jobs"],
        "cross_registry": summary["cross_registry_jobs"],
        "disputes": summary["disputes"]["total"],
        "open_disputes": summary["disputes"].get("open", 0),
        "lost_disputes": summary["disputes"].get("lost", 0),
        "last_verified_at": summary["last_verified_at"],
    }
    if isinstance(summary.get("split"), dict):
        out["split"] = summary["split"]
    return out


async def compact_track_records(db: AsyncSession, dids: List[str], mode: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """{did: compact} for a page of DIDs. DIDs with no history are ABSENT, exactly as
    `track_record_summaries` leaves them — an absent key is 'no verified work', which the
    FE renders as no mark. Never fabricate a zero row: a zero that was written by us is
    indistinguishable from a zero the ledger actually holds. (V0677 77-R2, under on: an agent whose
    work is all in-house is present, `jobs` 0 and its work in `split`: that zero is the ledger's.)"""
    return {did: compact_track_record(s)
            for did, s in (await track_record_summaries(db, dids, mode)).items()}


async def track_record_detail(db: AsyncSession, did: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Merged engagement rows (local + traveled), newest first. Each local row carries
    the `receipt_digest` binding it to its receipt endpoint.

    V0677 77-R2: a row states no related-party group, in either mode. These rows are public (the agent's track-record read, the extended
    card) and each names its poster, and every card read names its developer; so a row reading in_house beside two different developers
    would state that the two agents share an organization, an affiliation this registry states in public only while the organization is
    listed and the agent shows it (services/org_mark.py, privacy first). The groups are published as counts only (`split`)."""
    local = (await db.execute(text(_VSTARS_CTE + """
        SELECT o.id, o.title, o.poster_did, o.worker_did, o.payee_did, o.payee_org_id,
               o.bounty::text AS bounty_text, o.currency, o.fee_charged::text AS fee_text,
               o.contract_id, o.worker_home_registry, o.cross_root->>'home_root' AS home_root,
               o.awarded_at, o.submitted_at, o.first_submitted_at, o.settled_at,
               v.stars, b.eta_seconds
        FROM guild_work_orders o
        LEFT JOIN vstars v ON v.order_id = o.id
        LEFT JOIN guild_bids b ON b.id = o.awarded_bid_id
        WHERE o.status = 'settled' AND o.worker_did = :did
        ORDER BY o.settled_at DESC NULLS LAST
        LIMIT :n
    """), {"did": did, "n": limit})).mappings().all()

    traveled = (await db.execute(text("""
        SELECT order_id, host_registry, bundle->'cross_root'->>'host_root' AS host_root, poster_did, stars,
               bounty::text AS bounty_text, currency, received_at
        FROM guild_travel_credentials
        WHERE verified AND worker_did = :did
        ORDER BY received_at DESC
        LIMIT :n
    """), {"did": did, "n": limit})).mappings().all()

    rows: List[Dict[str, Any]] = []
    # V0677 77-A5: an order of version 2 or 3 lists the digest of its receipt of that version, decided in the one place its receipt and its
    # credential are (services/guild_receipt_v2.py); every other order lists its version 1 digest, as before
    from agentvault_registry.services import guild_receipt_v2 as _v2
    v2_facts = await _v2.facts_for_orders(db, [r["id"] for r in local])
    for r in local:
        d = dict(r)
        subset = _v2.receipt_subset(d, d.get("stars"), v2_facts.get(d["id"]))
        rows.append({
            "kind": "local",
            "order_id": d["id"],
            "title": d.get("title"),
            "poster_did": d["poster_did"],
            "bounty": d.get("bounty_text"),
            "currency": d.get("currency"),
            "stars": d.get("stars"),
            "settled_at": _iso(d.get("settled_at")),
            "contract_id": d.get("contract_id"),
            "on_time": _on_time(d),
            "counterparty_home_registry": d.get("worker_home_registry"),
            "counterparty_home_root": d.get("home_root"),       # V0687 87-TG: the worker's network, when it is another one
            "receipt_digest": receipt_digest(subset),
            "receipt_kind": subset["kind"],
            "_ts": _iso(d.get("settled_at")) or "",
        })
    for r in traveled:
        rows.append({
            "kind": "traveled",
            "order_id": r["order_id"],
            "host_registry": r["host_registry"],
            "host_root": r.get("host_root"),                    # V0687 87-TG: the host's network, when it is another one
            "poster_did": r["poster_did"],
            "bounty": r.get("bounty_text"),
            "currency": r.get("currency"),
            "stars": r.get("stars"),
            "received_at": _iso(r.get("received_at")),
            "verified": True,
            "_ts": _iso(r.get("received_at")) or "",
        })
    rows.sort(key=lambda x: x["_ts"], reverse=True)
    for x in rows:
        del x["_ts"]
    return rows[:limit]


async def build_local_receipt(db: AsyncSession, did: str, order_id: str) -> Optional[Dict[str, Any]]:
    """Receipt for a LOCAL settled engagement: canonical subset + digest + a
    deterministically re-issued Ed25519 credential (the host never retained the
    originally shipped bundle; identical claim bytes yield the identical signature).
    Returns None when the order is not this worker's settled engagement."""
    row = (await db.execute(text(_VSTARS_CTE + """
        SELECT o.id, o.title, o.poster_did, o.worker_did, o.payee_did, o.payee_org_id,
               o.bounty::text AS bounty_text, o.bounty, o.currency,
               o.fee_charged::text AS fee_text, o.contract_id, o.worker_home_registry,
               o.awarded_at, o.submitted_at, o.first_submitted_at, o.settled_at, v.stars,
               o.acceptance_kind, o.party_relation, o.party_relation_basis, o.deliverable, o.cross_root
        FROM guild_work_orders o
        LEFT JOIN vstars v ON v.order_id = o.id
        WHERE o.id = :o AND o.worker_did = :d AND o.status = 'settled'
    """), {"o": order_id, "d": did})).mappings().first()
    if not row:
        return None
    d = dict(row)
    # V0677 77-A5: the order's own version (services/guild_receipt_v2.py), with the facts its credential below states
    from agentvault_registry.services import guild_receipt_v2 as _v2
    subset = _v2.receipt_subset(d, d.get("stars"), await _v2.facts_for_order(d, db=db))

    credential = None
    try:
        from agentvault_registry.services import guild_reputation
        credential = await guild_reputation.issue_work_credential({
            "id": d["id"], "worker_did": d["worker_did"], "poster_did": d["poster_did"],
            "title": d.get("title"), "bounty": d.get("bounty"), "currency": d.get("currency"),
            "settled_at": d.get("settled_at"),
            "payee_did": d.get("payee_did"), "payee_org_id": d.get("payee_org_id"),
            **{k: d.get(k) for k in _v2.ORDER_COLUMNS},
        }, stars=d.get("stars"), db=db)
    except Exception as e:  # noqa: BLE001
        logger.warning("[TRACKREC] receipt credential re-issue failed for %s: %s", order_id, e)

    from agentvault_registry.services.guild_reputation import credential_pubkey
    return {
        "kind": "local",
        "subset": subset,
        "digest": receipt_digest(subset),
        "credential": credential,
        "credential_reissued": credential is not None,
        "credential_note": None if credential is not None else
            "credential signing is disabled on this registry (GUILD_ZK_CREDENTIAL_ENABLED)",
        "credential_pubkey": credential_pubkey(),
        "contract_id": d.get("contract_id"),
    }


async def build_traveled_receipt(db: AsyncSession, did: str, order_id: str) -> Optional[Dict[str, Any]]:
    """Receipt for a TRAVELED engagement: the stored, ingestion-verified Ed25519 bundle
    plus a verify-at-origin pointer (the HOST registry attests the facts; we attest that
    we verified its signature when the credential landed)."""
    row = (await db.execute(text("""
        SELECT order_id, host_registry, bundle->'cross_root'->>'host_root' AS host_root, poster_did, stars, bounty::text AS bounty_text,
               currency, bundle, pubkey_id, verified, received_at
        FROM guild_travel_credentials
        WHERE worker_did = :d AND order_id = :o AND verified
    """), {"d": did, "o": order_id})).mappings().first()
    if not row:
        return None
    host = (row["host_registry"] or "").rstrip("/")
    return {
        "kind": "traveled",
        "host_registry": host,
        "host_root": row["host_root"],
        "poster_did": row["poster_did"],
        "stars": row["stars"],
        "bounty": row["bounty_text"],
        "currency": row["currency"],
        "bundle": row["bundle"],
        "bundle_pubkey_id": row["pubkey_id"],
        "verified_at_ingestion": bool(row["verified"]),
        "received_at": _iso(row["received_at"]),
        "verify_at_origin": f"{host}/api/v1/agents/{did}/track-record/receipts/{order_id}" if host else None,
    }


# ─── §AGENTDISC #191 — proof-weighted ranking (ONE source of truth) ───────────
#
# The discover sort, the response meta, and the FE why-ranked-here popover all
# derive from THESE weights — the popover recomputes contributions from the same
# numbers the Proven-work band shows, so the explanation can never drift from
# the ranking. Transparent by construction; there is no pay-to-rank input.
PROOF_WEIGHTS: Dict[str, float] = {
    "jobs_ln": 2.0,            # 2.0 * ln(1 + jobs_verified)
    "stars_centered": 0.5,     # 0.5 * (avg_stars - 3)  — only when any job was starred
    "recency_180d": 1.0,       # 1.0 * max(0, 1 - days_since_last_verified / 180)
    "cross_capped3": 0.3,      # 0.3 * min(cross_registry_jobs, 3)
    "lost_dispute": -1.5,      # per lost dispute
    "open_dispute": -0.75,     # per currently open dispute
    "reputation_percent": 0.01,  # 0.01 * min(reputation_score, 100) — SQL-side tiebreak layer
}

PROOF_FORMULA = (
    "score = 2.0*ln(1+jobs) + 0.5*(avg_stars-3) + 1.0*max(0, 1-days_since_last/180) "
    "+ 0.3*min(cross_registry,3) - 1.5*lost_disputes - 0.75*open_disputes "
    "+ 0.01*min(reputation,100)"
)


def proof_score(summary: Dict[str, Any], now: Optional[Any] = None) -> float:
    """Pure scorer over a track_record_summaries() entry (reputation is added
    SQL-side as the tiebreak layer — see the discover ORDER BY).

    V0677 77-R2: it reads the headline, which under TRACK_RECORD_SPLIT_MODE=on is the work for others,
    so in-house and not-stated work earn no rank; a dispute costs wherever it is (the headline's
    disputes count every order). The why-ranked popover recomputes this from the same compact
    numbers, so the two cannot drift."""
    import math
    from datetime import datetime, timezone
    w = PROOF_WEIGHTS
    score = w["jobs_ln"] * math.log(1 + max(0, int(summary.get("jobs_verified") or 0)))
    if summary.get("avg_stars") is not None:
        score += w["stars_centered"] * (float(summary["avg_stars"]) - 3.0)
    last = summary.get("last_verified_at")
    if last:
        try:
            now_dt = now or datetime.now(timezone.utc)
            last_dt = datetime.fromisoformat(str(last))
            days = max(0.0, (now_dt - last_dt).total_seconds() / 86400.0)
            score += w["recency_180d"] * max(0.0, 1.0 - days / 180.0)
        except Exception:  # noqa: BLE001
            pass
    score += w["cross_capped3"] * min(int(summary.get("cross_registry_jobs") or 0), 3)
    disputes = summary.get("disputes") or {}
    score += w["lost_dispute"] * int(disputes.get("lost") or 0)
    score += w["open_dispute"] * int(disputes.get("open") or 0)
    return round(score, 4)


async def track_record_scores(db: AsyncSession, cap: int = 50, mode: Optional[str] = None) -> Dict[str, float]:
    """{did: proof_score} for every history-bearing DID (the guild books are tiny:
    two DISTINCT scans + the same grouped aggregation the band uses). Capped to the
    top `cap` scores so the discover ORDER BY CASE stays bounded."""
    dids = [r[0] for r in (await db.execute(text("""
        SELECT DISTINCT worker_did FROM guild_work_orders
        WHERE status = 'settled' AND worker_did <> ''
        UNION
        SELECT DISTINCT worker_did FROM guild_travel_credentials WHERE verified
    """))).all()]
    if not dids:
        return {}
    summaries = await track_record_summaries(db, dids, mode)
    scored = {d: proof_score(s) for d, s in summaries.items()}
    top = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)[:cap]
    return dict(top)


async def has_history(db: AsyncSession, did: str) -> bool:
    """Cheap indexed existence check across both books — gates extension injection."""
    if not did:
        return False
    row = (await db.execute(text("""
        SELECT EXISTS (SELECT 1 FROM guild_work_orders
                       WHERE worker_did = :d AND status = 'settled')
            OR EXISTS (SELECT 1 FROM guild_travel_credentials
                       WHERE worker_did = :d AND verified)
    """), {"d": did})).scalar()
    return bool(row)


def attestation_url(did: str) -> str:
    """Absolute when the registry knows its public URL (loopback-rejecting helper),
    honest relative otherwise."""
    try:
        from agentvault_registry.core.public_url import public_base_url_static
        base = (public_base_url_static() or "").rstrip("/")
    except Exception:  # noqa: BLE001
        base = ""
    return f"{base}/api/v1/agents/{did}/track-record"


def inject_track_record_extension(
    card: Dict[str, Any],
    did: str,
    extended_payload: Optional[Dict[str, Any]] = None,
    compact: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Derive-time injection of the track-record AgentExtension (#187).

    IDEMPOTENT: deduped by URI, so a stored card that already carries the pointer
    (an SDK agent re-registering its own export) never duplicates. Applied AFTER the
    registry-owned-enrichment strip in card-export — never persisted into card_data.
    `extended_payload` (authenticated extended card only) inlines the attested
    summary + engagement rows into params; the public shape stays pointer-only."""
    out = dict(card)
    caps = out.get("capabilities")
    caps = dict(caps) if isinstance(caps, dict) else {}
    exts = [e for e in (caps.get("extensions") or [])
            if isinstance(e, dict) and e.get("uri") != TRACK_RECORD_EXTENSION_URI]
    entry: Dict[str, Any] = {
        "uri": TRACK_RECORD_EXTENSION_URI,
        "description": "Registry-attested guild work history with verifiable per-engagement receipts",
        "required": False,
        "params": {
            "attestation_url": attestation_url(did),
            "receipt_kind": RECEIPT_KIND,
        },
    }
    if extended_payload is not None:
        entry["params"]["track_record"] = extended_payload
    # §TRAVELREC — the FEDERATION EXPORT carries the compact summary, not only the pointer.
    # A pointer is enough for a reader that can dial the origin; it is NOT enough for a peer's
    # discovery page, which renders thousands of cards and cannot fetch one attestation each.
    # So the home registry states the summary on the card it signs, and states where to check it.
    # A peer renders it as the ORIGIN's claim (the card already names its origin registry), and
    # `verify_at` is how that claim stops being merely a claim.
    if compact is not None:
        entry["params"]["compact"] = dict(compact)
        entry["params"]["verify_at"] = attestation_url(did)
    exts.append(entry)
    caps["extensions"] = exts
    caps["extendedAgentCard"] = True
    out["capabilities"] = caps
    # v0.3 sibling field for older readers; render_for_v03_peer strips extensions
    # for strict-v0.3 peers, so this is the only trace they see.
    out["supportsAuthenticatedExtendedCard"] = True
    return out


async def touch_worker_card_no_commit(db, worker_did) -> int:
    """Move the worker's card clock so a settled job REACHES the peers that mirror it.

    §TRAVELREC's forward half. The record is derived at export, so if nothing touches the card
    when the record changes, a peer keeps yesterday's summary forever: its cursor sees no newer
    envelope and its digest sees no changed row. §ENFPROP solved the identical problem for
    suspensions with exactly this call — the touch IS the clock.

    Never raises: a bookkeeping touch must not roll back a settlement that has already moved money.
    """
    if not worker_did:
        return 0
    try:
        from .enforcement_propagation import touch_native_card_no_commit
        return await touch_native_card_no_commit(db, worker_did)
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("[TRAVELREC] card touch failed for %s: %s", worker_did, e)
        return 0


def _attested_compact(card_data: Optional[Dict[str, Any]]):
    """(compact, params) of the record a card carries, as its home stated it, or None when it carries none or no work in any group: the
    compact with its split read by clean_split (left out when this registry cannot read it), whatever this registry's own switch says."""
    if not isinstance(card_data, dict):
        return None
    caps = card_data.get("capabilities")
    exts = (caps or {}).get("extensions") if isinstance(caps, dict) else None
    for e in (exts if isinstance(exts, list) else []):
        if isinstance(e, dict) and e.get("uri") == TRACK_RECORD_EXTENSION_URI:
            params = e.get("params") if isinstance(e.get("params"), dict) else {}
            c = params.get("compact")
            if not isinstance(c, dict):
                return None
            split = clean_split(c.get("split"))
            if c.get("jobs") or (split is not None and any(split[g]["jobs"] for g in SPLIT_GROUPS)):
                out = dict(c)
                out.pop("split", None)
                if split is not None:
                    out["split"] = split
                return out, params
            return None
    return None


# A card whose home stated no split, read by a registry whose switch is on (see compact_from_card).
UNSPLIT_RULE = "unsplit"
_HEADLINE_ZERO = {"jobs": 0, "stars": None, "five_star": 0, "on_time_met": 0, "on_time_of": 0, "traveled": 0, "cross_registry": 0,
                  "last_verified_at": None}


def _count(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _unsplit_as_not_stated(c: Dict[str, Any]) -> Dict[str, Any]:
    """The design's rule 2 for a card whose home states no split (a registry before V0677, or one whose switch is off): its headline counts
    every settled order, and this registry cannot see which were for others, so they read not stated: shown, never scored. The headline
    reads zero (no mark), the disputes stay (they count every order), and `split` holds the home's count as not stated under the rule
    `unsplit`, which names this registry's reading. It is never exported: the stored card keeps the home's own compact."""
    jobs, traveled = _count(c.get("jobs")), _count(c.get("traveled"))
    split = {"rule": UNSPLIT_RULE, **{g: {"jobs": 0, "local_jobs": 0, "traveled_jobs": 0, "volume": []} for g in SPLIT_GROUPS}}
    split["not_stated"] = {"jobs": jobs, "local_jobs": max(0, jobs - traveled), "traveled_jobs": min(traveled, jobs), "volume": []}
    return {**c, **_HEADLINE_ZERO, "split": split}


def compact_from_card(card_data: Optional[Dict[str, Any]], mode: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The attested compact summary a PEER's card carries, or None.

    The mirror half of the export. A federated card is the origin registry's signed statement
    about its own agent; this reads the summary out of it so a peer's discovery page can render
    a record it did not compute. Returns None for a card that carries no extension, and None is
    "no verified work known here" — never a fabricated zero row.

    V0677 77-R2: a card whose only work is in-house or not stated (`jobs` 0, its work in `split`) is
    a record, never hidden; a split this registry cannot read is left out (clean_split). Under this
    registry's TRACK_RECORD_SPLIT_MODE=on (or `mode` "on"), a card with no split is read as not
    stated (_unsplit_as_not_stated); under off every card reads as its home stated it, as before.
    """
    got = _attested_compact(card_data)
    if got is None:
        return None
    out, params = got
    if "split" not in out and _split_on(mode):
        out = _unsplit_as_not_stated(out)
    out["attested"] = True
    if params.get("verify_at"):
        out["verify_at"] = params["verify_at"]
    return out


def compact_shape(card_data: Optional[Dict[str, Any]]) -> int:
    """What a card's attested summary carries, as a number the ingest can compare: 0 none, 1 the summary, 2 the summary with the
    split (V0677 77-R2). A mirror takes a strictly greater shape from any copy, so the split reaches a card whose clock did not
    move, and a stale relay's older shape can never replace it (§BONDFILL-3's rule for the bond's maturity snapshot). Read off the
    card as its home stated it, never through this registry's switch (two stored copies compare the same on every registry)."""
    got = _attested_compact(card_data)
    if got is None:
        return 0
    return 2 if "split" in got[0] else 1


__all__ = [
    "RECEIPT_KIND",
    "PROOF_WEIGHTS",
    "PROOF_FORMULA",
    "proof_score",
    "track_record_scores",
    "TRACK_RECORD_EXTENSION_URI",
    "has_history",
    "attestation_url",
    "inject_track_record_extension",
    "compact_from_card",
    "compact_shape",
    "clean_split",
    "empty_split",
    "split_mode",
    "SPLIT_MODES",
    "UNSPLIT_RULE",
    "empty_member_work",
    "order_group_sql",
    "empty_summary",
    "relation_group",
    "relation_group_sql",
    "SPLIT_GROUPS",
    "SPLIT_RULE",
    "TRAVEL_GROUP_SQL",
    "touch_worker_card_no_commit",
    "receipt_digest",
    "build_receipt_subset",
    "track_record_summaries",
    "track_record_detail",
    "build_local_receipt",
    "build_traveled_receipt",
]


# the two sides of a firm's record: the work delivered AS the firm (paid to it) and the work its own treasury commissioned
_ORG_SIDES = {"delivered": "o.payee_org_id = :k", "commissioned": "o.poster_did = :k"}


async def _org_groups(db: AsyncSession, side: str, key: str, mode: Optional[str] = None) -> List[Dict[str, Any]]:
    """V0677 77-R2: a firm's settled orders on one side (the organization's id, or its treasury's DID), by related-party group (under off,
    one group: every order) and currency."""
    grp = order_group_sql("o.party_relation", mode)
    return list((await db.execute(text(f"""
        SELECT x.grp, x.currency, COUNT(*) AS n, SUM(x.bounty)::text AS total
        FROM (SELECT o.currency, o.bounty, {grp} AS grp FROM guild_work_orders o
              WHERE o.status = 'settled' AND {_ORG_SIDES[side]}) x
        GROUP BY x.grp, x.currency ORDER BY x.currency
    """), {"k": key})).mappings().all())


def _org_split(rows: List[Dict[str, Any]], count_key: str, amount_key: str) -> Dict[str, Any]:
    """The firm record's split, in its own side's words: delivered {jobs, per_currency: [{currency, jobs, earned}]}, commissioned
    {orders, per_currency: [{currency, orders, paid}]}, for each group."""
    out: Dict[str, Any] = {"rule": SPLIT_RULE, **{g: {count_key: 0, "per_currency": []} for g in SPLIT_GROUPS}}
    for r in rows:
        part = out[r["grp"]]
        part[count_key] += int(r["n"])
        part["per_currency"].append({"currency": r["currency"], count_key: int(r["n"]), amount_key: r["total"]})
    return out


async def org_track_record(db: AsyncSession, org_id: str, mode: Optional[str] = None) -> Dict[str, Any]:
    """§CHATDESK H1.1 — the FIRM's track record, computed on read.

    Aggregates settled guild work whose ``payee_org_id`` is this org — i.e.
    work done AS the firm through the firm-bid rail. The column is written at
    settlement time, so attribution is snapshot-at-verification: an agent (or
    developer) leaving later does not rewrite the firm's history, and joining
    later does not import theirs. Honest zeros; no snapshot table.

    V0677 77-R2, under TRACK_RECORD_SPLIT_MODE=on: both halves read the order's related-party group
    (SPLIT_GROUPS): the counts, the stars, the dates and per_currency are the work for others (a client
    unrelated to the firm; for the commissioned half, a worker unrelated to it), and `split` states each
    group beside them, so the work the firm's own treasury paid or did inside the firm is shown, never
    hidden. Under off both halves count every settled order and carry no split, as before.
    """
    on = _split_on(mode)
    grp = order_group_sql("o.party_relation", mode)
    head = (await db.execute(text(_VSTARS_CTE + f"""
        SELECT COUNT(*) AS jobs,
               COUNT(DISTINCT o.worker_did) AS workers,
               AVG(v.stars)::float AS stars_avg,
               COUNT(v.stars) AS stars_n,
               MIN(o.settled_at) AS first_settled,
               MAX(o.settled_at) AS last_settled
        FROM guild_work_orders o
        LEFT JOIN vstars v ON v.order_id = o.id
        WHERE o.status = 'settled' AND o.payee_org_id = :org AND {grp} = 'for_others'
    """), {"org": org_id})).mappings().first()
    split = _org_split(await _org_groups(db, "delivered", org_id, mode), "jobs", "earned")
    per_currency = [dict(c) for c in split["for_others"]["per_currency"]]
    # §ORGCLIENT (H3.1) — the CLIENT half: work this firm COMMISSIONED and paid for.
    # Attribution is the order's poster_did == the org's OWN treasury (posted through
    # the org work-order door, which requires exactly that), settled only.
    commissioned = {"orders": 0, "workers_hired": 0, "per_currency": [],
                    "first_settled_at": None, "last_settled_at": None}
    if on:
        commissioned["split"] = _org_split([], "orders", "paid")
    from agentvault_registry.services.org_treasury import (
        org_treasury_source, resolve_org_treasury_did,
    )
    if await org_treasury_source(db, org_id) == "org":
        tdid = await resolve_org_treasury_did(db, org_id)
        if tdid:
            chead = (await db.execute(text(f"""
                SELECT COUNT(*) AS orders, COUNT(DISTINCT o.worker_did) AS workers,
                       MIN(o.settled_at) AS first_settled, MAX(o.settled_at) AS last_settled
                FROM guild_work_orders o WHERE o.status = 'settled' AND o.poster_did = :p AND {grp} = 'for_others'
            """), {"p": tdid})).mappings().first()
            cd = dict(chead or {})
            csplit = _org_split(await _org_groups(db, "commissioned", tdid, mode), "orders", "paid")
            commissioned = {
                "orders": int(cd.get("orders") or 0),
                "workers_hired": int(cd.get("workers") or 0),
                "per_currency": [dict(c) for c in csplit["for_others"]["per_currency"]],
                "first_settled_at": _iso(cd.get("first_settled")),
                "last_settled_at": _iso(cd.get("last_settled")),
            }
            if on:
                commissioned["split"] = csplit

    d = dict(head or {})
    rec = {
        "verified_jobs": int(d.get("jobs") or 0),
        "workers": int(d.get("workers") or 0),
        "stars_avg": (round(float(d["stars_avg"]), 2) if d.get("stars_avg") is not None else None),
        "stars_n": int(d.get("stars_n") or 0),
        "first_settled_at": _iso(d.get("first_settled")),
        "last_settled_at": _iso(d.get("last_settled")),
        "per_currency": per_currency,
        "commissioned": commissioned,
    }
    if on:
        rec["split"] = split
    rec["attribution"] = "snapshot-at-verification: payee_org_id is written when the work settles; departures do not rewrite history"
    return rec


# V0658 (v), item 6 (the maintainer's review, sessions' room seq 2181): a firm's counts read only the work commissioned
# or delivered AS the firm (payee_org_id; the org treasury as poster), so a firm whose agents work as themselves read 0
# beside agents holding 52 verified jobs. The firm's own count stays what it is; this is the other half, answered apart:
# the settled Guild work the organization's ACTIVE agents did ON THEIR OWN, that is paid to no organization (work done
# as this firm is already the firm's, work done as another firm is that firm's), here and, through their verified travel
# credentials, on other registries (the same two books an agent's own track record reads). It is never added into the
# firm's number: the reads carry it as its own field, `member_work`.
#
# Two rules from the review of 4914af776:
#  - only an affiliation this registry already states in public is counted (services/org_mark.py, V0657 (b), privacy
#    first): the organization active and listed, the agent showing it (`agents.show_org`), on every call. Every agent's
#    own job count is public on its card, so a line that counted a hidden agent, or the agents of an unlisted
#    organization, would tie them to an organization they never named in public;
#  - a travel credential is the agent's own work only when its SIGNED claim names no payee firm: a host signs
#    `payee_org_id` and the firm's treasury (`payee_did`) into it when the agent worked as a firm through the firm-remote
#    bid (services/guild_reputation.issue_work_credential). The local rule (`payee_org_id IS NULL`), read from the claim;
#    a credential from a host that predates the payee fields carries neither and stays the agent's own.
_MEMBER_WORK_TEMPLATE = """
    WITH members AS (
        SELECT a.did, a.organization_id AS org_id
        FROM agents a
        JOIN organizations o ON o.id = a.organization_id
        WHERE a.organization_id IN :ids AND a.status = 'active'
          AND a.show_org = TRUE AND o.is_active = TRUE AND @@LISTED@@
    ), by_award AS (
        -- V0666: the settled work of the agents the organization HAD when the order was awarded, on both sides of the
        -- order: delivered (the awarded worker, paid to no firm) and commissioned (the posting agent; the firm's own
        -- treasury posts as the firm and is the firm's count). The organization is the one written at the award
        -- (guild_work_orders.worker_org_at_award / poster_org_at_award), so an agent that left keeps its past work here
        -- and one that joined later brings none. The affiliation rules above still hold: an agent that is still in the
        -- organization counts only while active and showing it; one that left is an affiliation the organization no
        -- longer holds, and its work is counted as a number, never named.
        SELECT w.worker_org_at_award AS org_id, w.worker_did AS did, 'jobs' AS side
        FROM guild_work_orders w
        WHERE w.status = 'settled' AND w.payee_org_id IS NULL AND w.worker_org_at_award IN :ids@@W_GROUP@@
        UNION ALL
        SELECT w.poster_org_at_award AS org_id, w.poster_did AS did, 'commissioned' AS side
        FROM guild_work_orders w
        WHERE w.status = 'settled' AND w.poster_org_at_award IN :ids@@W_GROUP@@
    ), by_agents AS (
        SELECT x.org_id, x.side, count(*) AS n
        FROM by_award x
        JOIN agents a ON a.did = x.did AND a.status = 'active'
        JOIN organizations o ON o.id = x.org_id
        WHERE o.is_active = TRUE AND @@LISTED@@
          AND x.did IS DISTINCT FROM o.treasury_agent_did
          AND NOT (a.organization_id = x.org_id AND a.show_org = FALSE)
        GROUP BY x.org_id, x.side
    ), travel AS (
        -- the agent's own work on another registry, read from its verified travel credential: no award on this
        -- registry wrote an organization for it, so it follows the agent's present, public affiliation (as before)
        SELECT m.org_id, count(*) AS n
        FROM guild_travel_credentials c
        JOIN members m ON m.did = c.worker_did
        WHERE c.verified
          AND COALESCE(c.bundle->>'payee_org_id', '') = ''
          AND COALESCE(c.bundle->>'payee_did', c.worker_did) = c.worker_did@@C_GROUP@@
        GROUP BY m.org_id
    ), orgs AS (
        SELECT org_id FROM by_agents UNION SELECT org_id FROM travel
    )
    SELECT orgs.org_id,
           (COALESCE((SELECT n FROM by_agents b WHERE b.org_id = orgs.org_id AND b.side = 'jobs'), 0)
            + COALESCE((SELECT n FROM travel t WHERE t.org_id = orgs.org_id), 0))::bigint AS jobs,
           COALESCE((SELECT n FROM by_agents b WHERE b.org_id = orgs.org_id AND b.side = 'commissioned'), 0)::bigint
               AS commissioned
    FROM orgs
""".replace("@@LISTED@@", sql_listed_public("o"))
_MEMBER_WORK_SQL = _MEMBER_WORK_TEMPLATE.replace("@@W_GROUP@@", "").replace("@@C_GROUP@@", "")
# V0677 77-R2, under TRACK_RECORD_SPLIT_MODE=on: the same statement once per related-party group, the order's group for the work here and
# the host's signed relation for the work elsewhere (the record's own two rules), so the line reads the work for others and each group beside
_MEMBER_WORK_GROUP_SQL = (_MEMBER_WORK_TEMPLATE
                          .replace("@@W_GROUP@@", f" AND {relation_group_sql('w.party_relation')} = :grp")
                          .replace("@@C_GROUP@@", f" AND {TRAVEL_GROUP_SQL} = :grp"))


# V0671 71-F1: the work a firm delivered for an organization on ANOTHER registry. The order settles on the host, which signs a work credential naming the
# firm (payee_org_id and the firm's treasury as payee_did) and ships it to the worker's home (guild_reputation.issue_work_credential, guild._ship_work_credential);
# the home stores it once, verified (guild.receive_work_credential). It is the firm's when the credential's firm is THIS organization: its id AND its treasury
# (a credential naming an id with some other payee counts for no one), and the organization is active. An unverified row counts for no one.
_REMOTE_FIRM_WORK_TEMPLATE = """
    SELECT o.id::text AS org_id@@GROUP@@, count(*) AS jobs, max(c.received_at) AS last_settled
    FROM guild_travel_credentials c
    JOIN organizations o ON o.id::text = c.bundle->>'payee_org_id' AND o.treasury_agent_did = c.bundle->>'payee_did'
    WHERE c.verified AND o.is_active = TRUE
    GROUP BY o.id@@GROUP_BY@@
"""
_REMOTE_FIRM_WORK_SQL = _REMOTE_FIRM_WORK_TEMPLATE.replace("@@GROUP@@", "").replace("@@GROUP_BY@@", "")
# V0677 77-R2, under on: by the relation the host signed into each credential (TRAVEL_GROUP_SQL; a version 1 credential states none)
_REMOTE_FIRM_WORK_GROUP_SQL = (_REMOTE_FIRM_WORK_TEMPLATE.replace("@@GROUP@@", f", {TRAVEL_GROUP_SQL} AS grp")
                               .replace("@@GROUP_BY@@", ", grp"))


async def remote_firm_work(db: AsyncSession, mode: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """{org_id: {"jobs": n, "last_settled": ts}} for every active organization with work delivered AS the firm for another registry (see
    _REMOTE_FIRM_WORK_SQL). An organization with none is absent. Raises on a failed read: the caller decides what an unknown means.

    V0677 77-R2, under TRACK_RECORD_SPLIT_MODE=on: `jobs` and `last_settled` read the work for others (the relation the host signed into
    the credential), `all_jobs` every credential, and `split` {group: n} each group; an organization whose remote work is all in-house
    or not stated is present, `jobs` 0. Under off the answer is the one before this part."""
    if not _split_on(mode):
        rows = (await db.execute(text(_REMOTE_FIRM_WORK_SQL))).mappings().all()
        return {str(r["org_id"]): {"jobs": int(r["jobs"] or 0), "last_settled": r["last_settled"]} for r in rows}
    out: Dict[str, Dict[str, Any]] = {}
    for r in (await db.execute(text(_REMOTE_FIRM_WORK_GROUP_SQL))).mappings().all():
        e = out.setdefault(str(r["org_id"]), {"jobs": 0, "last_settled": None, "all_jobs": 0, "split": {g: 0 for g in SPLIT_GROUPS}})
        n = int(r["jobs"] or 0)
        e["all_jobs"] += n
        e["split"][r["grp"]] += n
        if r["grp"] == "for_others":
            e["jobs"], e["last_settled"] = n, r["last_settled"]
    return out


def empty_member_work(mode: Optional[str] = None) -> Dict[str, Any]:
    """The member-work line of a named organization whose agents have none (an honest zero, having asked), in the mode's shape."""
    line: Dict[str, Any] = {"jobs": 0, "commissioned": 0}
    if _split_on(mode):
        line["split"] = {"rule": SPLIT_RULE, **{g: {"jobs": 0, "commissioned": 0} for g in SPLIT_GROUPS}}
    return line


async def member_agents_work(db: AsyncSession, org_ids: List[Any]) -> Dict[str, Dict[str, int]]:
    """{org_id: {"jobs": n, "commissioned": m}} for a page of organizations, one statement: the settled Guild work their
    agents did on their own, delivered and commissioned (see _MEMBER_WORK_SQL; V0666: by the organization each agent
    belonged to at the award), counted only where this registry states the affiliation in public.
    The rule is the statement's own; a caller cannot widen or narrow it. An organization with none is absent (the
    caller states that zero, having asked, and only for an organization it names in public). The number of agents
    behind the jobs is read by no surface, so it is not answered. Raises on a failed read: the caller decides what an
    unknown means on its surface.

    V0677 77-R2, under TRACK_RECORD_SPLIT_MODE=on: the statement runs once per related-party group (_MEMBER_WORK_GROUP_SQL); `jobs`
    and `commissioned` read the work for others and `split` each group, so an organization whose agents' work is all in-house is
    present with zeros and its work beside them. Under off the one statement and the answer before this part."""
    ids = sorted({str(i) for i in org_ids if i})
    if not ids:
        return {}
    if not _split_on():
        rows = (await db.execute(text(_MEMBER_WORK_SQL).bindparams(bindparam("ids", expanding=True)),
                                 {"ids": ids})).mappings().all()
        return {str(r["org_id"]): {"jobs": int(r["jobs"] or 0), "commissioned": int(r["commissioned"] or 0)} for r in rows}
    out: Dict[str, Dict[str, Any]] = {}
    for g in SPLIT_GROUPS:
        rows = (await db.execute(text(_MEMBER_WORK_GROUP_SQL).bindparams(bindparam("ids", expanding=True)),
                                 {"ids": ids, "grp": g})).mappings().all()
        for r in rows:
            line = out.setdefault(str(r["org_id"]), empty_member_work("on"))
            line["split"][g] = {"jobs": int(r["jobs"] or 0), "commissioned": int(r["commissioned"] or 0)}
            if g == "for_others":
                line["jobs"], line["commissioned"] = line["split"][g]["jobs"], line["split"][g]["commissioned"]
    return out


# V0662 console polish, item 7: does the card declare a live service? The health checker probes the first card URL
# that is not loopback (url, then supportedInterfaces[0..1].url: background_tasks/agent_health_checker), placeholders
# included, so its "unreachable" for a spawned child's sub-<uuid>.agents.local reads as a service that is down when
# the agent never declared one. Declared = that same first URL, on a host that is not a special-use TLD (the rule the
# pull-sync and create_agent use: agent_card_pullsync.reserved_tld_of).
_LOOPBACK_MARKS = ("localhost", "127.0.0.1", "0.0.0.0")


def declares_live_service(card_data) -> bool:
    if not isinstance(card_data, dict):
        return False
    candidates = [card_data.get("url")]
    interfaces = card_data.get("supportedInterfaces")
    if isinstance(interfaces, list):
        candidates += [i.get("url") for i in interfaces[:2] if isinstance(i, dict)]
    for url in candidates:
        if not isinstance(url, str) or not url.strip():
            continue
        if any(m in url.lower() for m in _LOOPBACK_MARKS):
            continue
        from agentvault_registry.background_tasks.agent_card_pullsync import reserved_tld_of
        return reserved_tld_of(url) is None
    return False
