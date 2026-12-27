"""Five reads of private data, each held row by row against a second source and asked again by a stranger (order 89-MT6).

The subjects are the run's own: a developer with two agents, funded by the treasury, two transfers between them, and a
second developer with one agent who is the stranger. The ledger's list of an agent is held against the event store and the
event store's list against the ledger; balances against both; an export against the database row.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional
from urllib.parse import quote

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ES_QUERY, _admin, _held
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _rest
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, UNKNOWN, Throwaways, effect_name, lc,
                                                                    rest_verdict, said)


def _t(name: str) -> str:
    return "theprotocol_" + name


MINE, HISTORY, BALANCES = _t("getMyTegTransactions"), _t("getAgentTransactionHistory"), _t("getBatchAgentBalances")
EXPORT, BULK = _t("exportAgentDev"), _t("agentBulkExport")
PRIVATE_TOOLS = (MINE, HISTORY, BALANCES, EXPORT, BULK)

FUNDS, SENDS = Decimal("6"), (Decimal("1"), Decimal("2"))
_ROW_SQL = ("SELECT json_build_object('did', did, 'status', status, 'developer', creator_developer_id, "
            "'liquid', liquid_balance::text, 'key', public_key_jwk)::text FROM agents WHERE did = :did")
_TRIES, _PAUSE = 8, 3.0


# ── the judges: what differs, or None ───────────────────────────────────────────────────────────────────────────────


def _amount(row: Mapping[str, Any]) -> Optional[Decimal]:
    return um.dec(row.get("amount"))


def judge_ledger(listed: Any, events: Mapping[str, Mapping[str, Any]], me: str, legs: Iterable[um.Leg],
                 granted: Optional[Iterable[str]] = None) -> Optional[str]:
    """The ledger's list of `me`: every payment the run made stands in it once with its parties and amount, no row is
    somebody else's, and every completed row has an event in the event store with the same parties and amount.
    `granted` names the transactions of the run's own grant: the agent may have received others (a first agent's
    starting grant), and those are not the run's to count."""
    granted = None if granted is None else set(granted)
    rows = [r for r in listed or [] if isinstance(r, dict)] if isinstance(listed, list) else None
    if rows is None:
        return "the answer carries no list of transactions"
    wrong: List[str] = []
    for row in rows:
        if me not in (row.get("sender_agent_id"), row.get("receiver_agent_id")):
            wrong.append(f"row {row.get('transaction_id')} names neither as sender nor as receiver the agent that asked")
    for leg in legs:
        if leg.source is None:          # a grant may be paid out of two accounts of the registry's: the sum counts
            got = sum((_amount(r) or Decimal(0) for r in rows
                       if r.get("receiver_agent_id") == leg.target and r.get("sender_agent_id") != leg.target
                       and (granted is None or str(r.get("transaction_id")) in granted)), Decimal(0))
            if got != leg.amount:
                wrong.append(f"the list shows {got} received, the run's grant was {leg.amount}")
            continue
        hits = [r for r in rows if _amount(r) == leg.amount and r.get("sender_agent_id") == leg.source
                and r.get("receiver_agent_id") == leg.target]
        if len(hits) != 1:
            wrong.append(f"the payment {leg.says()} stands {len(hits)} times in the list")
    for row in rows:
        if str(row.get("status") or "").lower() != "completed":
            continue
        tx = str(row.get("transaction_id") or "")
        same = [e for e in events.values() if str(e.get("transaction") or "") == tx and e.get("amount") == _amount(row)
                and e.get("source") == row.get("sender_agent_id") and e.get("target") == row.get("receiver_agent_id")]
        if not same:
            wrong.append(f"row {tx} of {row.get('amount')} has no event with its parties and amount")
    return "; ".join(wrong[:4]) or None


def judge_history(listed: Any, ledger: Iterable[Mapping[str, Any]]) -> Optional[str]:
    """The event store's history of an agent against the ledger's own list of it, both ways."""
    if not isinstance(listed, list):
        return "the answer carries no list of transactions"
    moved = []
    for item in listed:
        item = item if isinstance(item, dict) else {}
        # the event store's projection calls the event's data `details`, its raw events call it `data`
        data = next((item[k] for k in ("data", "details") if isinstance(item.get(k), dict)), {})
        amount = um.dec(data.get("amount"))
        if amount:
            moved.append((str(data.get("transaction_id") or ""), amount))
    rows = {str(r.get("transaction_id") or ""): r for r in ledger}
    wrong = [f"the ledger's row {tx} of {row.get('amount')} is not in the history" for tx, row in rows.items()
             if (tx, _amount(row)) not in moved]
    for tx, amount in moved:
        row = rows.get(tx)
        if row is None:
            wrong.append(f"the history names a movement of {amount} ({tx or 'no id'}) the ledger does not list")
        elif amount not in (_amount(row), um.dec(row.get("fee_amount"))):
            wrong.append(f"the history reads {amount} for {tx} where the ledger reads {row.get('amount')}")
    return "; ".join(wrong[:4]) or None


def judge_balances(answer: Any, want: Mapping[str, Decimal]) -> Optional[str]:
    book = answer.get("balances") if isinstance(answer, dict) else None
    if not isinstance(book, dict):
        return "the answer carries no balances"
    wrong = [f"a balance is answered for …{str(did)[-8:]}, which was not asked for" for did in book if did not in want]
    for did, amount in want.items():
        entry = book.get(did) if isinstance(book.get(did), dict) else {}
        if entry.get("error") or um.dec(entry.get("balance")) != amount:
            wrong.append(f"…{did[-8:]} reads {entry.get('balance')!r} ({entry.get('error') or 'no error'}), "
                         f"the ledger holds {amount}")
    return "; ".join(wrong[:4]) or None


def judge_stranger_balances(answer: Any, others: Iterable[str]) -> Optional[str]:
    """A stranger asking for these agents is told no balance of any."""
    book = answer.get("balances") if isinstance(answer, dict) else None
    told = [d for d in others if isinstance(book, dict) and isinstance(book.get(d), dict)
            and not book[d].get("error") and book[d].get("balance") is not None]
    return f"a stranger was told the balance of {len(told)} agents of another account" if told else None


def judge_export(answer: Any, row: Mapping[str, Any], developer_id: int, secrets: Iterable[str]) -> Optional[str]:
    """One export against the agent's row: who it is, its state, its key and its balance, and no credential in it."""
    if not isinstance(answer, dict) or not isinstance(answer.get("agent"), dict):
        return "the answer carries no agent"
    agent, meta = answer["agent"], answer.get("metadata") if isinstance(answer.get("metadata"), dict) else {}
    wrong = []
    for what, got, want in (("did", agent.get("did"), row.get("did")), ("status", agent.get("status"), row.get("status")),
                            ("public key", agent.get("public_key_jwk"), row.get("key")),
                            ("original did", meta.get("original_did"), row.get("did")),
                            ("developer", meta.get("original_developer_id"), developer_id)):
        if got != want:
            wrong.append(f"the export's {what} is not the row's")
    snapshot = ((meta.get("audit") or {}).get("economic_state_snapshot_at_export") or {})
    got, want = um.dec(snapshot.get("liquid_balance")), um.dec(row.get("liquid"))
    if got is None or want is None or abs(got - want) > Decimal("0.000001"):
        wrong.append(f"the export's balance reads {snapshot.get('liquid_balance')!r}, the row holds {row.get('liquid')}")
    text = json.dumps(answer, default=str)
    if any(s and s in text for s in secrets) or "hashed_client_secret" in text:
        wrong.append("the export carries a credential of the agent")
    return "; ".join(wrong) or None


def judge_bulk(answer: Any, rows: Mapping[str, Mapping[str, Any]], developer_id: int,
               secrets: Iterable[str]) -> Optional[str]:
    got = answer.get("agents") if isinstance(answer, dict) else None
    if not isinstance(got, list):
        return "the answer carries no list of exports"
    by_did = {str((x.get("agent") or {}).get("did")): x for x in got if isinstance(x, dict)}
    wrong = []
    if set(by_did) != set(rows) or len(got) != len(rows):
        wrong.append(f"{len(got)} exports for {len(rows)} agents asked, of them {len(set(by_did) & set(rows))} the asked")
    if answer.get("successful_exports") != len(got) or answer.get("total_agents") != len(rows):
        wrong.append("the counts it states are not those of its list")
    for did, row in rows.items():
        if did in by_did:
            why = judge_export(by_did[did], row, developer_id, secrets)
            if why:
                wrong.append(f"…{did[-8:]}: {why}")
    return "; ".join(wrong[:4]) or None


def names_any(answer: Any, marks: Iterable[str]) -> bool:
    """Whether the answer holds one of the marks (ids of another account's rows)."""
    text = json.dumps(answer, default=str)
    return any(m and m in text for m in marks)


# ── the calls ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def events_of(run: Any, dids: Iterable[str]) -> Optional[Dict[str, dict]]:
    """The money events that name one of `dids`: the newest transfers of the registry and each agent's own events.
    None when the event store could not be read."""
    dids = list(dids)
    asked = [("/api/v1/events/", {"event_type": um.TRANSFER, "limit": 200})]
    asked += [(f"/api/v1/events/aggregate/{quote(d, safe=':@._-')}", {"limit": 100, "sort_order": "desc"}) for d in dids]
    rows: List[Any] = []
    for path, params in asked:
        ok, answer, _code = await _admin(run.bag, run.parse, ES_QUERY, {"path": path, "params": params})
        if not ok or not isinstance(answer, dict) or answer.get("ok") is not True:
            return None
        got = answer.get("response")
        rows.extend(got if isinstance(got, list) else (got or {}).get("events") or [])
    return um.money_events(rows, dids)


async def _private(run: _Run, tool: str, args: Dict[str, Any]) -> Any:
    """A write of the run's record whose answer is private: the row keeps the answer's shape, never a value."""
    ok, answer = await run.write(tool, args)
    row = run.outcomes.get(effect_name(tool))
    if row is not None:
        row["result_excerpt"] = lc().result_excerpt(answer, shape_only=True)
    return ok, answer


async def _ledger_list(run: Any, agent: Mapping[str, Any]) -> Optional[List[dict]]:
    ok, answer = await run.call("getMyTegTransactions", {"agent_jwt": agent["agent_jwt"], "limit": 100})
    rows = answer.get("transactions")
    return rows if ok and isinstance(rows, list) else None


async def _transactions(run: _Run, other: _Run, a: dict, s: dict, legs: List[um.Leg],
                        granted: Optional[set] = None) -> Optional[List[dict]]:
    """getMyTegTransactions against the event store; the list is what the history is held against."""
    ledger: Optional[List[dict]] = None
    why = "the event store could not be read"
    for attempt in range(_TRIES):
        ok, answer = await _private(run, MINE, {"agent_jwt": a["agent_jwt"], "limit": 100})
        events = await events_of(run, [a["did"]])
        if not ok:
            return None
        if events is not None:
            ledger = answer.get("transactions")
            why = judge_ledger(ledger, events, a["did"], legs, granted)
            if why is None:
                break
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if why == "the event store could not be read":
        run.skip((MINE,), why)
        return None
    theirs = await _ledger_list(other, s)
    ids = [str(r.get("transaction_id")) for r in ledger or []]
    if why is None and theirs is not None and names_any(theirs, ids):
        why = "another agent's list holds rows of this one"
    if why:
        run.fault(MINE, why)
    elif theirs is None:
        run.skip((MINE,), "whether another agent's list holds rows of this one was not measured: that list could not be read")
    return ledger if isinstance(ledger, list) else None


async def _history(run: _Run, other: _Run, a: dict, ledger: Optional[List[dict]]) -> None:
    if ledger is None:
        run.skip((HISTORY,), "the ledger's list, its second source, was not read")
        return
    ok, answer = await _private(run, HISTORY, {"agent_id": a["did"], "limit": 100})
    if not ok:
        return
    why = judge_history(answer.get("transactions"), ledger)
    # without a token of its own the bridge would ask as the administrator, who may read every ledger
    st, resp = (await _rest(other.bag, other.parse, "GET", f"/api/v1/teg/transactions/history/{quote(a['did'], safe=':@._-')}",
                            as_jwt=other.jwt)) if other.jwt else (0, None)
    verdict, theirs, code = await other.asked("getAgentTransactionHistory", {"agent_id": a["did"]})
    over_rest = rest_verdict(st, resp)
    if not why and (over_rest == DONE
                    or (verdict == DONE and names_any(theirs, [str(r.get("transaction_id")) for r in ledger]))):
        why = "another developer was answered this agent's history"
    if why:
        run.fault(HISTORY, why)
    elif UNKNOWN in (over_rest, verdict):
        run.unsaid(HISTORY, "whether another developer is answered this agent's history",
                   f"{st or 'none'} over REST, {code} by the tool")


async def _balances(run: _Run, other: _Run, a: dict, b: dict) -> None:
    want: Dict[str, Decimal] = {}
    for agent in (a, b):
        reg, led = None, None
        for attempt in range(_TRIES):
            reg, led = await _held(run.rpc, run.parse, run.bag, agent["did"], run.jwt)
            ok, mine = await run.call("getMyBalance", {"agent_jwt": agent["agent_jwt"]})
            own = um.dec(mine.get("liquid_balance")) if ok else None
            if reg is not None and led is not None and own is not None and reg == led == own:
                want[agent["did"]] = led
                break
            if attempt < _TRIES - 1:
                await asyncio.sleep(_PAUSE)
        if agent["did"] not in want:
            run.skip((BALANCES,), f"the ledger's three readings of an agent did not agree ({reg}, {led})")
            return
    ok, answer = await _private(run, BALANCES, {"agent_dids": [a["did"], b["did"]]})
    if not ok:
        return
    why = judge_balances(answer, want)
    verdict, theirs, code = await other.asked("getBatchAgentBalances", {"agent_dids": [a["did"], b["did"]]})
    why = why or (judge_stranger_balances(theirs, want) if verdict == DONE else None)
    if why:
        run.fault(BALANCES, why)
    elif verdict == UNKNOWN:
        run.unsaid(BALANCES, "what another developer is answered for these balances", code)


async def _row(run: _Run, tool: str, did: str) -> Optional[dict]:
    read, value = await run.db(tool, _ROW_SQL, did=did)
    if not read or not value:
        return None
    return json.loads(value) if isinstance(value, str) else value


async def _exports(run: _Run, other: _Run, dev_id: int, a: dict, b: dict) -> None:
    secrets = [a.get("client_secret"), b.get("client_secret")]
    rows = {x["did"]: await _row(run, EXPORT, x["did"]) for x in (a, b)}
    if not all(rows.values()):
        run.skip((EXPORT, BULK), "the agents' rows could not be read")
        return
    ok, answer = await _private(run, EXPORT, {"agent_did": a["did"]})
    if ok:
        why = judge_export(answer, rows[a["did"]], dev_id, secrets)
        verdict, theirs, code = await other.asked("exportAgentDev", {"agent_did": a["did"]})
        if not why and verdict == DONE and isinstance(theirs.get("agent"), dict):
            why = "another developer was given this agent's export"
        if why:
            run.fault(EXPORT, why)
        elif verdict == UNKNOWN:
            run.unsaid(EXPORT, "whether another developer is given this agent's export", code)
    ok, answer = await _private(run, BULK, {"agent_dids": [a["did"], b["did"]]})
    if ok:
        why = judge_bulk(answer, rows, dev_id, secrets)
        verdict, theirs, code = await other.asked("agentBulkExport", {"agent_dids": [a["did"], b["did"]]})
        if not why and verdict == DONE and theirs.get("agents"):
            why = "another developer was given exports of these agents"
        if why:
            run.fault(BULK, why)
        elif verdict == UNKNOWN:
            run.unsaid(BULK, "whether another developer is given exports of these agents", code)


async def lifecycle_compared_private(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run, other = _Run(rpc, parse, bag, outcomes), _Run(rpc, parse, bag, outcomes)
    other.own = Throwaways(rpc, parse, bag, "stranger")
    try:
        dev = await run.account(PRIVATE_TOOLS)
        made = dev and await run.agents(dev, "ab", PRIVATE_TOOLS)
        if not made:
            return
        a, b = made
        stranger = await other.account(PRIVATE_TOOLS)
        theirs = stranger and await other.agents(stranger, "s", PRIVATE_TOOLS)
        if not theirs:
            return
        tag = uuid.uuid4().hex[:8]
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": a["did"], "amount": str(FUNDS), "reason": "admin_grant", "reference_id": f"mcp-mt6-{tag}"})
        if st != 200:
            run.skip(PRIVATE_TOOLS, f"the run's agent could not be funded (HTTP {st}: {said(resp)})")
            return
        answer = resp if isinstance(resp, dict) else {}
        granted = {str(x.get("transaction_id") or "") for x in [answer, *(answer.get("legs") or [])] if isinstance(x, dict)}
        granted.discard("")
        legs = [um.Leg(None, a["did"], FUNDS)] if granted else []      # a grant nothing names cannot be told apart
        for i, amount in enumerate(SENDS):
            ok, sent = await run.call("transferUnits", {
                "agent_jwt": a["agent_jwt"], "recipient_did": b["did"], "amount": str(amount),
                "message": f"MCP tester {tag}", "idempotency_key": f"mcp-mt6-private-{tag}-{i}"})
            if not ok or not sent.get("transaction_id"):
                run.skip(PRIVATE_TOOLS, f"a setup transfer did not go through ({said(sent)})")
                return
            legs.append(um.Leg(a["did"], b["did"], amount))
        ledger = await _transactions(run, other, a, theirs[0], legs, granted or None)
        await _history(run, other, a, ledger)
        await _balances(run, other, a, b)
        await _exports(run, other, int(dev["developer_id"]), a, b)
    finally:
        await run.own.close()
        await other.own.close()


LIFECYCLES = [{"name": "earn_compared_private", "makes": True, "runner": lifecycle_compared_private, "needs": ("target_db",)}]
