"""V0683 83-SW: the swarm scanner, patterns across many accounts in this frame's payments, in shadow.

SWARM_SCANNER_MODE: off (the default: the worker does nothing and the registry boots unchanged) or shadow (it reads and
records findings; it never acts on an account). Any other value reads as off, and the log says so.

Each cycle (leader only, every SWARM_SCANNER_INTERVAL_SEC, 60 s by default):
  1. reads this frame's ledger from where it stopped, by sequence number, through the store's export route: the
     transfer events (every name a transfer event has: core/ledger_names) and the FX swaps' own records
     (FxSwapSettled), each payer -> payee payment without a system account on either side kept in swarm_flows. A
     first start reads `small.lookback_days` back, so what is ordinary here is read from real traffic from the start;
  2. once a day, reads what counts as a small payment and a new account here (services/swarm_detect.calibrate),
     kept in swarm_calibration with what it was read from;
  3. reads the windows that are due (services/swarm_detect.windows_due) and runs the detectors on them, leaving out
     the system's accounts, canaries, the exclusions (swarm_exclusions: an agent, or every agent of a developer) and
     payments matched to a delivery (an A2A settlement, a Guild order's escrow or payout, a contract's escrow or a
     milestone's payout);
  4. writes each finding into the inbox (services/forensic_findings: a person's decision stays unless the pattern grew
     or came back after it was resolved), and tells the admins once when a high finding opens (forensic.finding_high);
  5. prunes flows older than `retention_days`, and sets forensic_findings_open{detector,severity} (every open finding
     of the inbox, the rails' included) for the stack's warning rule.

A source it cannot read (the store's export, the registry's own tables) is named and stamps the cycle an error through
the worker vitals (_fail), so a scanner that cannot read shows as failing, never as an inbox without findings. Nothing
here writes to the ledger, and nothing public reads what it writes (the public health profile counts AuditorFlagLog
rows, which it never writes).
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import text

from ..core.ledger_names import names_of
from ..database import get_db_context
from ..es_ssl_helper import get_httpx_verify
from ..services import forensic_findings, swarm_detect as sd
from ._worker_base import BackgroundWorker

logger = logging.getLogger(__name__)

MODES = ("off", "shadow")
TRANSFER_NAMES: Tuple[str, ...] = names_of("TokensTransferred")
EVENT_NAMES: Tuple[str, ...] = TRANSFER_NAMES + ("FxSwapSettled",)
PAGE = 1000            # the store's export answers at most 1000 events a call
PAGES_PER_CYCLE = 20   # per event name; a scanner further behind reads on at its next cycle and says it is behind
WINDOW_CAP = 200_000   # flows one detection reads at most; a larger window is cut and the cycle says so

try:
    from prometheus_client import Gauge
    FINDINGS_OPEN = Gauge(
        "forensic_findings_open", "Open findings in the forensic inbox, by detector (a rail: its source) and severity, "
        "at the swarm scanner's last cycle.", ["detector", "severity"], multiprocess_mode="livemostrecent")
except Exception:  # pragma: no cover: the client is optional at import time
    FINDINGS_OPEN = None


def scanner_mode() -> str:
    raw = (os.getenv("SWARM_SCANNER_MODE") or "off").strip().lower()
    return raw if raw in MODES else "off"


def _treasury_did() -> str:
    try:
        from ..config import settings
        return str(getattr(settings, "TEG_SYSTEM_TREASURY_DID", "") or "")
    except Exception:  # noqa: BLE001
        return "did:theprotocol:teg_system_treasury"


async def fetch_page(name: str, *, since_seq: Optional[int] = None, since: Optional[str] = None) -> List[Dict[str, Any]]:
    """One page of this frame's ledger: the events of one name after a sequence number (or, at a first start, after a
    time), in sequence order. Raises on anything but a 200 with a list."""
    es_url = os.getenv("EVENT_STORE_URL", "http://event-store:8200")
    params: Dict[str, Any] = {"event_type": name, "limit": PAGE}
    if since_seq is not None:
        params["since_seq"] = since_seq
    else:
        params["since"] = since
    async with httpx.AsyncClient(timeout=30.0, verify=get_httpx_verify()) as client:
        r = await client.get(f"{es_url}/api/v1/events/export", params=params,
                             headers={"X-Internal-Key": os.getenv("EVENT_STORE_API_KEY", "")})
    if r.status_code != 200:
        raise RuntimeError(f"the store's export answered {r.status_code}")
    body = r.json()
    if not isinstance(body, list):
        raise RuntimeError("the store's export answered no list")
    return body


async def load_config(db) -> Tuple[Dict[str, Any], Optional[int]]:
    """The settings in force and their version (None: the defaults, no version saved)."""
    row = (await db.execute(text("SELECT version, config FROM swarm_config ORDER BY version DESC LIMIT 1"))).first()
    if row is None:
        return sd.merged_config(None), None
    try:
        return sd.merged_config(row[1] if isinstance(row[1], dict) else json.loads(row[1])), int(row[0])
    except sd.ConfigError as e:
        # a saved version the code no longer accepts: the defaults run, and the cycle says why
        logger.error("[swarm_scanner] saved settings version %s are not valid (%s): the defaults run", row[0], e)
        return sd.merged_config(None), None


async def tell_admins(title: str, message: str, key: str) -> bool:
    """The admins' urgent notice of a high finding (never raises; False when it could not be sent)."""
    try:
        from .push_notify import notify, resolve_audience_developer_ids
        people = sorted(set(await resolve_audience_developer_ids("admin")))
        await notify("forensic.finding_high", people, title=title, message=message[:1000], tags="mag",
                     priority="max", click=f"/ui/#/admin/forensics?finding={key}")
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("[swarm_scanner] the notice of finding %s was not sent (%s)", key, type(e).__name__)
        return False


class SwarmScanner(BackgroundWorker):
    worker_id = "swarm_scanner"
    leader_key = "swarm_scanner:leader"
    interval_sec = int(os.getenv("SWARM_SCANNER_INTERVAL_SEC", "60"))
    cold_start_delay_sec = 50

    def __init__(self) -> None:
        super().__init__()
        self._fanin_last: Dict[int, _dt.datetime] = {}
        self._peel_last: Dict[int, _dt.datetime] = {}
        self._gauge_seen: Set[Tuple[str, str]] = set()

    def _should_run(self) -> bool:
        return scanner_mode() == "shadow"

    async def _cycle_once(self) -> None:
        now = _dt.datetime.now(_dt.timezone.utc)
        t0 = time.monotonic()
        failed: List[str] = []
        stats: Dict[str, Any] = {"mode": scanner_mode()}
        async with get_db_context() as db:
            cfg, version = await load_config(db)
            stats["config_version"] = version
            read, behind = await self._read_ledger(db, now, cfg, failed)
            stats.update(events_read=read, behind=behind)
            cal = None
            if not behind and not failed:
                cal = await self._calibration(db, now, cfg, failed)
            if cal is not None:
                stats.update(small_amount=str(cal.small_amount), new_hours=cal.new_hours)
                found, dstats = await self._detect(db, now, cfg, cal, failed)
                stats.update(dstats)
                stats.update(await self._write(db, found))
            elif behind:
                stats["detect"] = "waits: the ledger is still being read"
            await self._prune(db, now, cfg, failed)
            await self._set_gauge(db)
        # what a cycle cost: its wall time, beside the events it read (stats), so a frame's admins can size the interval
        stats["seconds"] = round(time.monotonic() - t0, 3)
        self._stats = {**stats, "failed": failed}
        logger.info("[swarm_scanner] cycle %.3f s: %s", stats["seconds"], json.dumps(self._stats, default=str)[:600])
        if failed:
            self._fail("could not read: " + "; ".join(failed))

    # 1 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _read_ledger(self, db, now: _dt.datetime, cfg: Dict[str, Any], failed: List[str]) -> Tuple[int, bool]:
        read, behind, treasury = 0, False, _treasury_did()
        for name in EVENT_NAMES:
            cursor = (await db.execute(text("SELECT last_seq FROM swarm_cursor WHERE event_name = :n"),
                                       {"n": name})).scalar()
            pages = 0
            while pages < PAGES_PER_CYCLE:
                pages += 1
                try:
                    if cursor is None:
                        start = now - _dt.timedelta(days=int(cfg["small"]["lookback_days"]))
                        first = await fetch_page(name, since=start.isoformat())
                        seqs = [e.get("seq") for e in first if isinstance(e.get("seq"), int)]
                        if not seqs:
                            break      # nothing of this name in the lookback: a first start tries again next cycle
                        cursor = min(seqs) - 1   # from here on by sequence number, the first page read again
                    events = await fetch_page(name, since_seq=cursor)
                except Exception as e:  # noqa: BLE001
                    failed.append(f"the store's export of {name}: {type(e).__name__}: {str(e)[:120]}")
                    break
                if not events:
                    break
                rows = []
                for ev in events:
                    fl = sd.flow_from_event(ev, TRANSFER_NAMES, treasury)
                    if fl is not None:
                        rows.append({"s": fl.seq, "t": name, "at": fl.at, "p": fl.payer, "q": fl.payee, "a": fl.amount,
                                     "tid": fl.transaction_id, "sw": fl.swap_id, "ao": fl.amount_out,
                                     "uo": fl.unit_out})
                top = max((e.get("seq") for e in events if isinstance(e.get("seq"), int)), default=cursor)
                if rows:
                    await db.execute(text(
                        "INSERT INTO swarm_flows (event_seq, event_type, at, payer, payee, amount, transaction_id, "
                        "swap_id, amount_out, unit_out) VALUES (:s, :t, :at, :p, :q, :a, :tid, :sw, :ao, :uo) "
                        "ON CONFLICT (event_seq) DO NOTHING"), rows)
                await db.execute(text(
                    "INSERT INTO swarm_cursor (event_name, last_seq, updated_at) VALUES (:n, :s, now()) "
                    "ON CONFLICT (event_name) DO UPDATE SET last_seq = excluded.last_seq, updated_at = now()"),
                    {"n": name, "s": top})
                await db.commit()          # the flows and the cursor that read them, together
                cursor, read = top, read + len(events)
                if len(events) < PAGE:
                    break
            else:
                behind = True
        return read, behind

    # 2 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _calibration(self, db, now: _dt.datetime, cfg: Dict[str, Any], failed: List[str]) -> Optional[sd.Calibration]:
        day = now.date()
        try:
            row = (await db.execute(text("SELECT small_amount, new_hours, basis FROM swarm_calibration WHERE day = :d"),
                                    {"d": day})).first()
            if row is not None:
                return sd.Calibration(small_amount=Decimal(str(row[0])), new_hours=float(row[1]),
                                      basis=row[2] if isinstance(row[2], dict) else json.loads(row[2]))
            sm, nw = cfg["small"], cfg["new"]
            a = (await db.execute(text(
                "SELECT percentile_cont(CAST(:p AS double precision)) WITHIN GROUP (ORDER BY amount), count(*) FROM swarm_flows "
                "WHERE swap_id IS NULL AND at > :since"),
                {"p": float(sm["percentile"]), "since": now - _dt.timedelta(days=int(sm["lookback_days"]))})).first()
            g = (await db.execute(text(
                "SELECT count(*), extract(epoch FROM (CAST(:now AS timestamptz) - percentile_disc(CAST(:q AS double precision)) "
                "WITHIN GROUP (ORDER BY created_at))) "
                "/ 3600.0 FROM agents WHERE created_at IS NOT NULL"),
                {"now": now, "q": 1.0 - float(nw["newest_share"])})).first()
            cal = sd.calibrate(None if a[0] is None else Decimal(str(a[0])), int(a[1] or 0),
                               None if g[1] is None else float(g[1]), int(g[0] or 0), cfg)
            await db.execute(text(
                "INSERT INTO swarm_calibration (day, small_amount, new_hours, basis) VALUES (:d, :s, :h, CAST(:b AS jsonb)) "
                "ON CONFLICT (day) DO NOTHING"),
                {"d": day, "s": cal.small_amount, "h": cal.new_hours, "b": json.dumps(cal.basis, default=str)})
            await db.commit()
            return cal
        except Exception as e:  # noqa: BLE001
            await _rollback(db)
            failed.append(f"the calibration: {type(e).__name__}")
            logger.warning("[swarm_scanner] the calibration could not be read: %s: %s", type(e).__name__, e)
            return None

    # 3 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _detect(self, db, now: _dt.datetime, cfg: Dict[str, Any], cal: sd.Calibration,
                      failed: List[str]) -> Tuple[List[sd.Finding], Dict[str, Any]]:
        fanin_due = sd.windows_due(self._fanin_last, now, cfg["fanin"]["windows"])
        peel_window = int(cfg["peel"]["window_seconds"])
        peel_due = sd.windows_due(self._peel_last, now, [peel_window])
        if not fanin_due and not peel_due:
            return [], {"windows": []}
        longest = max(fanin_due + peel_due)
        start = now - _dt.timedelta(seconds=longest)
        try:
            flows = await self._flows(db, start, now)
            acc = await self._accounts(db, flows, start, cal, cfg)
        except Exception as e:  # noqa: BLE001
            await _rollback(db)
            failed.append(f"the window's accounts: {type(e).__name__}")
            logger.warning("[swarm_scanner] the window could not be read: %s: %s", type(e).__name__, e)
            return [], {"windows": []}
        best: Dict[str, sd.Finding] = {}
        for w in fanin_due:
            for f in sd.detect_fanin(flows, acc, end=now, window_seconds=w, small_amount=cal.small_amount, cfg=cfg):
                if f.key not in best or f.count > best[f.key].count:
                    best[f.key] = f
            self._fanin_last[w] = now
        if peel_due:
            for f in sd.detect_peel(flows, acc, end=now, cfg=cfg):
                if f.key not in best or f.count > best[f.key].count:
                    best[f.key] = f
            self._peel_last[peel_window] = now
        cut = len(flows) >= WINDOW_CAP
        if cut:
            failed.append(f"the window held more than {WINDOW_CAP} payments: it was read in part")
        return list(best.values()), {"windows": fanin_due + (["peel"] if peel_due else []), "flows_in_window": len(flows),
                                     "left_out": len(acc.left_out), "delivered": len(acc.delivered)}

    async def _flows(self, db, start: _dt.datetime, end: _dt.datetime) -> List[sd.Flow]:
        rows = (await db.execute(text(
            "SELECT event_seq, at, payer, payee, amount, transaction_id, swap_id, amount_out, unit_out FROM swarm_flows "
            "WHERE at > :s AND at <= :e ORDER BY at, event_seq LIMIT :cap"), {"s": start, "e": end, "cap": WINDOW_CAP})).all()
        return [sd.Flow(seq=int(r[0]), at=r[1], payer=r[2], payee=r[3], amount=Decimal(str(r[4])), transaction_id=r[5],
                        swap_id=r[6], amount_out=None if r[7] is None else Decimal(str(r[7])), unit_out=r[8])
                for r in rows]

    async def _accounts(self, db, flows: List[sd.Flow], start: _dt.datetime, cal: sd.Calibration,
                        cfg: Dict[str, Any]) -> sd.Accounts:
        acc = sd.Accounts()
        dids = sorted({f.payer for f in flows} | {f.payee for f in flows})
        tids = sorted({f.transaction_id for f in flows if f.transaction_id})
        if not dids:
            return acc
        agents = (await db.execute(text(
            "SELECT did, creator_developer_id, created_at, coalesce(is_canary, false) FROM agents WHERE did = ANY(:d)"),
            {"d": dids})).all()
        ex = (await db.execute(text("SELECT kind, value FROM swarm_exclusions"))).all()
        ex_agents = {v for k, v in ex if k == "agent"}
        ex_devs = {v for k, v in ex if k == "developer"}
        new_since = start - _dt.timedelta(hours=cal.new_hours)
        local: List[str] = []
        for did, dev, created, canary in agents:
            if dev is not None:
                acc.owner[did] = int(dev)
            if canary or did in ex_agents or (dev is not None and str(dev) in ex_devs):
                acc.left_out.add(did)
                continue
            local.append(did)
            if created is not None and created > new_since:
                acc.new.add(did)
                acc.new_reason[did] = "new"
        acc.left_out |= ex_agents & set(dids)
        nw = cfg["new"]
        older = [d for d in local if d not in acc.new]
        if older:
            counts = dict((await db.execute(text(
                "SELECT a, count(*) FROM (SELECT payer AS a FROM swarm_flows WHERE payer = ANY(:d) AND at > :q0 AND at <= :q1 "
                "UNION ALL SELECT payee FROM swarm_flows WHERE payee = ANY(:d) AND at > :q0 AND at <= :q1) x GROUP BY a"),
                {"d": older, "q0": start - _dt.timedelta(days=int(nw["quiet_days"])), "q1": start})).all())
            for d in older:
                if int(counts.get(d, 0)) <= int(nw["quiet_max_flows"]):
                    acc.new.add(d)
                    acc.new_reason[d] = "quiet before"
        if tids:
            acc.delivered = {r[0] for r in (await db.execute(text(
                "SELECT settlement_tx_id FROM a2a_payment_authorizations WHERE settlement_tx_id = ANY(:t) "
                "UNION SELECT escrow_ref FROM guild_work_orders WHERE escrow_ref = ANY(:t) "
                "UNION SELECT payout_transfer_id FROM guild_work_orders WHERE payout_transfer_id = ANY(:t) "
                "UNION SELECT escrow_ref FROM contracts WHERE escrow_ref = ANY(:t) "
                "UNION SELECT payout_transfer_id FROM contract_milestones WHERE payout_transfer_id = ANY(:t)"),
                {"t": tids})).all() if r[0]}
        return acc

    # 4 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _write(self, db, found: List[sd.Finding]) -> Dict[str, Any]:
        opened = told = 0
        for f in found:
            w = await forensic_findings.upsert(
                db, key=f.key, source="swarm", severity=f.severity, title=f.title, detail=sd.describe(f),
                count=f.count, amount=f.amount, frame=self._registry_id, detector=f.detector,
                detector_version=f.version, window_seconds=f.window_seconds, first_payment_at=f.first_payment_at,
                subject=f.subject, evidence=f.evidence)
            await db.commit()
            opened += int(w.opened)
            if f.severity == "high" and w.status == "open" and (w.opened or w.alerted_at is None):
                if await tell_admins(f"Forensics: {f.title.lower()}", f"{sd.describe(f)} Account: {f.subject}. "
                                     "Shadow finding: nothing was done to the account.", f.key):
                    await forensic_findings.mark_alerted(db, f.key)
                    await db.commit()
                    told += 1
        return {"findings": len(found), "opened": opened, "told": told}

    # 5 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _prune(self, db, now: _dt.datetime, cfg: Dict[str, Any], failed: List[str]) -> None:
        try:
            await db.execute(text(
                "DELETE FROM swarm_flows WHERE id IN (SELECT id FROM swarm_flows WHERE at < :c LIMIT 50000)"),
                {"c": now - _dt.timedelta(days=int(cfg["retention_days"]))})
            await db.execute(text("DELETE FROM swarm_calibration WHERE day < :d"), {"d": now.date() - _dt.timedelta(days=90)})
            await db.commit()
        except Exception as e:  # noqa: BLE001
            await _rollback(db)
            failed.append(f"the prune: {type(e).__name__}")

    async def _set_gauge(self, db) -> None:
        if FINDINGS_OPEN is None:
            return
        try:
            rows = (await db.execute(text(
                "SELECT coalesce(detector, source), severity, count(*) FROM forensic_findings WHERE status = 'open' "
                "GROUP BY 1, 2"))).all()
        except Exception:  # noqa: BLE001
            await _rollback(db)
            return
        now_seen = set()
        for det, sev, n in rows:
            FINDINGS_OPEN.labels(detector=str(det), severity=str(sev)).set(int(n))
            now_seen.add((str(det), str(sev)))
        for det, sev in self._gauge_seen - now_seen:
            FINDINGS_OPEN.labels(detector=det, severity=sev).set(0)
        self._gauge_seen = now_seen | self._gauge_seen


async def _rollback(db) -> None:
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        pass


_singleton: Optional[SwarmScanner] = None


async def start_swarm_scanner() -> None:
    global _singleton
    if _singleton is not None:
        return
    raw = (os.getenv("SWARM_SCANNER_MODE") or "off").strip().lower()
    if raw not in MODES:
        logger.error("[swarm_scanner] SWARM_SCANNER_MODE=%r is not one of %s: it reads as off", raw, ", ".join(MODES))
    _singleton = SwarmScanner()
    if not _singleton._should_run():
        logger.info("[swarm_scanner] off (SWARM_SCANNER_MODE)")
        return
    await _singleton.start()
    logger.info("[swarm_scanner] started in shadow: it records findings and never acts on an account")


async def stop_swarm_scanner() -> None:
    global _singleton
    if _singleton is None:
        return
    await _singleton.stop()
    _singleton = None


def get_swarm_scanner() -> Optional[SwarmScanner]:
    return _singleton
