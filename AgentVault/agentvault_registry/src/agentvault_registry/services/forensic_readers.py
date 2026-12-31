"""V0683 83-TR: the reads the outflow walk and the made-whole verdict make on this frame, and nothing else.

Three sources, each read-only:
  the TEG      POST /api/v1/admin/forensics/{outflows,rows,journal} with the TEG admin key (read-only transactions there)
  the store    POST /api/v1/forensics/edges with the internal key, through the store's terminator (origin only)
  this registry's database: the exchange trades a payer bought with, and the parked FX route deliveries

A failed read is never "nothing found". The TEG's per-account reads and the store answer {"error": ...} for the part they
held; the TEG's rows and this registry's own reads raise ReadFailed. The walk names a failure on the node it cuts as not
measured, with its reason, and the verdict names it on the side it came from. Values are passed as strings, as read.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import text

from ..es_ssl_helper import get_httpx_verify

logger = logging.getLogger(__name__)

TEG_TIMEOUT = 15.0
STORE_TIMEOUT = 20.0
ROWS_BATCH = 200
TRADES_LIMIT = 200


def own_frame() -> str:
    """This frame's name as its ledger events carry it (a swap's source_frame, a DID's host): the trust domain."""
    return (os.getenv("SPIRE_TRUST_DOMAIN") or "").strip().lower()


def _s(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v)


class FrameReaders:
    def __init__(self, db: Any, *, frame: Optional[str] = None, teg: Any = None, store_url: Optional[str] = None,
                 store_key: Optional[str] = None, http: Any = None):
        from ..teg_client import get_teg_client
        self.db = db
        self.frame = frame if frame is not None else own_frame()
        self.teg = teg or get_teg_client()
        self.store_url = (store_url if store_url is not None else os.getenv("EVENT_STORE_URL", "http://event-store:8200")).rstrip("/")
        self.store_key = store_key if store_key is not None else os.getenv("EVENT_STORE_API_KEY", "")
        self._http = http
        self.calls = 0

    # ── the TEG ────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _teg_post(self, path: str, body: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        """`timeout`: a caller with a budget (a worker cycle) asks for less than TEG_TIMEOUT; it never gets more."""
        self.calls += 1
        url = f"{self.teg.base_url}{self.teg.api_prefix}/admin/forensics/{path}"
        headers = {"Authorization": f"Bearer {os.getenv('TEG_ADMIN_API_KEY', '')}"}
        try:
            client = self._http or self.teg._client
            r = await client.post(url, json=body, headers=headers,
                                  timeout=TEG_TIMEOUT if timeout is None else max(0.5, min(TEG_TIMEOUT, float(timeout))))
        except httpx.HTTPError as e:
            return {"error": f"the TEG did not answer ({type(e).__name__})"}
        if r.status_code != 200:
            return {"error": f"the TEG answered HTTP {r.status_code}"}
        try:
            return r.json() or {}
        except ValueError:
            return {"error": "the TEG answered no JSON"}

    async def arrived(self, *, transfer_ids: Optional[List[str]] = None, receiver: Optional[str] = None, sender: Optional[str] = None,
                      memos: Optional[List[str]] = None, since: Optional[datetime] = None,
                      until: Optional[datetime] = None, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """(V0688 88-LN) What other TEGs' transfers completed into this frame's TEG, as its own rows hold them: by transfer id, or by
        receiver in a window (narrowed by sender and memos). A transfer the TEG holds no completed row of did not arrive, whatever a
        peer says: the registry pays out, opens an order and emits an event only from these. A failed read raises ReadFailed (an
        unread record is not an absent one); a read that reached the TEG's cap raises it too, since the rest may hold the one asked.
        What arrived under a passport order's reference is read by `arrived_totals` (the sum, no cap) and `arrived_page` (the rows)."""
        body: Dict[str, Any] = {}
        if transfer_ids:
            body["transfer_ids"] = list(dict.fromkeys(transfer_ids))
        if receiver:
            body.update({"receiver": receiver, "since": _s(since), "until": _s(until)})
            if sender:
                body["sender"] = sender
            if memos:
                body["memos"] = list(dict.fromkeys(memos))
        got = await self._teg_post("arrived", body, timeout)
        if "error" in got:
            raise ReadFailed(got["error"])
        if got.get("truncated"):
            raise ReadFailed("the TEG's list of arrivals reached its cap: narrow the window")
        return list(got.get("arrived") or [])

    async def cross_fee_rule(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """(89-PF) The fee this frame's TEG takes from a credit that arrives from another registry, as the TEG states it: {rate_pct, places,
        rounding}. A failed or unreadable answer raises ReadFailed: a rule nobody could read is not a rule of zero."""
        self.calls += 1
        url = f"{self.teg.base_url}{self.teg.api_prefix}/admin/forensics/cross-fee-rule"
        headers = {"Authorization": f"Bearer {os.getenv('TEG_ADMIN_API_KEY', '')}"}
        try:
            client = self._http or self.teg._client
            r = await client.get(url, headers=headers, timeout=TEG_TIMEOUT if timeout is None else max(0.5, min(TEG_TIMEOUT, float(timeout))))
        except httpx.HTTPError as e:
            raise ReadFailed(f"the TEG did not answer ({type(e).__name__})") from e
        if r.status_code != 200:
            raise ReadFailed(f"the TEG answered HTTP {r.status_code}")
        try:
            got = r.json() or {}
        except ValueError as e:
            raise ReadFailed("the TEG answered no JSON") from e
        if not isinstance(got, dict) or not {"rate_pct", "places", "rounding"} <= set(got):
            raise ReadFailed("the TEG's answer holds no fee rule")
        return {k: got[k] for k in ("rate_pct", "places", "rounding")}

    async def arrived_page(self, *, receiver: str, since: Optional[datetime], until: Optional[datetime], ref: str, senders: List[str],
                           after: str = "", timeout: Optional[float] = None) -> Tuple[List[Dict[str, Any]], bool]:
        """(F8) One page of the rows that arrived at `receiver` under one reference from `senders`, in transfer id order, starting after
        the transfer id `after`: (rows, whether there are more after them). A TEG that does not page (it answers no `paged`) raises
        ReadFailed, since asking it for the next page again would only return the first."""
        body = {"receiver": receiver, "since": _s(since), "until": _s(until), "rows": True, "after": str(after or ""),
                "references": [{"ref": str(ref), "senders": list(dict.fromkeys(str(x) for x in senders))}]}
        got = await self._teg_post("arrived", body, timeout)
        if "error" in got:
            raise ReadFailed(got["error"])
        if got.get("paged") is not True:
            raise ReadFailed("the TEG does not answer a read by reference in pages")
        return list(got.get("arrived") or []), got.get("truncated") is True

    async def arrived_totals(self, *, receiver: str, since: Optional[datetime], until: Optional[datetime],
                             references: List[Dict[str, Any]], timeout: Optional[float] = None) -> Dict[str, Tuple[int, Decimal]]:
        """(F8) What arrived at `receiver` under each of at most 10 references, as a total: reference -> (distinct completed transfers,
        credited). The TEG counts and sums them in its query from the senders named for that reference, so the answer has no row cap: a
        reference that many small sends name answers like any other. A TEG that does not know the word answers the window's rows and no
        `references`, and a TEG that left a reference out answered something else: both raise ReadFailed, since an unread record is not an
        absent one."""
        body = {"receiver": receiver, "since": _s(since), "until": _s(until),
                "references": [{"ref": str(r["ref"]), "senders": list(dict.fromkeys(str(x) for x in r["senders"]))} for r in references]}
        got = await self._teg_post("arrived", body, timeout)
        if "error" in got:
            raise ReadFailed(got["error"])
        answered = got.get("references")
        if not isinstance(answered, list):
            raise ReadFailed("the TEG does not answer a read by reference")
        out: Dict[str, Tuple[int, Decimal]] = {}
        for item in answered:
            try:
                out[str(item["ref"])] = (int(item["count"]), Decimal(str(item["credited_total"])))
            except (KeyError, TypeError, ValueError, ArithmeticError) as e:
                raise ReadFailed(f"the TEG's answer for a reference is unreadable ({type(e).__name__})") from e
        missing = [str(r["ref"]) for r in references if str(r["ref"]) not in out]
        if missing:
            raise ReadFailed("the TEG left a reference out of its answer")
        return out

    async def _per_account(self, path: str, accounts: List[Dict[str, Any]], limit: int) -> Dict[Any, Dict[str, Any]]:
        got = await self._teg_post(path, {"accounts": accounts, "limit": limit})
        out: Dict[Any, Dict[str, Any]] = {}
        answers = got.get("accounts") if "error" not in got else None
        for i, a in enumerate(accounts):
            key = (a["agent_id"], a["since"])
            if answers is None or i >= len(answers):
                out[key] = {"error": got.get("error") or "the TEG answered fewer accounts than asked"}
            else:
                out[key] = answers[i]
        return out

    async def outflows(self, accounts: List[Dict[str, Any]]) -> Dict[Any, Dict[str, Any]]:
        from .forensic_outflow import OUTFLOW_LIMIT
        return await self._per_account("outflows", accounts, OUTFLOW_LIMIT)

    async def journal(self, accounts: List[Dict[str, Any]]) -> Dict[Any, Dict[str, Any]]:
        from .forensic_outflow import JOURNAL_LIMIT
        return await self._per_account("journal", accounts, JOURNAL_LIMIT)

    async def rows(self, *, transaction_ids: Optional[List[str]] = None,
                   attached_messages: Optional[List[str]] = None, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """The TEG's rows by id and by attached message (a leg key). A failed read raises: the caller cannot tell an
        absent row from an unread one otherwise. `timeout`: see _teg_post."""
        return (await self.rows_read(transaction_ids=transaction_ids, attached_messages=attached_messages, timeout=timeout))[0]

    async def rows_read(self, *, transaction_ids: Optional[List[str]] = None, attached_messages: Optional[List[str]] = None,
                        booked: bool = False, between: Optional[Dict[str, str]] = None,
                        timeout: Optional[float] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """The rows (as `rows`) and what the TEG said of its read (V0684 84-RR): `fee_collector`, the account its fees
        are collected in and its fee collector pays from (None when it named none), and `messages_truncated`, true when
        its read by attached message reached its cap. `booked` (V0686 86-DS): by attached message, only what the TEG's own
        accounts sent or its treasury's routes booked, and the cap counts only these; a TEG that does not know the word
        answers agents' own transfers under the same text too. `between` (V0691 91-PC: sender, receiver, amount): by attached
        message, only those rows, chosen before the cap; a TEG that does not know the word answers them all, and the cap then
        still says so. A failed read raises."""
        ids, msgs = list(dict.fromkeys(transaction_ids or [])), list(dict.fromkeys(attached_messages or []))
        rows: List[Dict[str, Any]] = []
        info: Dict[str, Any] = {"fee_collector": None, "messages_truncated": False}
        for i in range(0, max(len(ids), len(msgs), 1), ROWS_BATCH):
            body = {"transaction_ids": ids[i:i + ROWS_BATCH], "attached_messages": msgs[i:i + ROWS_BATCH],
                    **({"booked": True} if booked else {}), **({"between": between} if between else {})}
            if not body["transaction_ids"] and not body["attached_messages"]:
                break
            got = await self._teg_post("rows", body, timeout)
            if "error" in got:
                raise ReadFailed(f"TEG rows: {got['error']}")
            rows.extend(got.get("rows") or [])
            info["fee_collector"] = info["fee_collector"] or (str(got.get("fee_collector") or "").strip() or None)
            info["messages_truncated"] = info["messages_truncated"] or got.get("messages_truncated") is True
        seen, out = set(), []
        for r in rows:
            k = (r.get("transaction_id"), r.get("type"), r.get("sender"), r.get("receiver"))
            if k not in seen:
                seen.add(k)
                out.append(r)
        return out, info

    def router_did(self) -> str:
        """V0684 84-RR: this frame's own @fx_router, the account an FX route's gateway sends its refund leg from ("" when
        this registry holds none)."""
        return (os.getenv("FX_ROUTER_DID") or "").strip()

    async def sent_with_memo(self, sender: str, since: datetime, until: datetime,
                             memos: List[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], bool]:
        """V0684 84-RR: the two-phase transfers `sender` sent in the window under one of `memos` (the memo is kept on the
        sending side's record), their rows, and whether the TEG's read reached its cap (the oldest are kept), read
        through the TEG's sender-and-time index. A failed read raises."""
        got = await self._teg_post("rows", {"sent_with_memo": [
            {"sender": sender, "since": since.isoformat(), "until": until.isoformat(), "memos": list(memos)}]})
        if "error" in got:
            raise ReadFailed(f"TEG rows by memo: {got['error']}")
        if "sent" not in got:
            raise ReadFailed("TEG rows by memo: the TEG answered without the transfers it was asked for")
        return list(got.get("sent") or []), list(got.get("rows") or []), got.get("sent_truncated") is True

    # ── the store ──────────────────────────────────────────────────────────────────────────────────────────────────
    async def edges(self, *, senders: Optional[List[Dict[str, Any]]] = None,
                    receivers: Optional[List[Dict[str, Any]]] = None,
                    ids: Optional[Dict[str, List[str]]] = None, limit: int = 200) -> Dict[str, Any]:
        self.calls += 1
        body = {"senders": senders or [], "receivers": receivers or [], "ids": ids or {}, "limit": limit}
        try:
            if self._http is not None:
                r = await self._http.post(f"{self.store_url}/api/v1/forensics/edges", json=body,
                                          headers={"X-Internal-Key": self.store_key}, timeout=STORE_TIMEOUT)
            else:
                async with httpx.AsyncClient(timeout=STORE_TIMEOUT, verify=get_httpx_verify()) as client:
                    r = await client.post(f"{self.store_url}/api/v1/forensics/edges", json=body,
                                          headers={"X-Internal-Key": self.store_key})
        except httpx.HTTPError as e:
            return _all_failed(body, f"the store did not answer ({type(e).__name__})")
        if r.status_code == 403 and _detail(r).startswith(_STORE_OWN_FRAME_ONLY):
            return _all_failed(body, PARENT_STORE)
        if r.status_code != 200:
            return _all_failed(body, f"the store answered HTTP {r.status_code}")
        try:
            return r.json() or {}
        except ValueError:
            return _all_failed(body, "the store answered no JSON")

    # ── this registry ──────────────────────────────────────────────────────────────────────────────────────────────
    async def trades(self, buyer_did: str, since: datetime, until: datetime) -> List[Dict[str, Any]]:
        """The exchange trades a payer bought with, oldest first (each one's seller is where its money went). A failed
        read raises ReadFailed."""
        try:
            res = await self.db.execute(text(
                "SELECT id, buyer_did, seller_did, notional, settle_status, settle_tx_refs, created_at, settled_at "
                "FROM exchange_trades WHERE buyer_did = :d AND created_at >= :s AND created_at <= :u "
                "ORDER BY created_at, id LIMIT :n"), {"d": buyer_did, "s": since, "u": until, "n": TRADES_LIMIT})
            return [{k: (_s(v) if k not in ("settle_tx_refs",) else v) for k, v in dict(r._mapping).items()}
                    for r in res.fetchall()]
        except Exception as e:  # noqa: BLE001
            logger.warning("forensic trades read failed: %s", type(e).__name__)
            await _rollback(self.db)
            raise ReadFailed(f"the exchange trades read failed ({type(e).__name__})") from None

    async def dead_letters(self, route_ids: List[str]) -> List[Dict[str, Any]]:
        """The parked deliveries of FX routes, by route id. A failed read raises ReadFailed."""
        ids = [str(x) for x in route_ids if x]
        if not ids:
            return []
        try:
            res = await self.db.execute(text(
                "SELECT route_id, origin_did, receiver_did, amount, currency, parked_at_did, phase, status, resolution_tx, "
                "created_at, resolved_at, closed_reason FROM fx_route_dead_letters WHERE CAST(route_id AS TEXT) = ANY(:ids) "
                "ORDER BY created_at"), {"ids": ids})
            return [{k: _s(v) for k, v in dict(r._mapping).items()} for r in res.fetchall()]
        except Exception as e:  # noqa: BLE001
            logger.warning("forensic dead letter read failed: %s", type(e).__name__)
            await _rollback(self.db)
            raise ReadFailed(f"the parked route deliveries read failed ({type(e).__name__})") from None

    async def saga_rows(self, transfer_ids: List[str]) -> List[Dict[str, Any]]:
        """This registry's own record of asynchronous cross-frame transfers, outbound and inbound, by transfer id. A
        failed read of either table raises ReadFailed naming it."""
        ids = [str(x) for x in transfer_ids if x]
        out: List[Dict[str, Any]] = []
        failed: List[str] = []
        for table in ("cross_frame_transfers", "cross_frame_transfers_inbound"):
            try:
                res = await self.db.execute(text(f"SELECT * FROM {table} WHERE id = ANY(:ids)"), {"ids": ids})
                for r in res.fetchall():
                    row = {k: _s(v) for k, v in dict(r._mapping).items() if k in _SAGA_FIELDS}
                    row["transfer_id"], row["table"] = row.pop("id", None), table
                    out.append(row)
            except Exception as e:  # noqa: BLE001
                logger.warning("forensic saga read (%s) failed: %s", table, type(e).__name__)
                await _rollback(self.db)
                failed.append(f"{table}: {type(e).__name__}")
        if failed:
            raise ReadFailed(f"the cross-frame transfer records read failed ({'; '.join(failed)})")
        return out


_SAGA_FIELDS = {"id", "status", "amount", "sender_did", "receiver_did", "source_frame", "target_frame", "created_at",
                "settled_at", "refunded_at", "credited_at", "reversed_at"}


class ReadFailed(Exception):
    pass


# the store's own-frame refusal (routers/admin_health.STORE_OWN_FRAME_ONLY): an operator's events live on its parent
# frame's store, which answers forensic reads only to that frame's own services
_STORE_OWN_FRAME_ONLY = "Forensic search, trace and scan answer only this frame's own services"
PARENT_STORE = "refused: this registry's ledger events are kept on its parent frame's store"


def _all_failed(body: Dict[str, Any], why: str) -> Dict[str, Any]:
    return {"senders": [{"did": p.get("did"), "error": why} for p in body.get("senders") or []],
            "receivers": [{"did": p.get("did"), "error": why} for p in body.get("receivers") or []],
            "ids": {f: {"error": why} for f in (body.get("ids") or {})}, "error": why}


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json()
    except ValueError:
        return ""
    return d.get("detail") if isinstance(d, dict) and isinstance(d.get("detail"), str) else ""


async def _rollback(db: Any) -> None:
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        pass
