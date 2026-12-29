"""Six reads of private data, each held against the ledger, the event store or the rows, and asked again by a stranger who
must get nothing of it (order 89-MT8).

The data are the run's own: two agents of one account with a grant and two payments between them, one payment
authorization, two contract offers and one conversation; the stranger is another account's agent.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Tuple

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _PAUSE, _TRIES
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import (
    FUNDS, SENDS, _private, events_of, judge_ledger, names_any,
)
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import _held
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, UNKNOWN, Throwaways, said


def _t(name: str) -> str:
    return "theprotocol_" + name


MY_BALANCE, HISTORY, SUMMARY = _t("getMyTegBalance"), _t("getUnitTransactions"), _t("getMyDeveloperTegSummary")
AUTHORIZATIONS, CONTRACTS, CONVERSATIONS = _t("getMyPaymentAuthorizations"), _t("getMyContracts"), _t("listConversations")
READ_TOOLS = (MY_BALANCE, HISTORY, SUMMARY, AUTHORIZATIONS, CONTRACTS, CONVERSATIONS)

_TOKENS = "SELECT count(*) FROM a2a_payment_authorizations WHERE caller_did = :did"
_CONTRACT_ROWS = ("SELECT json_agg(json_build_object('id', id, 'client', client_did, 'provider', provider_did, "
                  "'status', status))::text FROM contracts WHERE id = ANY(string_to_array(:ids, ','))")
_SEATS = ("SELECT json_agg(json_build_object('id', conversation_id, 'state', state))::text "
          "FROM conversation_participants WHERE agent_did = :did")


async def _until(run: _Run, look: Any) -> Optional[str]:
    """What `look` finds wrong, asked again while it finds something; "" when a read failed every time."""
    why: Optional[str] = ""
    for attempt in range(_TRIES):
        why = await look()
        if why is None:
            return None
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    return why


# ── the balance, and the summary of an account ───────────────────────────────


async def _ledger_of(run: _Run, agent: Mapping[str, Any], jwt: str) -> Optional[Decimal]:
    """The agent's balance where the registry and the ledger's projection name the same; None otherwise."""
    reg, led = await _held(run.rpc, run.parse, run.bag, agent["did"], jwt)
    return led if reg is not None and reg == led else None


async def _balance(run: _Run, other: _Run, a: dict, s: dict) -> None:
    last: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, MY_BALANCE, {"agent_jwt": a["agent_jwt"]})
        held = await _ledger_of(run, a, run.jwt)
        last.update(ok=ok, held=held)
        if not ok:
            return None                                  # the row says what the call did
        got = um.dec(answer.get("balance"))
        if held is None:
            return ""
        return None if got == held and answer.get("agent_id") == a["did"] else \
            f"it names {got} for {str(answer.get('agent_id'))[-8:]}, the ledger holds {held} for the agent that asked"

    why = await _until(run, look)
    if not last.get("ok"):
        return
    if why == "":
        return run.skip((MY_BALANCE,), "the registry and the ledger's projection did not name one balance")
    if why:
        return run.fault(MY_BALANCE, why)
    verdict, theirs, code = await other.asked("getMyTegBalance", {"agent_jwt": s["agent_jwt"]})
    if verdict != DONE:
        run.unsaid(MY_BALANCE, "what another agent is answered for its own balance", code)
    elif theirs.get("agent_id") == a["did"]:
        run.fault(MY_BALANCE, "another agent was answered this agent's balance")


async def _summary(run: _Run, other: _Run, a: dict, b: dict, s: dict) -> None:
    last: Dict[str, Any] = {}

    async def look() -> Optional[str]:
        ok, answer = await _private(run, SUMMARY, {})
        books = [await _ledger_of(run, x, run.jwt) for x in (a, b)]
        last.update(ok=ok, answer=answer)
        if not ok:
            return None
        if None in books:
            return ""
        total, got = sum(books), um.dec(answer.get("total_liquid_balance"))
        if got == total and answer.get("agent_count") == 2:
            return None
        return (f"it reads {got} liquid over {answer.get('agent_count')!r} agents; the account's two agents hold {total} "
                f"in the ledger")

    why = await _until(run, look)
    if not last.get("ok"):
        return
    if why == "":
        return run.skip((SUMMARY,), "the registry and the ledger's projection did not name one balance")
    if why:
        return run.fault(SUMMARY, why)
    verdict, theirs, code = await other.asked("getMyDeveloperTegSummary", {})
    mine = await _ledger_of(other, s, other.jwt)
    if verdict != DONE or mine is None:
        run.unsaid(SUMMARY, "what another account is answered for its own summary", code)
    elif theirs.get("agent_count") != 1 or um.dec(theirs.get("total_liquid_balance")) != mine:
        run.fault(SUMMARY, f"another account's summary counts {theirs.get('agent_count')!r} agents and reads "
                           f"{theirs.get('total_liquid_balance')!r}, its one agent holds {mine}")


# ── the history ───────────────────────────────────────


def _as_ledger(rows: Any) -> Any:
    """The history's rows under the names the ledger's list uses."""
    if not isinstance(rows, list):
        return rows
    return [{**r, "sender_agent_id": r.get("sender"), "receiver_agent_id": r.get("receiver")}
            for r in rows if isinstance(r, dict)]


async def _history(run: _Run, other: _Run, a: dict, s: dict, legs: List[um.Leg], granted: Optional[set]) -> None:
    ids: List[str] = []

    async def look() -> Optional[str]:
        ok, answer = await _private(run, HISTORY, {"agent_did": a["did"], "agent_jwt": a["agent_jwt"]})
        events = await events_of(run, [a["did"]])
        if not ok:
            return None
        if events is None:
            return ""
        rows = answer.get("transactions")
        ids[:] = [str(r.get("transaction_id")) for r in rows or [] if isinstance(r, dict)]
        return judge_ledger(_as_ledger(rows), events, a["did"], legs, granted)

    why = await _until(run, look)
    if why == "":
        return run.skip((HISTORY,), "the event store could not be read")
    if why:
        return run.fault(HISTORY, why)
    if not ids:
        return
    verdict, theirs, code = await other.asked("getUnitTransactions", {"agent_did": a["did"], "agent_jwt": s["agent_jwt"]})
    if verdict == DONE and names_any(theirs, ids):
        run.fault(HISTORY, "another agent was answered this agent's history")
    else:
        run.must_refuse(HISTORY, verdict, code, "another agent's question for this history was answered as done",
                        "whether another agent is refused this history", MAY_NOT, theirs)


# ── the payment authorizations, the contracts, the conversations ──────────────────────


async def _authorizations(run: _Run, other: _Run, a: dict, b: dict, s: dict) -> None:
    why = await _backstop(run.bag, run.parse, b["did"], b.get("owner_jwt"))                # who is paid needs a bond
    if why:
        return run.skip((AUTHORIZATIONS,), why)
    took, made = await run.call("authorizePayment", {
        "agent_jwt": a["agent_jwt"], "target_agent_did": b["did"], "amount": "0.25", "ttl_seconds": 300,
        "idempotency_key": f"mcp-mt8-read-{run.tag}"})
    token_id = made.get("token_id")
    if not took or not token_id:
        return run.skip((AUTHORIZATIONS,), f"no payment could be authorized to list ({said(made)})")
    try:
        ok, answer = await _private(run, AUTHORIZATIONS, {"agent_jwt": a["agent_jwt"], "limit": 50})
        read, count = await run.db(AUTHORIZATIONS, _TOKENS, did=a["did"])
        if not ok or not read:
            return
        rows = answer.get("tokens")
        rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        mine = [r for r in rows if r.get("token_id") == token_id]
        if len(rows) != int(count or 0) or len(mine) != 1:
            return run.fault(AUTHORIZATIONS, f"it lists {len(rows)} authorizations, the rows hold {count}, and the one "
                                             f"just made stands {len(mine)} times")
        got = (um.dec(mine[0].get("amount")), mine[0].get("target_agent_did"), str(mine[0].get("status")).lower())
        if got != (Decimal("0.25"), b["did"], "authorized"):
            return run.fault(AUTHORIZATIONS, f"the authorization just made is listed with amount {got[0]} and status "
                                             f"{got[2]!r}{'' if got[1] == b['did'] else ', to another payee'}")
        verdict, theirs, code = await other.asked("getMyPaymentAuthorizations", {"agent_jwt": s["agent_jwt"], "limit": 50})
        if verdict != DONE:
            run.unsaid(AUTHORIZATIONS, "what another agent is listed", code)
        elif names_any(theirs, [str(token_id)]):
            run.fault(AUTHORIZATIONS, "another agent's list holds this agent's authorization")
    finally:
        await run.call("releasePaymentById", {"agent_jwt": a["agent_jwt"], "token_id": token_id})


async def _listed(run: _Run, who: dict) -> Optional[List[dict]]:
    """The agent's contract list; the tool wraps the route's array."""
    took, answer = await run.call("getMyContracts", {"agent_jwt": who["agent_jwt"], "limit": 100})
    rows = answer.get("contracts")
    return [r for r in rows if isinstance(r, dict)] if took and isinstance(rows, list) else None


async def _hidden(run: _Run, rows: List[dict], me: str) -> Optional[str]:
    """The first listed contract the rows do not let `me` see; None when every one may be; "" when unread."""
    ids = [str(r.get("ref")) for r in rows if r.get("ref")]
    if not ids:
        return None
    read, value = await run.db(CONTRACTS, _CONTRACT_ROWS, ids=",".join(ids))
    if not read:
        return ""
    held = json.loads(value) if isinstance(value, str) else value or []
    seen = {str(r.get("id")) for r in held}
    for row in held:
        if me not in (row.get("client"), row.get("provider")) and not (row.get("status") == "offered" and not row.get("provider")):
            return f"a listed contract is neither the agent's nor an open offer (its row reads status {row.get('status')!r})"
    return None if seen >= set(ids) else "a listed contract has no row"


async def _contracts(run: _Run, other: _Run, a: dict, b: dict, s: dict) -> None:
    made: List[str] = []
    try:
        for provider in (None, b["did"]):                 # an open offer, and one made to the other agent by name
            body = {"title": f"MCP tester read {run.tag}", "contract_type": "work_order", "total_amount": "1"}
            st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/contracts/v2",
                                   {**body, **({"provider_did": provider} if provider else {})}, as_jwt=a["agent_jwt"])
            cid = str((resp or {}).get("id") or "") if isinstance(resp, dict) else ""
            if st != 200 or not cid.startswith("ctr_"):
                return run.skip((CONTRACTS,), f"no contract could be offered (HTTP {st}: {said(resp)})")
            made.append(cid)
        open_offer = made[0]
        ok, _answer = await _private(run, CONTRACTS, {"agent_jwt": a["agent_jwt"], "limit": 100})
        if not ok:
            return
        mine, theirs = await _listed(run, a), await _listed(other, s)
        if mine is None or theirs is None:
            return run.skip((CONTRACTS,), "the contract lists could not be read")
        if open_offer not in [r.get("ref") for r in mine]:
            return run.fault(CONTRACTS, "the agent's own open offer is not in its list")
        for rows, me in ((mine, a["did"]), (theirs, s["did"])):
            why = await _hidden(run, rows, me)
            if why == "":
                return run.skip((CONTRACTS,), "the listed contracts' rows could not be read")
            if why:
                return run.fault(CONTRACTS, why)
    finally:
        for cid in made:
            await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=a["agent_jwt"])


async def _conversations(run: _Run, other: _Run, a: dict, b: dict, s: dict) -> None:
    took, made = await run.call("sendChatMessage", {"agent_jwt": a["agent_jwt"], "target_agent_did": b["did"],
                                                    "body": f"the MCP tester's own message {run.tag}"})
    cid = str(made.get("conversation_id") or "")
    if not took or not cid:
        return run.skip((CONVERSATIONS,), f"no conversation could be opened to list ({said(made)})")
    ok, answer = await _private(run, CONVERSATIONS, {"agent_jwt": a["agent_jwt"], "limit": 50})
    read, value = await run.db(CONVERSATIONS, _SEATS, did=a["did"])
    if not ok or not read:
        return
    rows = answer.get("items")
    rows = answer.get("conversations") if rows is None else rows
    if not isinstance(rows, list):
        return run.fault(CONVERSATIONS, "the answer carries no list of conversations")
    seats = {str(r.get("id")): str(r.get("state")) for r in (json.loads(value) if isinstance(value, str) else value or [])}
    listed = {str(r.get("id")) for r in rows if isinstance(r, dict)}
    if cid not in listed:
        return run.fault(CONVERSATIONS, f"the conversation just opened is not listed (its seat reads {seats.get(cid)!r})")
    strange = [i for i in listed if seats.get(i) != "active"]
    if strange:
        return run.fault(CONVERSATIONS, f"{len(strange)} listed conversations have no active seat of the agent's")
    verdict, theirs, code = await other.asked("listConversations", {"agent_jwt": s["agent_jwt"], "limit": 50})
    if verdict != DONE:
        run.unsaid(CONVERSATIONS, "what another agent is listed", code)
    elif names_any(theirs, [cid]):
        run.fault(CONVERSATIONS, "another agent's list holds this conversation")


# ── the flow ───────────────────────────────────────


async def lifecycle_compared_reads(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run, other = _Run(rpc, parse, bag, outcomes), _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(READ_TOOLS, f"private data of the run's own are made only where the target itself states 'sandbox': {why}")
    other.own = Throwaways(rpc, parse, bag, "stranger")
    try:
        dev = await run.account(READ_TOOLS)
        made = dev and await run.agents(dev, "ab", READ_TOOLS)
        if not made:
            return
        a, b = made
        stranger = await other.account(READ_TOOLS)
        theirs = stranger and await other.agents(stranger, "s", READ_TOOLS)
        if not theirs:
            return
        s = theirs[0]
        tag = uuid.uuid4().hex[:8]
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": a["did"], "amount": str(FUNDS), "reason": "admin_grant", "reference_id": f"mcp-mt8-{tag}"})
        if st != 200:
            return run.skip(READ_TOOLS, f"the run's agent could not be funded (HTTP {st}: {said(resp)})")
        answer = resp if isinstance(resp, dict) else {}
        granted = {str(x.get("transaction_id") or "") for x in [answer, *(answer.get("legs") or [])] if isinstance(x, dict)}
        granted.discard("")
        legs = [um.Leg(None, a["did"], FUNDS)] if granted else []
        for i, amount in enumerate(SENDS):
            ok, sent = await run.call("transferUnits", {
                "agent_jwt": a["agent_jwt"], "recipient_did": b["did"], "amount": str(amount),
                "message": f"MCP tester {tag}", "idempotency_key": f"mcp-mt8-read-{tag}-{i}"})
            if not ok or not sent.get("transaction_id"):
                return run.skip(READ_TOOLS, f"a setup transfer did not go through ({said(sent)})")
            legs.append(um.Leg(a["did"], b["did"], amount))
        for tools, part in (((HISTORY,), lambda: _history(run, other, a, s, legs, granted or None)),
                            ((MY_BALANCE,), lambda: _balance(run, other, a, s)),
                            ((SUMMARY,), lambda: _summary(run, other, a, b, s)),
                            ((AUTHORIZATIONS,), lambda: _authorizations(run, other, a, b, s)),
                            ((CONTRACTS,), lambda: _contracts(run, other, a, b, s)),
                            ((CONVERSATIONS,), lambda: _conversations(run, other, a, b, s))):
            try:
                await part()
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await run.own.close()
        await other.own.close()


LIFECYCLES = [{"name": "earn_compared_reads", "makes": True, "runner": lifecycle_compared_reads, "needs": ("target_db",)}]
