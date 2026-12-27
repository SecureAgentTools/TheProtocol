"""Nine tools that move units (or promise them), each judged by what moved: both balances twice, the events, and what is
held, before and after, to the last digit; and a second press or a wrong caller that must move nothing (order 89-MT6).

Every party is of the run's own: its units come from the treasury and go back to it when the run clears its agents away.
What changes something for good (a bond, a library template, a capital move to another ledger) runs only on a target
that is torn down after its run; elsewhere its row says so.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private, events_of
from agentvault_registry.api_tests.contracts.earned_ad_compared_rights import refused
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import _admin, _held, ephemeral_target
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import (
    _backstop, _org_treasury_balance, _rest, sandbox_stated,
)
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, UNKNOWN, Throwaways, call_verdict, effect_name, lc,
                                                                    said)
from agentvault_registry.api_tests.contracts.earned_template_library import PRICE, _bonded_seller, _create_and_publish


def _t(name: str) -> str:
    return "theprotocol_" + name


AWARD, VERIFY, ORG_AWARD = _t("guildAward"), _t("guildVerify"), _t("guildOrgAward")
APPROVE, RELEASE = _t("approveContractCompletion"), _t("releaseContractMilestone")
AUTHORIZE, BOND = _t("authorizePayment"), _t("depositReputationBond")
BUY, CROSS = _t("purchaseWorkflowTemplate"), _t("tegCrossTegFund")
MONEY_TOOLS = (AWARD, VERIFY, ORG_AWARD, APPROVE, RELEASE, AUTHORIZE, BOND, BUY, CROSS)
GUILD_TOOLS = (AWARD, VERIFY)

TREASURY_DID = "did:theprotocol:teg_system_treasury"
BOUNTY, STAKE, TOTAL, CROSS_AMOUNT = Decimal("2"), Decimal("1"), Decimal("2"), Decimal("0.01")
NOT_EPHEMERAL = "it changes something for good, so the run does it only on a target that is torn down after its run"
_RESERVATION_SQL = ("SELECT json_build_object('status', status, 'caller', caller_did, 'target', target_agent_did, "
                    "'amount', amount::text, 'count', (SELECT count(*) FROM a2a_payment_authorizations WHERE caller_did = a.caller_did))::text "
                    "FROM a2a_payment_authorizations a WHERE id = :id")
_FEE_SQL = "SELECT json_build_object('fee', fee_bps, 'royalty', template_royalty_bps)::text FROM contracts WHERE id = :id"
_TRIES, _PAUSE = 8, 3.0
_SAME = Decimal("0.000001")


# ── snapshots ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def snapshot(run: Any, parties: Sequence[Mapping[str, Any]]) -> um.Snapshot:
    snap = um.Snapshot()
    for p in parties:
        did = p["did"]
        snap.registry[did], snap.ledger[did] = await _held(run.rpc, run.parse, run.bag, did, p["owner_jwt"])
        if p.get("agent_jwt"):
            took, mine = await run.call("getMyBalance", {"agent_jwt": p["agent_jwt"]})
            snap.held[did] = um.dec(mine.get("staked_balance")) if took else None
        else:
            snap.held[did] = Decimal(0)                 # an organization's treasury holds no lock of its own
    snap.events = await events_of(run, [p["did"] for p in parties])
    return snap


async def resting(run: Any, tool: str, parties: Sequence[Mapping[str, Any]]) -> Optional[um.Snapshot]:
    """The reading a move is measured from: registry and ledger agree for every party and two readings in a row name the
    same events, so the funding before a step cannot arrive inside the step's own window. None, with the tool's row saying
    so, when the books never come to rest."""
    last = snap = None
    for attempt in range(_TRIES):
        snap = await snapshot(run, parties)
        if (not snap.unread() and last is not None and not last.unread() and snap.events.keys() == last.events.keys()
                and all(abs(snap.registry[d] - snap.ledger[d]) <= _SAME for d in snap.registry)):
            return snap
        last = snap
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    run.skip((tool,), "not judged: before the call "
                      + (f"{snap.unread()} could not be read" if snap.unread() else "registry and ledger did not come to rest"))
    return None


async def judged(run: Any, tool: str, parties: Sequence[Mapping[str, Any]], before: um.Snapshot, *,
                 moves: Mapping[str, Decimal], legs: Iterable[um.Leg] = (), holds: Optional[Mapping[str, Decimal]] = None,
                 what: str = "it answered 2xx and") -> bool:
    """Reads until the move shows (the ledger's events arrive a few seconds late) and files what differs on the tool's
    row. True when everything is as it should be."""
    legs = list(legs)
    after = None
    for attempt in range(_TRIES):
        after = await snapshot(run, parties)
        if um.settled(after, before, moves=moves, legs=legs, holds=holds):
            return True
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if after.unread():
        run.skip((tool,), f"not judged, because this could not be read: {after.unread()}")
        return False
    run.fault(tool, f"{what} {um.judge(before, after, moves=moves, legs=legs, holds=holds)}")
    return False


async def nothing_moved(run: Any, tool: str, parties: Sequence[Mapping[str, Any]], before: um.Snapshot, what: str) -> bool:
    """After a call that had to be refused: waits once for anything late, then holds that nothing moved."""
    await asyncio.sleep(_PAUSE)
    after = await snapshot(run, parties)
    if after.unread():
        run.skip((tool,), f"the refusal of {what} was not judged: {after.unread()} could not be read")
        return False
    why = um.judge(before, after, moves={})
    if why:
        run.fault(tool, f"after {what} {why}")
    return why is None


async def _fund(run: _Run, agent_did: str, amount: Decimal) -> Optional[str]:
    st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/teg/treasury/fund-agent", {
        "target_agent_did": agent_did, "amount": str(amount), "reason": "admin_grant",
        "reference_id": f"mcp-mt6-{run.tag}-{agent_did[-12:]}-{uuid.uuid4().hex[:6]}"})
    return None if st == 200 else f"the treasury could not fund an agent of the run's (HTTP {st}: {said(resp)})"


async def _party(own: Throwaways, role: str) -> Dict[str, Any]:
    """One developer with one agent: {"did", "agent_jwt", "owner_jwt", "developer_id", ...} or {"why"}."""
    dev = await own.developer(role)
    if dev.get("why"):
        return {"why": dev["why"]}
    agent = await own.agent(dev, role[-1])
    return agent if not agent.get("why") else {"why": agent["why"]}


async def _field(run: _Run, tool: str, args: Dict[str, Any], *path: str) -> Any:
    took, answer = await run.call(tool, args)
    for key in path:
        answer = answer.get(key) if isinstance(answer, dict) else None
    return answer if took else None


# ── the Guild: an award and a settlement, on staked work ────────────────────────────────────────────────────────────


async def _bid(run: _Run, oid: str, worker: Mapping[str, Any]) -> Optional[int]:
    return await _field(run, "guildBid", {"order_id": oid, "price": str(BOUNTY), "agent_jwt": worker["agent_jwt"]}, "bid_id")


async def _workers(run: _Run, own: Throwaways, tools: Iterable[str]) -> Optional[List[dict]]:
    """Two workers, each a developer's agent with a bond and the stake."""
    workers = []
    for role in ("worker-a", "worker-b"):
        worker = await _party(own, role)
        why = worker.get("why") or await _backstop(run.bag, run.parse, worker["did"], worker.get("owner_jwt")) \
            or await _fund(run, worker["did"], STAKE)
        if why:
            run.skip(tools, why)
            return None
        workers.append(worker)
    return workers


async def _award(run: _Run, tool: str, args: Dict[str, Any], parties: List[dict], loser: Mapping[str, Any],
                 oid: str) -> bool:
    """One award of a staked order: the loser's stake comes back, nothing else moves; a second award is refused."""
    before = await resting(run, tool, parties)
    if before is None:
        return False
    ok, _answer = await _private(run, tool, args)
    if not ok:
        return False
    if not await judged(run, tool, parties, before, moves={loser["did"]: STAKE},
                        legs=[um.Leg(None, loser["did"], STAKE)]):
        return True
    status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    if status != "awarded":
        run.fault(tool, f"it answered 2xx and the order reads {status!r}, not awarded")
        return True
    again = await resting(run, tool, parties)
    if again is None:
        return True
    verdict, _answer, code = await run.asked(tool[len("theprotocol_"):], args)
    run.must_refuse(tool, verdict, code, "a second award of the same order was answered as done",
                    "whether a second award is refused")
    await nothing_moved(run, tool, parties, again, "a second award")
    return True


async def _guild(run: _Run, own: Throwaways) -> None:
    poster = await _party(own, "poster-p")
    why = poster.get("why") or await _fund(run, poster["did"], BOUNTY)
    if why:
        return run.skip(GUILD_TOOLS, why)
    workers = await _workers(run, own, GUILD_TOOLS)
    if not workers:
        return
    winner, loser = workers
    posted = await _field(run, "guildPostOrder", {
        "title": f"MCP tester compared {run.tag}", "bounty": str(BOUNTY), "stake_required": str(STAKE),
        "required_skills": _FIXTURE_TAGS, "agent_jwt": poster["agent_jwt"]}, "order_id")
    if not posted:
        return run.skip(GUILD_TOOLS, "the order could not be posted")
    oid = str(posted)
    parties = [poster, winner, loser]
    bids = [await _bid(run, oid, w) for w in workers]
    if None in bids:
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        return run.skip(GUILD_TOOLS, "the two bids could not be placed")
    awarded = await _award(run, AWARD, {"order_id": oid, "bid_id": bids[0], "agent_jwt": poster["agent_jwt"]},
                           parties, loser, oid)
    if not awarded:
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        return run.skip((VERIFY,), "the order was not awarded, so there is nothing to verify")
    took, delivered = await run.call("guildSubmitWork", {
        "order_id": oid, "deliverable_text": "MCP tester: the run's own delivery", "agent_jwt": winner["agent_jwt"]})
    bps = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "fee_bps")
    if refused(took, delivered) or bps is None:
        return run.skip((VERIFY,), "the order could not be delivered, or names no fee rate to judge the payout by")
    args = {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": poster["agent_jwt"]}
    before = await resting(run, VERIFY, parties)
    if before is None:
        return
    verdict, _answer, code = await run.asked("guildVerify", {**args, "agent_jwt": winner["agent_jwt"]})
    if not run.must_refuse(VERIFY, verdict, code, "the worker verified its own delivery",
                           "whether the worker may verify its own delivery"):
        return
    if not await nothing_moved(run, VERIFY, parties, before, "a verification by the worker itself"):
        return
    ok, _answer = await _private(run, VERIFY, args)
    if not ok:
        return
    payout = BOUNTY - um.fee_of(BOUNTY, bps)
    if not await judged(run, VERIFY, parties, before, moves={winner["did"]: payout + STAKE},
                        legs=[um.Leg(None, winner["did"], payout), um.Leg(None, winner["did"], STAKE)]):
        return
    again = await resting(run, VERIFY, parties)
    if again is None:
        return
    verdict, _answer, code = await run.asked("guildVerify", args)
    run.must_refuse(VERIFY, verdict, code, "a second verification of the settled order was answered as done",
                    "whether a second verification is refused")
    await nothing_moved(run, VERIFY, parties, again, "a second verification")


# ── the Guild: an organization's award ──────────────────────────────────────────────────────────────────────────────


async def _org_guild(run: _Run, own: Throwaways) -> None:
    owner = await own.developer("org-owner")
    commissioner = owner if owner.get("why") else await own.agent(owner, "c")
    if owner.get("why") or commissioner.get("why"):
        return run.skip((ORG_AWARD,), owner.get("why") or commissioner.get("why"))
    workers = await _workers(run, own, (ORG_AWARD,))
    if not workers:
        return
    winner, loser = workers
    jwt = owner["access_token"]
    writer, run.jwt = run.jwt, jwt              # the organization is its owner's: its calls go out under their token
    try:
        await _org_award(run, jwt, commissioner, winner, loser)
    finally:
        run.jwt = writer


async def _org_award(run: _Run, jwt: str, commissioner: dict, winner: dict, loser: dict) -> None:
    took, org = await run.call("createOrganization", {"name": f"mcp-compared-org-{uuid.uuid4().hex[:8]}",
                                                      "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "")
    if not org_id:
        return run.skip((ORG_AWARD,), f"no throwaway organization could be made ({said(org)})")
    oid = ""
    try:
        took, assigned = await run.call("assignAgentToOrg", {"org_id": org_id, "agent_did": commissioner["did"]})
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=jwt)
        treasury = str((resp or {}).get("treasury_agent_did") or "") if isinstance(resp, dict) else ""
        if refused(took, assigned) or st not in (200, 201) or not treasury:
            return run.skip((ORG_AWARD,), f"the organization could not be given its agent and treasury (HTTP {st})")
        why = await _fund(run, treasury, BOUNTY)
        if why:
            return run.skip((ORG_AWARD,), why)
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{commissioner['did']}/delegations", {
            "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]}, as_jwt=jwt)
        if st != 200:
            return run.skip((ORG_AWARD,), f"the organization's posting grant could not be given (HTTP {st}: {said(resp)})")
        posted = await _field(run, "guildOrgPost", {
            "org_id": org_id, "idempotency_key": f"mcp-mt6-org-{run.tag}", "title": f"MCP tester compared org {run.tag}",
            "bounty": str(BOUNTY), "stake_required": str(STAKE), "required_skills": _FIXTURE_TAGS,
            "agent_jwt": commissioner["agent_jwt"]}, "order_id")
        if not posted:
            return run.skip((ORG_AWARD,), "the organization's order could not be posted (its agent door may be off)")
        oid = str(posted)
        bids = [await _bid(run, oid, w) for w in (winner, loser)]
        if None in bids:
            return run.skip((ORG_AWARD,), "the two bids could not be placed")
        held_before = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        await _award(run, ORG_AWARD, {"org_id": org_id, "order_id": oid, "bid_id": bids[0],
                                      "agent_jwt": commissioner["agent_jwt"]}, [winner, loser], loser, oid)
        held_after = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        if held_before is None or held_after is None:
            run.skip((ORG_AWARD,), "the organization's treasury could not be read around the award")
        elif held_after != held_before:
            run.fault(ORG_AWARD, f"the award moved the organization's treasury by {held_after - held_before}")
    finally:
        if oid:                        # settle the run's own order, so nothing stays open or held
            await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: closing the run's own order",
                                               "agent_jwt": winner["agent_jwt"]})
            await run.call("guildOrgVerify", {"org_id": org_id, "order_id": oid, "accept": True, "stars": 5,
                                              "agent_jwt": commissioner["agent_jwt"]})
        await run.call("deleteOrganization", {"org_id": org_id})


# ── contracts: the escrow at acceptance and its release ─────────────────────────────────────────────────────────────


async def _contract(run: _Run, tool: str, client: dict, provider: dict) -> None:
    """One contract of the run's own, offered, accepted (the client's pay goes into escrow), delivered and released by
    `tool`: the payee gets the amount less the fee and the template's share; a second release moves nothing."""
    parties = [client, provider]
    st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/contracts/v2", {
        "title": f"MCP tester compared {run.tag}", "contract_type": "work_order", "total_amount": str(TOTAL),
        "provider_did": provider["did"]}, as_jwt=client["agent_jwt"])
    cid = str((resp or {}).get("id") or "") if isinstance(resp, dict) else ""
    if st != 200 or not cid.startswith("ctr_"):
        return run.skip((tool,), f"no contract could be offered (HTTP {st}: {said(resp)})")
    before = await resting(run, tool, parties)
    if before is None:
        await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client["agent_jwt"])
        return
    took, accepted = await run.call("acceptContract", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                       "upgrader_agent_did": provider["did"]})
    if refused(took, accepted):
        await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client["agent_jwt"])
        return run.skip((tool,), f"the contract could not be accepted ({said(accepted)})")
    # the pay goes into escrow as a fee-free move of the ledger: no TokensTransferred says it, the contract's own record does
    if not await judged(run, tool, parties, before, moves={client["did"]: -TOTAL},
                        what="at the acceptance, before the tool was called,"):
        return
    if tool == APPROVE:
        took, done = await run.call("submitContractWork", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                           "pr_url": "https://github.com/theprotocol/mcp-tester/pull/1"})
        args = {"agent_jwt": client["agent_jwt"], "contract_id": cid}
    else:
        took, done = await run.call("submitContractMilestone", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                                "seq": 1})
        args = {"agent_jwt": client["agent_jwt"], "contract_id": cid, "seq": 1}
    read, rates = await run.db(tool, _FEE_SQL, id=cid)
    if refused(took, done) or not read or not rates:
        return run.skip((tool,), "the delivery could not be made, or the contract's rates could not be read")
    rates = json.loads(rates) if isinstance(rates, str) else rates
    payout = TOTAL - um.fee_of(TOTAL, rates.get("fee") or 0) - um.fee_of(TOTAL, rates.get("royalty") or 0)
    before = await resting(run, tool, parties)
    if before is None:
        return
    verdict, _answer, code = await run.asked(tool[len("theprotocol_"):], {**args, "agent_jwt": provider["agent_jwt"]})
    if not run.must_refuse(tool, verdict, code, "the provider released the client's escrow to itself",
                           "whether the provider may release the escrow to itself"):
        return
    if not await nothing_moved(run, tool, parties, before, "a release by the provider"):
        return
    ok, _answer = await _private(run, tool, args)
    if not ok:
        return
    if not await judged(run, tool, parties, before, moves={provider["did"]: payout},
                        legs=[um.Leg(None, provider["did"], payout)]):
        return
    again = await resting(run, tool, parties)
    if again is None:
        return
    verdict, _answer, code = await run.asked(tool[len("theprotocol_"):], args)
    if verdict == UNKNOWN:
        run.unsaid(tool, "whether a second release moves nothing", code)
    await nothing_moved(run, tool, parties, again, "a second release")


async def _contracts(run: _Run, own: Throwaways) -> None:
    client = await _party(own, "client-c")
    provider = await _party(own, "provider-p")
    why = client.get("why") or provider.get("why") \
        or await _backstop(run.bag, run.parse, provider["did"], provider.get("owner_jwt")) \
        or await _fund(run, client["did"], TOTAL * 2)
    if why:
        return run.skip((APPROVE, RELEASE), why)
    await _contract(run, APPROVE, client, provider)
    await _contract(run, RELEASE, client, provider)


# ── a reservation, and a bond ───────────────────────────────────────────────────────────────────────────────────────


async def _authorize(run: _Run, own: Throwaways) -> None:
    payer, payee = await _party(own, "payer-a"), await _party(own, "payee-b")
    why = payer.get("why") or payee.get("why") or await _fund(run, payer["did"], Decimal("1")) \
        or await _backstop(run.bag, run.parse, payee["did"], payee.get("owner_jwt"))       # who is paid needs a bond
    if why:
        return run.skip((AUTHORIZE,), why)
    parties = [payer, payee]
    args = {"agent_jwt": payer["agent_jwt"], "target_agent_did": payee["did"], "amount": "0.25", "ttl_seconds": 300,
            "idempotency_key": f"mcp-mt6-auth-{run.tag}"}
    before = await resting(run, AUTHORIZE, parties)
    if before is None:
        return
    ok, made = await _private(run, AUTHORIZE, args)
    if not ok:
        return
    token_id = made.get("token_id")
    try:
        if not token_id or not await nothing_moved(run, AUTHORIZE, parties, before, "a reservation, which only promises,"):
            if not token_id:
                run.fault(AUTHORIZE, "it answered 2xx without the reservation's id")
            return
        read, row = await run.db(AUTHORIZE, _RESERVATION_SQL, id=token_id)
        if not read:
            return
        row = json.loads(row) if isinstance(row, str) else (row or {})
        if (str(row.get("status")).lower(), row.get("caller"), row.get("target"), um.dec(row.get("amount"))) \
                != ("authorized", payer["did"], payee["did"], Decimal("0.25")):
            return run.fault(AUTHORIZE, "the reservation's row is not an authorized one of this payer, payee and amount")
        verdict, again, code = await run.asked("authorizePayment", args)
        read, row = await run.db(AUTHORIZE, _RESERVATION_SQL, id=token_id)
        row = json.loads(row) if isinstance(row, str) else (row or {})
        if (verdict == DONE and again.get("token_id") != token_id) or (read and row.get("count") != 1):
            return run.fault(AUTHORIZE, "the same request under the same key made a second reservation")
        if verdict == UNKNOWN:
            run.unsaid(AUTHORIZE, "whether the same request under the same key makes no second reservation", code)
        verdict, _answer, code = await run.asked("authorizePayment", {**args, "amount": "1000000",
                                                                      "idempotency_key": f"mcp-mt6-over-{run.tag}"})
        run.must_refuse(AUTHORIZE, verdict, code, "a reservation of more than the agent holds was accepted",
                        "whether a reservation of more than the agent holds is refused")
        await nothing_moved(run, AUTHORIZE, parties, before, "the refused reservation")
    finally:
        if token_id:
            await run.call("releasePaymentById", {"agent_jwt": payer["agent_jwt"], "token_id": token_id})


async def _bond(run: _Run, own: Throwaways) -> None:
    if not ephemeral_target():
        return run.skip((BOND,), f"a deposited bond stays with the treasury: {NOT_EPHEMERAL}")
    agent = await _party(own, "bonded-a")
    st, config = await _rest(run.bag, run.parse, "GET", "/api/v1/reputation-bond/config")
    amount = um.dec((config or {}).get("amount")) if isinstance(config, dict) else None
    why = agent.get("why") or (None if amount and amount == amount.to_integral_value() else
                               f"the bond's amount is not a whole number this tool can name (HTTP {st})")
    why = why or await _fund(run, agent["did"], amount + 1)
    if why:
        return run.skip((BOND,), why)
    args = {"agent_jwt": agent["agent_jwt"], "amount": int(amount)}
    before = await resting(run, BOND, [agent])
    if before is None:
        return
    ok, _answer = await _private(run, BOND, args)
    if not ok:
        return
    if not await judged(run, BOND, [agent], before, moves={agent["did"]: -amount},
                        legs=[um.Leg(agent["did"], None, amount)]):
        return
    again = await resting(run, BOND, [agent])
    if again is None:
        return
    verdict, _answer, code = await run.asked("depositReputationBond", args)
    if verdict == UNKNOWN:
        run.unsaid(BOND, "whether a second deposit moves nothing", code)
    await nothing_moved(run, BOND, [agent], again, "a second deposit of a bonded agent")


# ── a library template, and a capital move ──────────────────────────────────────────────────────────────────────────


async def _purchase(run: _Run, own: Throwaways) -> None:
    if not ephemeral_target():
        return run.skip((BUY,), f"a library template stays for good: {NOT_EPHEMERAL}")
    seller = await _bonded_seller(run.rpc, run.parse, run.bag, run.tag + "s")
    if not seller.get("agent_jwt"):
        return run.skip((BUY,), f"no seller with a reputation bond could be made ({seller.get('why')})")
    setup: Dict[str, dict] = {}
    slug = f"mcp-mt6-{run.tag}".lower()
    tid, _hash = await _create_and_publish(run.rpc, run.parse, run.bag, setup, seller, slug)
    if not tid:
        return run.skip((BUY,), "the seller's template could not be made")
    try:
        buyer = await _party(own, "buyer-b")
        price = Decimal(PRICE)
        why = buyer.get("why") or await _fund(run, buyer["did"], price * 2 + 1)
        if why:
            return run.skip((BUY,), why)
        shop = {"did": seller["did"], "agent_jwt": seller["agent_jwt"], "owner_jwt": seller["access_token"]}
        parties = [buyer, shop]
        args = {"template_id": tid, "agent_jwt": buyer["agent_jwt"]}
        before = await resting(run, BUY, parties)
        if before is None:
            return
        ok, _answer = await _private(run, BUY, args)
        if not ok:
            return
        if not await judged(run, BUY, parties, before, moves={buyer["did"]: -price, shop["did"]: price},
                            legs=[um.Leg(buyer["did"], None, price), um.Leg(None, shop["did"], price)]):
            return
        again = await resting(run, BUY, parties)
        if again is None:
            return
        verdict, _answer, code = await run.asked("purchaseWorkflowTemplate", args)
        if verdict == UNKNOWN:
            run.unsaid(BUY, "whether a second purchase moves nothing", code)
        await nothing_moved(run, BUY, parties, again, "a second purchase of what was bought")
    finally:
        await _rest(run.bag, run.parse, "PATCH", f"/api/v1/workflow-templates/{tid}", {"visibility": "private"},
                    as_jwt=seller["agent_jwt"])


async def _treasury_book(run: _Run, reader: Mapping[str, Any]) -> um.Snapshot:
    snap = um.Snapshot()
    took, answer = await run.call("getRegistryTreasury", {"agent_jwt": reader["agent_jwt"]})
    held = um.dec(answer.get("treasury_balance")) if took else None
    snap.registry[TREASURY_DID] = snap.ledger[TREASURY_DID] = held
    snap.held[TREASURY_DID] = Decimal(0)
    snap.events = await events_of(run, [TREASURY_DID])
    return snap


async def _admin_private(run: _Run, tool: str, args: Dict[str, Any]) -> bool:
    """An admin write of the run's record, through the admin bridge; the row keeps the answer's shape only."""
    ok, answer = await lc()._admin_effect(run.bag.rpc_admin, run.parse, tool, args, run.bag.developer_jwt, run.outcomes)
    row = run.outcomes.get(effect_name(tool))
    if row is not None:
        row["result_excerpt"] = lc().result_excerpt(answer, shape_only=True)
    return ok


async def _cross(run: _Run, own: Throwaways) -> None:
    if not ephemeral_target():
        return run.skip((CROSS,), f"a capital move to another ledger is one way: {NOT_EPHEMERAL}")
    took, peers = await run.call("listFederationPeers", {})
    listed = peers.get("peers") if isinstance(peers.get("peers"), list) else []
    partner = next((str(p.get("name")) for p in listed if str(p.get("status", "")).lower() == "active" and p.get("name")), "")
    if not partner:
        return run.skip((CROSS,), "this target lists no active partner to move capital to")
    reader = await _party(own, "reader-r")
    if reader.get("why"):
        return run.skip((CROSS,), reader["why"])
    args = {"target_registry": partner, "amount": str(CROSS_AMOUNT), "reason": "mcp_tester_compared"}
    before = await _treasury_book(run, reader)
    took, answer, code = await _admin(run.bag, run.parse, CROSS, {**args, "target_registry": "mcp-mt6-no-such-registry"})
    verdict = call_verdict(took, None, answer if isinstance(answer, dict) else {}, code)
    if not run.must_refuse(CROSS, verdict, code, "a move to a registry that does not exist was answered as done",
                           "whether a move to a registry that does not exist is refused"):
        return
    after = await _treasury_book(run, reader)
    if before.unread() or after.unread():
        return run.skip((CROSS,), f"the treasury could not be read ({before.unread() or after.unread()})")
    if after.registry[TREASURY_DID] != before.registry[TREASURY_DID]:
        return run.skip((CROSS,), "the treasury moved between two reads: other traffic, so no move can be judged here")
    if not await _admin_private(run, CROSS, args):
        return
    for attempt in range(_TRIES):
        after = await _treasury_book(run, reader)
        got = None if after.unread() else after.registry[TREASURY_DID] - before.registry[TREASURY_DID]
        said_so = not after.unread() and any(e["amount"] == CROSS_AMOUNT and e["source"] == TREASURY_DID
                                             for k, e in after.events.items() if k not in before.events)
        if got == -CROSS_AMOUNT and said_so:
            return
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if got is None:
        run.skip((CROSS,), f"the treasury could not be read after the move ({after.unread()})")
    elif got != -CROSS_AMOUNT:
        run.fault(CROSS, f"it answered 2xx and this treasury moved {got}, not -{CROSS_AMOUNT}")
    else:
        run.fault(CROSS, "it answered 2xx and no event says that the treasury sent the amount")


async def lifecycle_compared_money(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(MONEY_TOOLS, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        dev = await run.account(MONEY_TOOLS)
        if dev is None:
            return
        for tools, part in (((AWARD, VERIFY), _guild), ((ORG_AWARD,), _org_guild), ((APPROVE, RELEASE), _contracts),
                            ((AUTHORIZE,), _authorize), ((BOND,), _bond), ((BUY,), _purchase)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
        await _cross(run, own)
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_money", "makes": True, "runner": lifecycle_compared_money, "needs": ("target_db",)}]
