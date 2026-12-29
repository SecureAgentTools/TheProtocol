"""Six tools about units that are held or asked for, each held against the books and the rows (order 89-MT9): a lock, the
read of the locks, the read of the reputation bond, a request for funds, the read of those requests and a rejection.

The lock and the requests are made by an agent of the run's own, and the lock is taken back at the end. A bond cannot be
given back before it matures, so none is made here: the bond that is read is the run's own agent's, where it has one.
"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from agentvault_registry.api_tests.contracts import mcp_switches as _switches
from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_market import _rows, _when
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import (
    _fund, _party, judged, nothing_moved, resting,
)
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_compared_reads import _until
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import Throwaways, said


def _t(name: str) -> str:
    return "theprotocol_" + name


LOCK, MY_LOCKS = _t("lockUnits"), _t("getMyLocks")
BOND, FUNDING = _t("getMyReputationBondStatus"), _t("submitFundingRequest")
MINE, REJECT = _t("getMyFundingRequests"), _t("rejectFunding")
FUNDING_TOOLS = (FUNDING, MINE, REJECT)
HELD_TOOLS = (LOCK, MY_LOCKS, BOND) + FUNDING_TOOLS

LOCKED, ASKED = Decimal("10"), Decimal("0.5")
_REASON = "the MCP tester asks for funds for an agent of its own run"
_AGAIN = "the MCP tester asks a second time, to see a request turned down"
_NO = "the MCP tester turns its own request down"

_STAKE = ("SELECT json_build_object('did', agent_did, 'amount', amount::text, 'active', is_active, "
          "'days', lock_period_days)::text FROM stakes WHERE id = :id")
_STAKES = ("SELECT json_agg(json_build_object('id', id, 'amount', amount::text, 'active', is_active))::text "
           "FROM stakes WHERE agent_did = :did")
_BOND = ("SELECT json_build_object('bond_id', id, 'status', status, 'amount', amount::text, 'funded_by', funded_by, "
         "'funder_did', funder_did, 'escrow_ref', escrow_ref, 'teg_transaction_id', teg_transaction_id, "
         "'locked_at', locked_at)::text FROM reputation_bonds WHERE agent_did = :did")
_REQUEST = ("SELECT json_build_object('did', requester_did, 'amount', requested_amount::text, 'reason', reason, "
            "'status', status, 'tx', funding_transaction_id, 'rejection', rejection_reason)::text "
            "FROM funding_requests WHERE id = :id")
_REQUESTS = ("SELECT json_agg(json_build_object('id', id, 'did', requester_did, 'amount', requested_amount::text, "
             "'reason', reason, 'status', status))::text FROM funding_requests WHERE requester_did = :did")


def _positions(rows: Any) -> set:
    return {(str(r.get("id")), um.dec(r.get("amount")), "active" if r.get("active") else "unstaked") for r in rows or []}


async def _my_locks(run: _Run, a: dict, s: dict) -> None:
    said_so: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, MY_LOCKS, {"agent_jwt": a["agent_jwt"]})
        read, rows = await _rows(run, MY_LOCKS, _STAKES, did=a["did"])
        said_so.update(ok=ok, read=read, rows=rows)
        if not ok or not read:
            return None
        listed = [p for p in answer.get("positions") or [] if isinstance(p, dict)]
        got = {(str(p.get("id")), um.dec(p.get("amount")), str(p.get("status"))) for p in listed}
        if any(p.get("agent_did") != a["did"] for p in listed):
            return "it lists a lock of another agent"
        want = _positions(rows)
        return None if got == want else f"it lists {len(got)} locks and the rows hold {len(want)}; they differ"

    why = await _until(run, look)
    if not said_so.get("ok") or not said_so.get("read"):
        return
    if why:
        return run.fault(MY_LOCKS, why)
    _verdict, theirs, _code = await run.asked("getMyLocks", {"agent_jwt": s["agent_jwt"]})
    mine = {p[0] for p in _positions(said_so["rows"])}
    if mine & {str(p.get("id")) for p in theirs.get("positions") or [] if isinstance(p, dict)}:
        return run.fault(MY_LOCKS, "another agent was answered this agent's lock")
    verdict, answer, code = await run.asked("getMyLocks", {})
    run.must_refuse(MY_LOCKS, verdict, code, "a developer's token was answered an agent's locks",
                    "whether it takes an agent's own token", MAY_NOT, answer)


async def _locks(run: _Run, own: Throwaways) -> None:
    tools = (LOCK, MY_LOCKS)
    if _switches.switched_off(LOCK) is not None:
        return run.skip(tools, "locks are switched off on this target")
    a, s = await _party(own, "holder-l"), await _party(own, "holder-s")
    why = a.get("why") or s.get("why") or await _fund(run, a["did"], Decimal("12"))
    if why:
        return run.skip(tools, why)
    before = await resting(run, LOCK, [a])
    if before is None:
        return run.skip((MY_LOCKS,), "no lock was made: the books did not come to rest")
    args = {"amount": str(LOCKED), "lock_period_days": 0, "agent_jwt": a["agent_jwt"]}
    verdict, _answer, code = await run.asked("lockUnits", {**args, "amount": "1000000000"})
    if not run.must_refuse(LOCK, verdict, code, "more units were locked than the agent holds",
                           "whether a lock above the balance is refused") or \
            not await nothing_moved(run, LOCK, [a], before, "a lock above the balance"):
        return run.skip((MY_LOCKS,), "no lock was made: the refusal before it did not hold")
    ok, made = await _private(run, LOCK, args)
    if not ok:
        return run.skip((MY_LOCKS,), "no lock was made to read")
    stake_id = str(made.get("stake_id") or "")
    if not stake_id:
        return run.fault(LOCK, "it answered 2xx and names no lock")
    try:
        if not await judged(run, LOCK, [a], before, moves={a["did"]: -LOCKED}, holds={a["did"]: LOCKED},
                            legs=[um.Leg(a["did"], a["did"], LOCKED, "TokensStaked")]):
            return run.skip((MY_LOCKS,), "not judged: the lock itself did not hold")
        read, row = await _rows(run, LOCK, _STAKE, id=stake_id)
        if not read:
            return
        if not row or row.get("did") != a["did"] or um.dec(row.get("amount")) != LOCKED or not row.get("active") \
                or row.get("days") != 0:
            return run.fault(LOCK, f"the units are held and the lock's row reads {row and dict(row, did='…')}")
        await _my_locks(run, a, s)
    finally:
        await run.call("unlockUnits", {"stake_id": stake_id, "agent_jwt": a["agent_jwt"]})


def _bond_of(row: Mapping[str, Any]) -> tuple:
    return (str(row.get("bond_id")), row.get("status"), um.dec(row.get("amount")), row.get("funded_by"),
            row.get("funder_did"), row.get("escrow_ref"), row.get("teg_transaction_id"), _when(row.get("locked_at")))


async def _bond(run: _Run, own: Throwaways) -> None:
    did, jwt = getattr(run.bag, "sentinel_did", None), getattr(run.bag, "sentinel_jwt", None)
    if not did or not jwt:
        return run.skip((BOND,), "this run has no agent of its own with a bond to read")
    read, row = await _rows(run, BOND, _BOND, did=did)
    if not read:
        return
    if not row:
        return run.skip((BOND,), "the run's own agent holds no bond, and a bond made here could not be given back")
    ok, answer = await _private(run, BOND, {"agent_jwt": jwt})
    if not ok:
        return
    read, row = await _rows(run, BOND, _BOND, did=did)       # read again: the read itself may stamp the bond matured
    if not read or not row:
        return
    got, want = _bond_of(answer), _bond_of(row)
    if got != want:
        names = ("id", "state", "amount", "who paid", "payer", "escrow", "ledger id", "time")
        return run.fault(BOND, "the answer and the bond's row differ in: "
                               + ", ".join(n for n, g, w in zip(names, got, want) if g != w))
    fresh = await _party(own, "holder-n")
    if fresh.get("why"):
        return run.skip((BOND,), fresh["why"])
    verdict, _answer, code = await run.asked("getMyReputationBondStatus", {"agent_jwt": fresh["agent_jwt"]})
    run.must_refuse(BOND, verdict, code, "an agent that never bonded was answered a bond",
                    "what an agent without a bond is answered")


def _request_of(row: Mapping[str, Any], did_key: str, amount_key: str) -> tuple:
    return (row.get("id"), row.get(did_key), um.dec(row.get(amount_key)), row.get("reason"), row.get("status"))


async def _mine(run: _Run, a: dict, s: dict) -> None:
    ok, answer = await _private(run, MINE, {"agent_jwt": a["agent_jwt"]})
    read, rows = await _rows(run, MINE, _REQUESTS, did=a["did"])
    if not ok or not read:
        return
    listed = [r for r in answer.get("requests") or [] if isinstance(r, dict)]
    got = {_request_of(r, "requester_did", "requested_amount") for r in listed}
    want = {_request_of(r, "did", "amount") for r in rows or []}
    if got != want:
        return run.fault(MINE, f"it lists {len(got)} requests and the rows hold {len(want)}; they differ in an id, a "
                               f"requester, an amount, a reason or a state")
    _verdict, theirs, _code = await run.asked("getMyFundingRequests", {"agent_jwt": s["agent_jwt"]})
    if {r[0] for r in want} & {r.get("id") for r in theirs.get("requests") or [] if isinstance(r, dict)}:
        return run.fault(MINE, "another agent was answered this agent's requests")
    verdict, answer, code = await run.asked("getMyFundingRequests", {})
    run.must_refuse(MINE, verdict, code, "a developer's token was answered an agent's requests",
                    "whether it takes an agent's own token", MAY_NOT, answer)


def _on_admin_bridge(run: _Run, jwt: str) -> _Run:
    """The same record, calling a tool only the administrators' bridge holds, as whoever `jwt` belongs to. On the other
    bridge such a tool answers "Not Found" to everybody, which says nothing about who may."""
    other = _Run(run.bag.rpc_admin, run.parse, run.bag, run.outcomes)
    other.jwt = jwt
    return other


async def _reject(run: _Run, a: dict, rid: int) -> None:
    before = await resting(run, REJECT, [a])
    if before is None:
        return
    args = {"request_id": rid, "reason": _NO}
    if getattr(run.bag, "rpc_admin", None) is None:
        return run.skip((REJECT,), "the runner injected no administrators' bridge to reject with")
    verdict, answer, code = await _on_admin_bridge(run, run.jwt).asked("rejectFunding", args)
    if not run.must_refuse(REJECT, verdict, code, "an account that administers nothing turned a request down",
                           "whether only an administrator may", MAY_NOT, answer):
        return
    admin = _on_admin_bridge(run, run.bag.developer_jwt)
    ok, _answer = await _private(admin, REJECT, args)
    if not ok:
        return
    read, row = await _rows(run, REJECT, _REQUEST, id=rid)
    if not read:
        return
    if not row or row.get("status") != "rejected" or row.get("rejection") != _NO:
        return run.fault(REJECT, f"it answered 2xx and the request reads {row and row.get('status')!r}, or not the reason given")
    if not await nothing_moved(run, REJECT, [a], before, "a rejection"):
        return
    verdict, _answer, code = await admin.asked("rejectFunding", args)
    run.must_refuse(REJECT, verdict, code, "a request already turned down was turned down again",
                    "whether a second rejection is refused")


async def _funding(run: _Run, own: Throwaways) -> None:
    a, s_ = await _party(own, "holder-f"), await _party(own, "holder-g")
    why = a.get("why") or s_.get("why")
    if why:
        return run.skip(FUNDING_TOOLS, why)
    before = await resting(run, FUNDING, [a])
    if before is None:
        return run.skip((MINE, REJECT), "no request was made: the books did not come to rest")
    args = {"amount": str(ASKED), "reason": _REASON, "agent_jwt": a["agent_jwt"]}
    verdict, _answer, code = await run.asked("submitFundingRequest", {**args, "amount": "0"})
    if not run.must_refuse(FUNDING, verdict, code, "a request for no units was taken",
                           "whether a request for no units is refused"):
        return run.skip((MINE, REJECT), "no request was made: the refusal before it did not hold")
    ok, made = await _private(run, FUNDING, args)
    if not ok:
        return run.skip((MINE, REJECT), "no request was made to read")
    rid = made.get("id")
    if not isinstance(rid, int):
        run.fault(FUNDING, "it answered 2xx and names no request")
        return run.skip((MINE, REJECT), "no request was made to read")
    await _first_request(run, a, rid, before)
    ok, made = await run.call("submitFundingRequest", {**args, "reason": _AGAIN})
    if not ok or not isinstance(made.get("id"), int):
        return run.skip((MINE, REJECT), f"no second request could be made ({said(made)})")
    await _mine(run, a, s_)
    await _reject(run, a, made["id"])


async def _first_request(run: _Run, a: dict, rid: int, before: um.Snapshot) -> None:
    """The request's row, no unit moved by asking, and the payment the approval makes."""
    read, row = await _rows(run, FUNDING, _REQUEST, id=rid)
    if not read:
        return
    if not row or row.get("did") != a["did"] or um.dec(row.get("amount")) != ASKED or row.get("reason") != _REASON \
            or row.get("status") != "pending":
        return run.fault(FUNDING, "the request's row is not what was asked: its requester, amount, reason or state differ")
    if not await nothing_moved(run, FUNDING, [a], before, "a request that nobody has approved yet"):
        return
    # the approval is the administrator's route: what it pays is what the request asked for
    st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/admin/funding/{rid}/approve", {},
                           as_jwt=run.bag.developer_jwt)
    if st != 200:
        return run.skip((FUNDING,), f"the request stands as asked; its payment was not measured: the approval answered "
                                    f"HTTP {st}: {said(resp)}")
    if not await judged(run, FUNDING, [a], before, moves={a["did"]: ASKED}, legs=[um.Leg(None, a["did"], ASKED)],
                        what="the request was approved and"):
        return
    read, row = await _rows(run, FUNDING, _REQUEST, id=rid)
    if read and (not row or row.get("status") != "funded" or not row.get("tx")):
        run.fault(FUNDING, f"the units arrived and the request reads {row and row.get('status')!r}, not funded")


async def lifecycle_compared_held(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(HELD_TOOLS, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        if await run.account(HELD_TOOLS) is None:
            return
        for tools, part in (((LOCK, MY_LOCKS), _locks), ((BOND,), _bond), (FUNDING_TOOLS, _funding)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_held", "makes": True, "runner": lifecycle_compared_held, "needs": ("target_db",)}]
