"""V0691 91-CP: who may end a dispute without a ruling, change the terms of work, or speak about a payment that is collected.

Each tool is first asked by somebody without the right: a stranger, or the other side where the act is one side's. The registry asks
who before it asks in what state, so the refusal is for who asked, and the thing reads as before. Then the right one does it and it is
read back. A refusal that did not hold leaves its red row: the act behind it is then only a step of the way.

Contracts and payments of the run's own, between agents of its own; only where the target itself states 'sandbox'.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund, judged, resting
from agentvault_registry.api_tests.contracts.earned_ad_compared_rights import refused
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT_OR_HIDDEN, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, Throwaways, said
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import


def _t(name: str) -> str:
    return "theprotocol_" + name


PAY, LET_GO, GIVE_BACK = _t("payAfterDispute"), _t("letDisputeGo"), _t("giveWorkBack")
PROPOSE, ANSWER = _t("proposeWorkChange"), _t("answerWorkProposal")
DELIVERED, CLAIMS = _t("sayPaymentDelivered"), _t("answerPaymentClaims")
WAY_TOOLS = (PAY, LET_GO, GIVE_BACK, PROPOSE, ANSWER)
COLLECT_TOOLS = (DELIVERED, CLAIMS)
TOTAL = Decimal("2")
_NOT_THEIRS = "Payment not found."         # routers/a2a_collect._answer_one: another's payment, answered per id with HTTP 200

Read = Callable[[], Awaitable[Any]]


async def _party(own: Throwaways, role: str) -> Dict[str, Any]:
    dev = await own.developer(role)
    if dev.get("why"):
        return {"why": dev["why"]}
    agent = await own.agent(dev, role[-1])
    return agent if not agent.get("why") else {"why": agent["why"]}


async def _as_before(run: _Run, tool: str, asker: str, read: Read, before: Any) -> bool:
    if before is None or await read() != before:
        run.fault(tool, f"it refused {asker}, and what was asked about does not read as before")
        return False
    return True


async def _refused(run: _Run, tool: str, asker: str, args: Dict[str, Any], read: Read) -> bool:
    """`asker`, without the right, asks `tool`: refused for who asked, and `read` answers as before."""
    before = await read()
    verdict, answer, code = await run.asked(tool, args)
    if not run.must_refuse(tool, verdict, code, f"{asker} did it", f"whether {asker} may", MAY_NOT_OR_HIDDEN, answer):
        return False
    return await _as_before(run, tool, asker, read, before)


async def _act(run: _Run, held: List[bool], tool: str, args: Dict[str, Any]) -> bool:
    """The right one's act: the tool's row where every refusal held, else only a step of the way (the red row stays)."""
    took, answer = await (run.write if all(held) else run.call)(tool, args)
    return bool(took) and not refused(took, answer)


# ── a contract of the run's own ───────────────────────────────────────────────

async def _work(run: _Run, cid: str, jwt: str) -> Optional[Dict[str, Any]]:
    """The contract as a party reads it: its status, its parts and its proposals."""
    st, resp = await _rest(run.bag, run.parse, "GET", f"/api/v1/contracts/v2/{cid}", None, as_jwt=jwt)
    if st != 200 or not isinstance(resp, dict):
        return None
    return {"status": resp.get("status"), "parts": [m.get("status") for m in (resp.get("milestones") or []) if isinstance(m, dict)],
            "proposals": {p.get("number"): p.get("answer") for p in (resp.get("proposals") or []) if isinstance(p, dict)}}


async def _running(run: _Run, client: Mapping[str, Any], provider: Mapping[str, Any]) -> Optional[str]:
    """One contract, offered and accepted: its pay is held. None where it could not be made."""
    st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/contracts/v2", {
        "title": f"MCP tester ways {run.tag}", "contract_type": "work_order", "total_amount": str(TOTAL),
        "provider_did": provider["did"]}, as_jwt=client["agent_jwt"])
    cid = str((resp or {}).get("id") or "") if isinstance(resp, dict) else ""
    if st != 200 or not cid.startswith("ctr_"):
        return None
    took, answer = await run.call("acceptContract", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                     "upgrader_agent_did": provider["did"]})
    return None if refused(took, answer) else cid


async def _propose(run: _Run, cid: str, provider: dict, stranger: dict, read: Read) -> Optional[int]:
    args = {"contract_id": cid, "kind": "split", "terms": {"to_worker": "1", "to_payer": "1"}}     # together TOTAL, which is held
    held = [await _refused(run, PROPOSE, "another agent", {**args, "agent_jwt": stranger["agent_jwt"]}, read)]
    if not await _act(run, held, PROPOSE, {**args, "agent_jwt": provider["agent_jwt"]}):
        return None
    open_ones = [n for n, answer in ((await read()) or {}).get("proposals", {}).items() if answer is None]
    if len(open_ones) != 1:
        run.fault(PROPOSE, "it answered 2xx and the contract reads no open proposal")
        return None
    return open_ones[0]


async def _answer(run: _Run, cid: str, number: int, client: dict, provider: dict, stranger: dict, read: Read) -> None:
    args = {"contract_id": cid, "number": number}
    held = [await _refused(run, ANSWER, "another agent", {**args, "answer": "sign", "digest": "0" * 64,
                                                          "agent_jwt": stranger["agent_jwt"]}, read),
            await _refused(run, ANSWER, "the one that made it", {**args, "answer": "decline", "agent_jwt": provider["agent_jwt"]}, read)]
    if await _act(run, held, ANSWER, {**args, "answer": "decline", "agent_jwt": client["agent_jwt"]}):
        if ((await read()) or {}).get("proposals", {}).get(number) != "declined":
            run.fault(ANSWER, "it answered 2xx and the proposal does not read declined")


async def _disputed(run: _Run, cid: str, client: dict, read: Read) -> bool:
    """The client rejects the delivered part: a dispute, the state the next two acts are about."""
    took, answer = await run.call("rejectContractMilestone", {"agent_jwt": client["agent_jwt"], "contract_id": cid, "seq": 1,
                                                              "reason": "MCP tester: not as agreed"})
    return not refused(took, answer) and ((await read()) or {}).get("status") == "disputed"


async def _let_go(run: _Run, cid: str, client: dict, stranger: dict, read: Read) -> None:
    args = {"contract_id": cid}
    held = [await _refused(run, LET_GO, "another agent", {**args, "agent_jwt": stranger["agent_jwt"]}, read)]
    if await _act(run, held, LET_GO, {**args, "agent_jwt": client["agent_jwt"]}):
        now = (await read()) or {}
        if now.get("status") == "disputed" or now.get("parts", [None])[0] != "submitted":
            run.fault(LET_GO, f"it answered 2xx and the contract reads {now.get('status')!r}, its part {now.get('parts')}")


async def _pay(run: _Run, cid: str, client: dict, provider: dict, stranger: dict, read: Read) -> None:
    args = {"contract_id": cid, "seq": 1, "delivery": 1}
    held = [await _refused(run, PAY, "another agent", {**args, "agent_jwt": stranger["agent_jwt"]}, read),
            await _refused(run, PAY, "the provider", {**args, "agent_jwt": provider["agent_jwt"]}, read)]
    if await _act(run, held, PAY, {**args, "agent_jwt": client["agent_jwt"]}):
        if ((await read()) or {}).get("parts", [None])[0] != "released":
            run.fault(PAY, "it answered 2xx and the part does not read released")


async def _give_back(run: _Run, client: dict, provider: dict, stranger: dict) -> None:
    cid = await _running(run, client, provider)
    if cid is None:
        return run.skip((GIVE_BACK,), "no second contract could be made")
    read: Read = lambda: _work(run, cid, client["agent_jwt"])
    args = {"contract_id": cid}
    held = [await _refused(run, GIVE_BACK, "another agent", {**args, "agent_jwt": stranger["agent_jwt"]}, read),
            await _refused(run, GIVE_BACK, "the client", {**args, "agent_jwt": client["agent_jwt"]}, read)]
    before = await resting(run, GIVE_BACK, [client, provider])
    if before is None:
        return
    if not await _act(run, held, GIVE_BACK, {**args, "agent_jwt": provider["agent_jwt"]}):
        return
    if all(held) and await judged(run, GIVE_BACK, [client, provider], before, moves={client["did"]: TOTAL}):
        if ((await read()) or {}).get("status") != "cancelled":
            run.fault(GIVE_BACK, "it answered 2xx and the contract does not read cancelled")


async def _ways(run: _Run, own: Throwaways) -> None:
    client, provider, stranger = [await _party(own, role) for role in ("client-c", "provider-p", "stranger-s")]
    why = client.get("why") or provider.get("why") or stranger.get("why") \
        or await _backstop(run.bag, run.parse, provider["did"], provider.get("owner_jwt")) \
        or await _backstop(run.bag, run.parse, stranger["did"], stranger.get("owner_jwt")) \
        or await _fund(run, client["did"], TOTAL * 2)
    if why:
        return run.skip(WAY_TOOLS, why)
    cid = await _running(run, client, provider)
    if cid is None:
        return run.skip(WAY_TOOLS, "no contract could be made")
    read: Read = lambda: _work(run, cid, client["agent_jwt"])
    number = await _propose(run, cid, provider, stranger, read)
    if number is None:
        run.skip((ANSWER,), "no proposal to answer could be made")
    else:
        await _answer(run, cid, number, client, provider, stranger, read)
    took, answer = await run.call("submitContractMilestone", {"agent_jwt": provider["agent_jwt"], "contract_id": cid, "seq": 1,
                                                              "pr_url": "https://github.com/theprotocol/mcp-tester/pull/1"})
    if refused(took, answer) or not await _disputed(run, cid, client, read):
        run.skip((LET_GO, PAY), "no disputed delivery could be made")
    else:
        await _let_go(run, cid, client, stranger, read)
        if await _disputed(run, cid, client, read):
            await _pay(run, cid, client, provider, stranger, read)
        else:
            run.skip((PAY,), "the delivery could not be disputed again")
    await _give_back(run, client, provider, stranger)


# ── a payment of the run's own that is delivered ──────────────────────────────

async def _claims_read(run: _Run, service: Mapping[str, Any]) -> Optional[List[tuple]]:
    took, answer = await run.call("getMyPaymentClaims", {"agent_jwt": service["agent_jwt"]})
    rows = answer.get("claims")
    return [(c.get("token_id"), c.get("status")) for c in rows] if took and isinstance(rows, list) else None


async def _delivered(run: _Run, token_id: str, payer: dict, service: dict, stranger: dict, read: Read) -> bool:
    args = {"token_id": token_id}
    held = [await _refused(run, DELIVERED, "another agent", {**args, "agent_jwt": stranger["agent_jwt"]}, read),
            await _refused(run, DELIVERED, "the payer", {**args, "agent_jwt": payer["agent_jwt"]}, read)]
    if not await _act(run, held, DELIVERED, {**args, "agent_jwt": service["agent_jwt"]}):
        return False
    if token_id not in [t for t, _status in (await read()) or []]:
        run.fault(DELIVERED, "it answered 2xx and the service's list does not name the payment")
        return False
    return True


async def _claims(run: _Run, token_id: str, service: dict, stranger: dict, read: Read) -> None:
    """Only the payer answers. The route answers another per id with HTTP 200 and 'not found': that is its refusal here."""
    for asker, who in (("another agent", stranger), ("the service that is to be paid", service)):
        before = await read()
        verdict, answer, code = await run.asked(CLAIMS, {"agent_jwt": who["agent_jwt"], "token_ids": [token_id], "answer": "pay"})
        item = (answer.get("results") or [{}])[0] if verdict == DONE else {}
        if item.get("ok") is False and item.get("detail") == _NOT_THEIRS:
            verdict, code, answer = REFUSED, "404", {}
        if not run.must_refuse(CLAIMS, verdict, code, f"{asker} answered the payer's payment", f"whether {asker} may",
                               MAY_NOT_OR_HIDDEN, answer):
            return
        if not await _as_before(run, CLAIMS, asker, read, before):
            return


async def _collect(run: _Run, own: Throwaways) -> None:
    payer, service, stranger = [await _party(own, role) for role in ("payer-a", "service-b", "stranger-t")]
    why = payer.get("why") or service.get("why") or stranger.get("why") or await _fund(run, payer["did"], Decimal("1")) \
        or await _backstop(run.bag, run.parse, service["did"], service.get("owner_jwt"))
    if why:
        return run.skip(COLLECT_TOOLS, why)
    took, made = await run.call("authorizePayment", {"agent_jwt": payer["agent_jwt"], "target_agent_did": service["did"],
                                                     "amount": "0.25", "ttl_seconds": 900,
                                                     "idempotency_key": f"mcp-ways-{run.tag}"})
    token, token_id = made.get("token"), made.get("token_id")
    if not took or not token or not token_id:
        return run.skip(COLLECT_TOOLS, f"no payment could be authorized ({said(made)})")
    st, checked = await _rest(run.bag, run.parse, "POST", "/api/v1/a2a-payment/verify", {"token": token})
    if st != 200 or not (isinstance(checked, dict) and checked.get("valid")):
        return run.skip(COLLECT_TOOLS, "the service could not take the payment up")
    read: Read = lambda: _claims_read(run, service)
    try:
        if not await _delivered(run, token_id, payer, service, stranger, read):
            return run.skip((CLAIMS,), "no delivered payment could be made")
        await _claims(run, token_id, service, stranger, read)
    finally:
        await run.call("releasePaymentById", {"agent_jwt": payer["agent_jwt"], "token_id": token_id})


async def lifecycle_ways_91cp(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(WAY_TOOLS + COLLECT_TOOLS, f"contracts and payments of the run's own are made only where the target states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "ways")
    run.own = own
    try:
        for tools, part in ((WAY_TOOLS, _ways), (COLLECT_TOOLS, _collect)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_ways_91cp", "makes": True, "runner": lifecycle_ways_91cp, "needs": ()}]
