"""V0677 77-S3 (the seam, part 3): the auditor's network step, the I/O around src/auditor/seam.py.

CONTRACT_2026-11-25_SEAM_VERDICT.md §1.2-§1.5 and §3.5-§4. A task of its own (as track_record.run_forever), one cycle every
AUDIT_INTERVAL, that never raises into anything and never delays a frame's own audit. Each cycle:

1. forms the pairs (§1.3): frames with a stream (a DSN), a configured trust domain that the frame's signed registry card
   states too (read once per process, the last value kept when a read fails), two per tier, never two of one trust domain;
2. reads each paired frame's head; the frame's position this cycle is the head the previous cycle read (§1.2: every row at
   or below it has committed), and `read_at` is when that head was read;
3. before a pair's first verdict: searches each frame's whole stream (from seq 1, in bounded chunks that may span cycles)
   for its FX ties start; the read start is one below it when found, else the first verdict's position (§1.4, §1.5);
4. reads each frame from where it stopped to its position, the seven types only, in pages, and feeds them to the frame's
   accumulator; a frame not read to its position writes no verdict this cycle (auditor_seam_unreadable, or catching up);
5. computes the body, reads each frame's reserve on its TEG (the fourth invariant), and signs and stores the verdict on the
   pair's own chain under the attestation lock (the lock is held around the head read, the signing and the insert only).

It reads and never writes a frame (the design's rule 1), and reads each frame's own `events`, never `foreign_events` (rule 2).
On a restart the window starts are taken from the pair's first stored verdict and the window is read again from its read start.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from decimal import localcontext
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import attest, seam
from . import database as db

logger = logging.getLogger("auditor.seam")

READ_SQL = ("SELECT seq, event_type, timestamp, data FROM events WHERE seq IS NOT NULL AND seq > $1 AND seq <= $2 "
            "AND event_type = ANY($3) ORDER BY seq LIMIT $4")
HEAD_SQL = "SELECT COALESCE(MAX(seq), 0)::bigint FROM events"
# the ties start, as seam.first_ties_seq reads it: a balance event whose ref is a non-empty string, with an entry for the reserve
TIES_SQL = ("SELECT MIN(seq) FROM events WHERE seq IS NOT NULL AND seq > $1 AND seq <= $2 "
            "AND event_type = 'LedgerBalanceChanged' AND jsonb_typeof(data->'ref') = 'string' AND data->>'ref' <> '' "
            "AND data->'entries' @> $3::jsonb")
RESERVE_ENTRY = json.dumps([{"agent_did": seam.FX_RESERVE}])
# §3.3's fourth invariant: one statement on the frame's TEG (one snapshot)
RESERVE_SQL = (
    "SELECT p.token_balance::text, "
    "(SELECT j.new_liquid::text FROM balance_ledger_journal j WHERE j.agent_id = $1 ORDER BY j.id DESC LIMIT 1), "
    "(SELECT (j.new_liquid - j.delta_liquid)::text FROM balance_ledger_journal j WHERE j.agent_id = $1 ORDER BY j.id ASC LIMIT 1), "
    "(SELECT COALESCE(SUM(j.delta_liquid), 0)::text FROM balance_ledger_journal j WHERE j.agent_id = $1) "
    "FROM agent_teg_profiles p WHERE p.agent_id = $1")

PAGE = 2000
SEARCH_CHUNK = 50_000
CALL_TIMEOUT = 15.0
UNPAIRED_REASONS = ("no_stream", "no_trust_domain", "card_unreadable", "trust_domain_mismatch", "same_trust_domain",
                    "alone_in_tier", "tier_over_two")

# ── what /metrics and the routes read (never a query in /metrics) ─────────────
STATE: Dict[str, Any] = {
    "verdicts": {},      # pair -> {"tier", "counts", "verdict", "mode", "ts_unix", "reserves": {frame: bool|None}}
    "unreadable": {},    # (tier, pair, frame) -> 0 | 1, for every pair formed
    "unpaired": [],      # [{"id", "tier", "reason"}], the last cycle's
    "pairs": {},         # pair -> tier, the last cycle's
}
_card_td: Dict[str, str] = {}          # frame id -> the trust domain its signed card stated, the last read that worked
_frame_reads: Dict[str, "FrameRead"] = {}
_pairs: Dict[str, "PairState"] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class FrameRead:
    """One frame's reading across cycles."""

    def __init__(self, cfg: dict):
        self.fid, self.td, self.tier = cfg["id"], cfg["trust_domain"], cfg["mode"]
        self.cfg = cfg
        self.head: Optional[int] = None
        self.head_at: Optional[datetime] = None
        self.position: Optional[int] = None
        self.read_at: Optional[datetime] = None
        self.search_cursor = 0                 # the ties search has read (0, search_cursor]
        self.ties_seq: Optional[int] = None    # what the search found
        self.acc: Optional[seam.FrameAccumulator] = None
        self.cursor: Optional[int] = None      # the window read has read (read_start, cursor]


class PairState:
    def __init__(self, name: str, tier: str, frames: List[FrameRead]):
        self.name, self.tier, self.frames = name, tier, frames
        self.started = False                   # the window starts are fixed (a first verdict exists)
        self.starts: Dict[str, Tuple[int, datetime]] = {}   # frame id -> (from_seq, from_read_at)
        self.restored = False


# ── pairing (§1.3) ────────────────────────────────────────────────────────────

async def _card_trust_domain(client, url: str) -> Optional[str]:
    r = await client.get(f"{url}/.well-known/registry-card.json")
    if r.status_code != 200:
        return None
    card = r.json()
    td = (card.get("identity") or {}).get("trust_domain") if isinstance(card, dict) else None
    return td.lower() if isinstance(td, str) and td else None


async def form_pairs(frames: List[dict], client) -> Tuple[List[Tuple[str, str, List[dict]]], List[dict]]:
    """([(pair, tier, [two frame configs])], unpaired). The card is read once per process per frame; a failed read keeps
    the last value read, and a frame whose card was never read is unpaired (card_unreadable)."""
    unpaired, eligible = [], {}
    for f in frames:
        reason = None
        if not f.get("dsn") or f.get("public_only"):
            reason = "no_stream"
        elif not f.get("trust_domain"):
            reason = "no_trust_domain"
        else:
            if f["id"] not in _card_td and f.get("registry_url"):
                try:
                    td = await _card_trust_domain(client, f["registry_url"])
                    if td:
                        _card_td[f["id"]] = td
                except Exception as e:  # noqa: BLE001 — a card that cannot be read leaves the frame unpaired, named
                    logger.warning(f"[seam] {f['id']}: registry card unreadable: {e}")
            card = _card_td.get(f["id"])
            if card is None:
                reason = "card_unreadable"
            elif card != f["trust_domain"]:
                reason = "trust_domain_mismatch"
        if reason:
            unpaired.append({"id": f["id"], "tier": f.get("mode"), "reason": reason})
        else:
            eligible.setdefault(f["mode"], []).append(f)
    pairs = []
    for tier, fs in sorted(eligible.items()):
        tds = [f["trust_domain"] for f in fs]
        same = {td for td in tds if tds.count(td) > 1}
        rest = [f for f in fs if f["trust_domain"] not in same]
        unpaired += [{"id": f["id"], "tier": tier, "reason": "same_trust_domain"} for f in fs if f["trust_domain"] in same]
        if len(rest) == 2:
            pairs.append((seam.pair_name(rest[0]["trust_domain"], rest[1]["trust_domain"]), tier,
                          sorted(rest, key=lambda f: f["trust_domain"])))
        else:
            why = "alone_in_tier" if len(rest) == 1 else "tier_over_two"
            unpaired += [{"id": f["id"], "tier": tier, "reason": why} for f in rest]
    unpaired.sort(key=lambda u: (str(u["tier"]), u["id"]))
    return pairs, unpaired


# ── reading a frame ───────────────────────────────────────────────────────────

class Unreadable(Exception):
    pass


async def _read_head(pool) -> int:
    return int(await pool.fetchval(HEAD_SQL, timeout=CALL_TIMEOUT))


async def _search(fr: FrameRead, pool, deadline: float) -> bool:
    """Advance the ties search toward the frame's position; True when it is done (found, or read to the position)."""
    while fr.ties_seq is None and fr.search_cursor < fr.position:
        if time.monotonic() > deadline:
            return False
        hi = min(fr.search_cursor + SEARCH_CHUNK, fr.position)
        found = await pool.fetchval(TIES_SQL, fr.search_cursor, hi, RESERVE_ENTRY, timeout=CALL_TIMEOUT)
        if found is not None:
            fr.ties_seq = int(found)
        fr.search_cursor = hi
    return True


async def _ingest(fr: FrameRead, pool, deadline: float) -> bool:
    """Read the frame from its cursor to its position into its accumulator; True when read to the position."""
    while fr.cursor < fr.position:
        if time.monotonic() > deadline:
            return False
        rows = await pool.fetch(READ_SQL, fr.cursor, fr.position, list(seam.SEAM_TYPES), PAGE, timeout=CALL_TIMEOUT)
        for r in rows:
            fr.acc.add(seam.to_event((r["seq"], r["event_type"], r["timestamp"], r["data"])))
        fr.cursor = int(rows[-1]["seq"]) if len(rows) == PAGE else fr.position
    return True


async def reserves_match(teg_pool) -> Optional[bool]:
    """§3.3's fourth invariant on one TEG: the reserve's balance is its newest journal row's, and the balance before its
    first row plus every row's delta. None without a TEG, a profile or a journal row."""
    if teg_pool is None:
        return None
    row = await teg_pool.fetchrow(RESERVE_SQL, seam.FX_RESERVE, timeout=CALL_TIMEOUT)
    if row is None or row[1] is None or row[2] is None:
        return None
    bal, newest, before, moved = (seam.dec(row[i]) for i in range(4))
    if None in (bal, newest, before, moved):
        return None
    with localcontext(seam.EXACT_CTX):
        return bal == newest and before + moved == bal


# ── one pair, one cycle ───────────────────────────────────────────────────────

async def _restore(ps: PairState) -> None:
    """The window starts from the pair's first stored verdict (chain_index 0), so a restart keeps them (§1.4)."""
    ps.restored = True
    first = await db.seam_first(ps.name)
    if not first:
        return
    body = json.loads(first["payload"])
    by_td = {f["frame"]: f for f in body.get("frames") or []}
    for fr in ps.frames:
        e = by_td.get(fr.td)
        if e is None:
            logger.error(f"[seam] {ps.name}: the first stored verdict names no frame {fr.td}; the pair stays unstarted")
            return
    for fr in ps.frames:
        e = by_td[fr.td]
        ps.starts[fr.fid] = (int(e["from_seq"]), seam.parse_time(e["from_read_at"]))
        rs = seam.read_start(int(e["from_seq"]), e.get("ties_from_seq"))
        fr.acc, fr.cursor = seam.FrameAccumulator(fr.td, rs), rs
    ps.started = True
    logger.info(f"[seam] {ps.name}: window starts restored from its first verdict; reading the window again")


async def step_pair(ps: PairState, get_pool, get_teg_pool, key, lock: asyncio.Lock, mode: str, budget_s: float) -> Optional[dict]:
    """One cycle of one pair; the stored row, or None when no verdict was written this cycle."""
    deadline = time.monotonic() + budget_s
    pools = {}
    for fr in ps.frames:
        STATE["unreadable"][(ps.tier, ps.name, fr.td)] = 0
        try:
            pool = await get_pool(fr.cfg)
            if pool is None:
                raise Unreadable("no store connection")
            pools[fr.fid] = pool
            head, at = await _read_head(pool), _now()
            fr.position, fr.read_at = fr.head, fr.head_at        # the previous cycle's head: settled
            fr.head, fr.head_at = head, at
        except Exception as e:  # noqa: BLE001 — a frame that cannot be read writes no verdict, and says so
            STATE["unreadable"][(ps.tier, ps.name, fr.td)] = 1
            logger.warning(f"[seam] {ps.name}: {fr.fid} unreadable: {e}")
            return None
    if any(fr.position is None for fr in ps.frames):
        return None                                               # the first cycle only reads the heads
    if not ps.restored:
        await _restore(ps)
    current: Optional[FrameRead] = None
    try:
        if not ps.started:
            for fr in ps.frames:
                current = fr
                if not await _search(fr, pools[fr.fid], deadline):
                    return None
                if fr.ties_seq is not None and fr.acc is None:
                    rs = fr.ties_seq - 1                          # one below the ties start, below every first position
                    fr.acc, fr.cursor = seam.FrameAccumulator(fr.td, rs), rs
            for fr in ps.frames:
                current = fr
                if fr.acc is not None and not await _ingest(fr, pools[fr.fid], deadline):
                    return None
            for fr in ps.frames:                                  # the first verdict: its positions are the window starts
                if fr.acc is None:
                    fr.acc, fr.cursor = seam.FrameAccumulator(fr.td, fr.position), fr.position
                ps.starts[fr.fid] = (fr.position, fr.read_at)
            ps.started = True
        else:
            for fr in ps.frames:
                current = fr
                if not await _ingest(fr, pools[fr.fid], deadline):
                    logger.info(f"[seam] {ps.name}: {fr.fid} read to {fr.cursor} of {fr.position}; no verdict this cycle")
                    return None
    except Exception as e:  # noqa: BLE001 — the frame being read could not be read to its position: no verdict, said
        if current is not None:
            STATE["unreadable"][(ps.tier, ps.name, current.td)] = 1
        logger.warning(f"[seam] {ps.name}: {current.fid if current else '?'} read failed: {e}")
        return None

    if key is None:
        logger.warning(f"[seam] {ps.name}: no signing key loaded; no verdict")
        return None
    sides = [seam.Side(fr.acc, ps.starts[fr.fid][0], ps.starts[fr.fid][1], fr.position, fr.read_at) for fr in ps.frames]
    _, body = seam.compute(sides, _now())
    rm: Dict[str, Optional[bool]] = {}
    for fr in ps.frames:
        try:
            rm[fr.td] = await reserves_match(await get_teg_pool(fr.cfg) if fr.cfg.get("teg_dsn") else None)
        except Exception as e:  # noqa: BLE001 — the fourth invariant reads null when its TEG cannot be read
            logger.warning(f"[seam] {ps.name}: {fr.fid} reserve read failed: {e}")
            rm[fr.td] = None
    async with lock:
        head = await db.seam_head(ps.name)
        ci = json.loads(head["payload"])["chain_index"] + 1 if head else 0
        prev = head["digest"] if head else None
        payload = attest.canonical_json(seam.full_payload(body, chain_index=ci, prev_digest=prev, mode=mode, reserves_match=rm))
        digest, sig = attest.AttestKey.digest(payload), key.sign(payload)
        rid = await db.record_seam_verdict(ps.name, body["computed_at"], payload, digest, prev, sig, key.kid)
    row = {"id": rid, "pair": ps.name, "ts": body["computed_at"], "payload": payload, "digest": digest,
           "prev_digest": prev, "signature": sig, "kid": key.kid}
    remember(row, ps.tier)
    return row


def remember(row: dict, tier: str) -> None:
    """The in-memory newest verdict of a pair, which /metrics serves."""
    p = json.loads(row["payload"])
    STATE["verdicts"][row["pair"]] = {
        "tier": tier, "counts": p.get("counts") or {}, "verdict": p.get("verdict"), "mode": p.get("mode"),
        "ts_unix": seam.parse_time(p.get("computed_at")).timestamp() if p.get("computed_at") else None,
        "reserves": dict((p.get("invariants") or {}).get("reserves_match_their_moves") or {}),
    }


async def load_newest(frames: List[dict]) -> None:
    """At boot: each pair's newest stored row into the metrics state, its tier from the frames now configured."""
    tier_of = {f.get("trust_domain"): f.get("mode") for f in frames if f.get("trust_domain")}
    for row in await db.seam_newest_all():
        tds = row["pair"].split("~")
        tiers = {tier_of.get(td) for td in tds}
        if len(tiers) == 1 and None not in tiers:
            remember(row, tiers.pop())


async def cycle(frames: List[dict], get_pool, get_teg_pool, key, lock, mode: str, client, budget_s: float) -> None:
    pairs, unpaired = await form_pairs(frames, client)
    STATE["unpaired"] = unpaired
    formed = {}
    for name, tier, cfgs in pairs:
        formed[name] = tier
        frs = []
        for c in cfgs:
            fr = _frame_reads.get(c["id"])
            if fr is None or fr.td != c["trust_domain"]:
                fr = _frame_reads[c["id"]] = FrameRead(c)
            fr.cfg = c
            frs.append(fr)
        ps = _pairs.get(name)
        if ps is None or [f.fid for f in ps.frames] != [f.fid for f in frs]:
            ps = _pairs[name] = PairState(name, tier, frs)
        try:
            await step_pair(ps, get_pool, get_teg_pool, key, lock, mode, budget_s)
        except Exception as e:  # noqa: BLE001 — a pair's failure stays the pair's
            logger.error(f"[seam] {name}: step failed: {e}", exc_info=True)
    for gone in set(_pairs) - set(formed):
        _pairs.pop(gone, None)
    for k in [k for k in STATE["unreadable"] if k[1] not in formed]:
        STATE["unreadable"].pop(k, None)
    STATE["pairs"] = formed


async def run_forever(frames: List[dict], get_pool: Callable[[dict], Awaitable[Any]], get_teg_pool, key_getter,
                      lock: asyncio.Lock, mode: str, interval: float) -> None:
    """The step's own task. Off: it returns at once and nothing is computed or published."""
    if mode not in ("shadow", "on"):
        logger.info("[seam] SEAM_CHECK_MODE=off: the network step computes and publishes nothing")
        return
    import httpx
    try:
        await load_newest(frames)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[seam] newest verdicts not loaded at boot: {e}")
    logger.info(f"[seam] network step started: mode={mode}, interval={interval}s")
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False,
                                 headers={"User-Agent": "theprotocol-auditor/seam"}) as client:
        while True:
            try:
                await cycle(frames, get_pool, get_teg_pool, key_getter(), lock, mode, client, max(5.0, interval * 0.6))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — the step never raises into the auditor
                logger.error(f"[seam] cycle failed: {e}", exc_info=True)
            await asyncio.sleep(interval)


def metrics_lines(mode: str) -> List[str]:
    """The seam series (§4), from STATE only. Off: none at all. A pair with no verdict has no verdict series."""
    if mode not in ("shadow", "on"):
        return []
    out = ["# HELP auditor_seam_moves The newest seam verdict's moves, by class.", "# TYPE auditor_seam_moves gauge"]
    for pair, v in sorted(STATE["verdicts"].items()):
        for c in seam.CLASSES:
            out.append(f'auditor_seam_moves{{tier="{v["tier"]}",pair="{pair}",class="{c}"}} {int(v["counts"].get(c, 0))}')
    out += ["# HELP auditor_seam_breach 1 when the newest seam verdict is a breach under mode on.",
            "# TYPE auditor_seam_breach gauge"]
    for pair, v in sorted(STATE["verdicts"].items()):
        out.append(f'auditor_seam_breach{{tier="{v["tier"]}",pair="{pair}"}} '
                   f'{1 if (v["verdict"] == "breach" and v["mode"] == "on") else 0}')
    out += ["# HELP auditor_seam_last_verdict_unixtime When the newest seam verdict was computed.",
            "# TYPE auditor_seam_last_verdict_unixtime gauge"]
    for pair, v in sorted(STATE["verdicts"].items()):
        if v["ts_unix"] is not None:
            out.append(f'auditor_seam_last_verdict_unixtime{{tier="{v["tier"]}",pair="{pair}"}} {v["ts_unix"]:.3f}')
    out += ["# HELP auditor_seam_unreadable 1 when the last cycle could not read the frame to its position.",
            "# TYPE auditor_seam_unreadable gauge"]
    for (tier, pair, frame), u in sorted(STATE["unreadable"].items()):
        out.append(f'auditor_seam_unreadable{{tier="{tier}",pair="{pair}",frame="{frame}"}} {int(u)}')
    out += ["# HELP auditor_seam_reserves_match The FX reserve's balance equals its recorded moves (absent while unread).",
            "# TYPE auditor_seam_reserves_match gauge"]
    for pair, v in sorted(STATE["verdicts"].items()):
        for frame, ok in sorted(v["reserves"].items()):
            if ok is not None:
                out.append(f'auditor_seam_reserves_match{{tier="{v["tier"]}",pair="{pair}",frame="{frame}"}} {1 if ok else 0}')
    return out


__all__ = ["STATE", "form_pairs", "step_pair", "cycle", "run_forever", "metrics_lines", "reserves_match", "load_newest",
           "PairState", "FrameRead", "READ_SQL", "TIES_SQL", "HEAD_SQL", "RESERVE_SQL"]
