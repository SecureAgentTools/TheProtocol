"""Nine tools that move units (or promise them), each judged by what moved: both balances twice, the events, and what is
held, before and after, to the last digit; and a second press or a wrong caller that must move nothing (order 89-MT6).

90-MZ: on the Guild's way, somebody without the right asks first and the thing is read right after the refusal: a worker
posts for an organization it is no agent of (guildOrgPost: the treasury did not move) and names its order's room
(guildOrgSetRoom: the order names none), a worker bids in the name of an organization it is no agent of (guildBid: nothing moved, and the order holds no bid of it;
the poster's own bid on its order is a second claim, refused for the thing), a bidder awards the order to itself (guildAward, guildOrgAward: nothing moved, the order reads as before), the bidder who lost
delivers the order awarded to the other (guildSubmitWork: the order still reads awarded), and the worker verifies the
organization's order to itself (guildOrgVerify: nothing moved, the order still reads submitted). Then the right one's own
step, read back: the delivery reads submitted, the organization's verification settled. On the contract's way: another
agent, backed like a provider, accepts the offer made to the provider (acceptContract: nothing moved, the contract still
reads offered to that provider), and the client delivers the provider's work (submitContractWork, submitContractMilestone:
the milestone still reads pending); then the provider's own step, read back (agreed; submitted).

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
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ES_QUERY, _admin, _held, ephemeral_target
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import (
    _backstop, _org_treasury_balance, _rest, sandbox_stated,
)
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, UNKNOWN, Throwaways, by_another, call_verdict, effect_name,
                                                                    ensure_asked, lc, said)
from agentvault_registry.api_tests.contracts.earned_template_library import PRICE, _bonded_seller, _create_and_publish


def _t(name: str) -> str:
    return "theprotocol_" + name


AWARD, VERIFY, ORG_AWARD = _t("guildAward"), _t("guildVerify"), _t("guildOrgAward")
APPROVE, RELEASE = _t("approveContractCompletion"), _t("releaseContractMilestone")
AUTHORIZE, BOND = _t("authorizePayment"), _t("depositReputationBond")
BUY, CROSS = _t("purchaseWorkflowTemplate"), _t("tegCrossTegFund")
SUBMIT, ORG_VERIFY, BID, ORG_POST = _t("guildSubmitWork"), _t("guildOrgVerify"), _t("guildBid"), _t("guildOrgPost")
ORG_ROOM = _t("guildOrgSetRoom")
ACCEPT, DELIVER, DELIVER_STEP = _t("acceptContract"), _t("submitContractWork"), _t("submitContractMilestone")
CONTRACT_TOOLS = (APPROVE, RELEASE, ACCEPT, DELIVER, DELIVER_STEP)
MONEY_TOOLS = (AWARD, VERIFY, ORG_AWARD, APPROVE, RELEASE, AUTHORIZE, BOND, BUY, CROSS, SUBMIT, ORG_VERIFY, ACCEPT, DELIVER,
               DELIVER_STEP, BID, ORG_POST, ORG_ROOM)
ORG_TOOLS = (ORG_POST, ORG_ROOM, ORG_AWARD, ORG_VERIFY)
GUILD_TOOLS = (BID, AWARD, SUBMIT, VERIFY)
_ORG_DOOR = "only the organization's own agents commission for it"     # routers/org_commission._door_caller_or_raise
ONLY_THE_CLIENT = "Only the client can release"     # routers/contracts_v2.release_milestone (approve releases milestone 1)
# 90-MZ: each door's own sentence for somebody without the right (routers/guild.py, routers/contracts_v2.py). The accept
# route asks the bond and enforcement gates first, which answer 403 as well, so the status alone does not say who.
DOOR_SAYS = {AWARD: "Only the poster can award", VERIFY: "Only the poster can verify",
             BID: "You are not a member of that organization",                  # routers/guild._validate_firm_bid
             SUBMIT: "Only the awarded worker can submit", ORG_AWARD: _ORG_DOOR, ORG_VERIFY: _ORG_DOOR, ORG_POST: _ORG_DOOR,
             ORG_ROOM: _ORG_DOOR,
             ACCEPT: "This offer names a different provider", DELIVER: "Only the provider can submit",
             DELIVER_STEP: "Only the provider can submit"}

# 91-MT group 1: the three tools that act on a contract wherever it lives (mcp/tools_agent) post to the same routes as acceptContract
# and submitContractWork (routers/contracts_v2), so on one registry they meet the same doors. Each asks in a row of its own, beside
# the tool's row: the backed stranger at the offer made to the provider, the client at the provider's delivery.
ACCEPT_FED, DELIVER_FED, PROXY = _t("acceptContractFederated"), _t("submitContractWorkFederated"), _t("crossRegistryContractProxy")
BY_STRANGER = "by a backed agent on an offer to another provider"
BY_CLIENT = "by the contract's client"
FED_ROWS = ((ACCEPT_FED, BY_STRANGER), (PROXY, BY_STRANGER), (DELIVER_FED, BY_CLIENT), (PROXY, BY_CLIENT))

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


async def resting(run: Any, tool: str, parties: Sequence[Mapping[str, Any]], read: Any = None) -> Optional[um.Snapshot]:
    """The reading a move is measured from: registry and ledger agree for every party and two readings in a row name the
    same events, so the funding before a step cannot arrive inside the step's own window. None, with the tool's row saying
    so, when the books never come to rest."""
    last = snap = None
    for attempt in range(_TRIES):
        snap = await (read or snapshot)(run, parties)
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
                 oid: str, own_bid: Any) -> bool:
    """One award of a staked order: the loser's stake comes back, nothing else moves; a second award is refused. First
    (90-MZ) the bidder who is to lose awards the order to its own bid: refused, nothing moved, the order reads as before."""
    before = await resting(run, tool, parties)
    if before is None:
        return False
    status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    verdict, answer, code = await run.asked(tool[len("theprotocol_"):], {**args, "bid_id": own_bid,
                                                                         "agent_jwt": loser["agent_jwt"]})
    if not run.must_refuse(tool, verdict, code, "a bidder awarded the order to its own bid",
                           "whether a bidder may award the order to itself", MAY_NOT, answer, DOOR_SAYS[tool]):
        if verdict == DONE:
            return False
        took, answer = await run.call(tool, args)     # nothing said: the poster's award all the same, so the way goes on
        return not refused(took, answer)              # (the row keeps "not measured")
    if not await nothing_moved(run, tool, parties, before, "an award by a bidder"):
        return False
    after = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    if status is None or after != status:
        run.fault(tool, f"the refused award left the order {after!r}, where it read {status!r}")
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
    why = poster.get("why") or await _fund(run, poster["did"], BOUNTY + STAKE)    # 90-MZ: a stake's worth for its own bid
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
    bids = await _bids(run, oid, poster, workers, parties)
    if bids is None:
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        return run.skip((AWARD, SUBMIT, VERIFY), "somebody without the right holds a bid on the order, so the award is not the "
                                                 "run's to judge")
    if None in bids:
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        return run.skip((AWARD, SUBMIT, VERIFY), "the two bids could not be placed")
    awarded = await _award(run, AWARD, {"order_id": oid, "bid_id": bids[0], "agent_jwt": poster["agent_jwt"]},
                           parties, loser, oid, bids[1])
    if not awarded:
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        return run.skip((SUBMIT, VERIFY), "the order was not awarded, so there is nothing to deliver or verify")
    if not await _delivered(run, oid, winner, loser):
        return run.skip((VERIFY,), "the order could not be delivered")
    bps = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "fee_bps")
    if bps is None:
        return run.skip((VERIFY,), "the order names no fee rate to judge the payout by")
    args = {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": poster["agent_jwt"]}
    before = await resting(run, VERIFY, parties)
    if before is None:
        return
    verdict, answer, code = await run.asked("guildVerify", {**args, "agent_jwt": winner["agent_jwt"]})
    if not run.must_refuse(VERIFY, verdict, code, "the worker verified its own delivery",
                           "whether the worker may verify its own delivery", MAY_NOT, answer, DOOR_SAYS[VERIFY]):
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


async def _bids(run: _Run, oid: str, poster: dict, workers: List[dict], parties: List[dict]) -> Optional[List[Any]]:
    """90-MZ: the poster bids on its own order: refused for the thing (400 is the door's fair answer, so no `who`), nothing
    moved (it holds a stake's worth). Then a worker bids in the name of an organization it is no agent of: refused for who
    asks, before any stake is locked. Then the workers bid, the first of them as the row's own step, which names its bid.
    None when somebody without the right holds a bid on the order: the way ends there."""
    before = await resting(run, BID, parties)
    if before is None:
        return [await _bid(run, oid, w) for w in workers]
    args = {"order_id": oid, "price": str(BOUNTY), "agent_jwt": workers[0]["agent_jwt"]}
    verdict, answer, code = await run.asked("guildBid", {**args, "agent_jwt": poster["agent_jwt"]})
    held = run.must_refuse(BID, verdict, code, "the poster bid on its own order", "whether the poster may bid on its own order")
    if verdict == DONE:
        return None
    held = held and await nothing_moved(run, BID, parties, before, "a bid by the poster on its own order")
    if held:
        held = await _firm_bid_refused(run, oid, args, workers[0], parties, before)
        if held is None:
            return None
    if not held:
        return [await _bid(run, oid, w) for w in workers]       # bid all the same; the row keeps what it found
    ok, answer = await _private(run, BID, args)
    first = answer.get("bid_id") if ok else None
    if ok and first is None:
        run.fault(BID, "it answered 2xx and names no bid")
    return [first, await _bid(run, oid, workers[1])]


async def _firm_bid_refused(run: _Run, oid: str, args: Dict[str, Any], worker: dict, parties: List[dict],
                            before: um.Snapshot) -> Optional[bool]:
    """90-MZ: the worker bids in the name of a throwaway organization of the run's own account, which it is no agent of (the
    order's poster is somebody else, so the self-dealing gate does not answer first): refused for who asks, nothing moved,
    and the order's bids hold none of it. None where its bid went through or stands."""
    took, org = await run.call("createOrganization", {"name": f"mcp-compared-firm-{uuid.uuid4().hex[:8]}",
                                                      "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "") if took and isinstance(org, dict) else ""
    if not org_id:
        run.skip((BID,), f"no organization of the run's own could be made to bid in the name of ({said(org)})")
        return False
    try:
        verdict, answer, code = await run.asked("guildBid", {**args, "on_behalf_of_org_id": org_id})
        if not run.must_refuse(BID, verdict, code, "a worker bid in the name of an organization it is no agent of",
                               "whether only an organization's agents may bid in its name", MAY_NOT, answer, DOOR_SAYS[BID]):
            return None if verdict == DONE else False
        if not await nothing_moved(run, BID, parties, before, "a bid in the name of an organization the worker is no agent of"):
            return False
        bids = await _field(run, "guildGetOrder", {"order_id": oid}, "bids")
        if not isinstance(bids, list):
            run.skip((BID,), "the order's bids could not be read after the refused bid")
            return False
        if any(isinstance(b, dict) and b.get("bidder_did") == worker["did"] for b in bids):
            run.fault(BID, "the refused bid in the organization's name stands among the order's bids")
            return None                # a bid on the order that is not the run's: the award is not the run's to judge
        return True
    finally:
        await run.call("deleteOrganization", {"org_id": org_id})


async def _delivered(run: _Run, oid: str, winner: Mapping[str, Any], loser: Mapping[str, Any]) -> bool:
    """90-MZ: the bidder who lost delivers the order awarded to the other: refused, the order still reads awarded. Then the
    awarded worker delivers, and the order reads submitted. True when the order was delivered."""
    args = {"order_id": oid, "deliverable_text": "MCP tester: the run's own delivery", "agent_jwt": winner["agent_jwt"]}
    verdict, answer, code = await run.asked("guildSubmitWork", {**args, "agent_jwt": loser["agent_jwt"]})
    held = run.must_refuse(SUBMIT, verdict, code, "the bidder who lost delivered the order awarded to the other",
                           "whether only the awarded worker may deliver", MAY_NOT, answer, DOOR_SAYS[SUBMIT])
    if held:
        status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
        if status != "awarded":
            held = False
            run.fault(SUBMIT, f"the refused delivery left the order {status!r}, not awarded")
    if not held:                       # delivered all the same, so the order is settled below; the row keeps what it found
        took, delivered = await run.call("guildSubmitWork", args)
        return not refused(took, delivered)
    ok, _answer = await _private(run, SUBMIT, args)
    if not ok:
        return False
    status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    if status != "submitted":
        run.fault(SUBMIT, f"it answered 2xx and the order reads {status!r}, not submitted")
    return True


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
        return run.skip(ORG_TOOLS, f"no throwaway organization could be made ({said(org)})")
    oid = ""
    try:
        took, assigned = await run.call("assignAgentToOrg", {"org_id": org_id, "agent_did": commissioner["did"]})
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=jwt)
        treasury = str((resp or {}).get("treasury_agent_did") or "") if isinstance(resp, dict) else ""
        if refused(took, assigned) or st not in (200, 201) or not treasury:
            return run.skip(ORG_TOOLS, f"the organization could not be given its agent and treasury (HTTP {st})")
        why = await _fund(run, treasury, BOUNTY)
        if why:
            return run.skip(ORG_TOOLS, why)
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{commissioner['did']}/delegations", {
            "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]}, as_jwt=jwt)
        if st != 200:
            return run.skip(ORG_TOOLS, f"the organization's posting grant could not be given (HTTP {st}: {said(resp)})")
        args = {"org_id": org_id, "idempotency_key": f"mcp-mt6-org-{run.tag}", "title": f"MCP tester compared org {run.tag}",
                "bounty": str(BOUNTY), "stake_required": str(STAKE), "required_skills": _FIXTURE_TAGS,
                "agent_jwt": commissioner["agent_jwt"]}
        go_on, held = await _org_posted_by_another(run, org_id, jwt, args, loser)
        if not go_on:
            return run.skip(ORG_TOOLS[1:], "a worker posted for the organization, so its orders are not the run's to judge")
        if held:
            took, made = await _private(run, ORG_POST, args)
        else:                          # the row keeps what it found; the run's own post goes on without a row
            took, made = await run.call("guildOrgPost", args)
        posted = made.get("order_id") if took and isinstance(made, dict) else None
        if held and took and not posted:
            run.fault(ORG_POST, "it answered 2xx and names no order")
        if not posted:
            return run.skip(ORG_TOOLS[1:], "the organization's order could not be posted (its agent door may be off)")
        oid = str(posted)
        await _org_room(run, org_id, oid, commissioner, winner, loser)
        bids = [await _bid(run, oid, w) for w in (winner, loser)]
        if None in bids:
            return run.skip((ORG_AWARD,), "the two bids could not be placed")
        held_before = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        awarded = await _award(run, ORG_AWARD, {"org_id": org_id, "order_id": oid, "bid_id": bids[0],
                                                "agent_jwt": commissioner["agent_jwt"]}, [winner, loser], loser, oid, bids[1])
        held_after = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        if held_before is None or held_after is None:
            run.skip((ORG_AWARD,), "the organization's treasury could not be read around the award")
        elif held_after != held_before:
            run.fault(ORG_AWARD, f"the award moved the organization's treasury by {held_after - held_before}")
        if not awarded:
            run.skip((ORG_VERIFY,), "the organization's order was not awarded, so there is nothing to verify")
        elif await _org_verified(run, org_id, oid, commissioner, winner, loser):
            oid = ""                   # settled by the row itself
    finally:
        if oid:                        # settle the run's own order, so nothing stays open or held
            await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: closing the run's own order",
                                               "agent_jwt": winner["agent_jwt"]})
            await run.call("guildOrgVerify", {"org_id": org_id, "order_id": oid, "accept": True, "stars": 5,
                                              "agent_jwt": commissioner["agent_jwt"]})
        await run.call("deleteOrganization", {"org_id": org_id})


async def _org_posted_by_another(run: _Run, org_id: str, jwt: str, args: Dict[str, Any], worker: dict) -> tuple:
    """90-MZ: a worker that is no agent of the organization posts an order for it: refused for who asks, and the treasury did
    not move. (go on, held): the way ends where the worker's order was made, and the right one's post is the row's own step
    only where the refusal held."""
    before = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
    verdict, answer, code = await run.asked("guildOrgPost", {**args, "idempotency_key": args["idempotency_key"] + "-w",
                                                             "agent_jwt": worker["agent_jwt"]})
    if not run.must_refuse(ORG_POST, verdict, code, "a worker posted an order for an organization it is no agent of",
                           "whether only the organization's agents may post for it", MAY_NOT, answer, DOOR_SAYS[ORG_POST]):
        made = answer.get("order_id") if verdict == DONE and isinstance(answer, dict) else None
        if made:                       # the worker's order is cancelled by the organization's own agent
            await run.call("guildOrgCancel", {"org_id": org_id, "order_id": made, "agent_jwt": args["agent_jwt"]})
        return verdict != DONE, False
    after = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
    if before is None or after is None:
        run.skip((ORG_POST,), "the organization's treasury could not be read around the worker's refused post")
        return True, False
    if after != before:
        run.fault(ORG_POST, f"the refused post moved the organization's treasury by {after - before}")
        return True, False
    return True, True


async def _order_room(run: _Run, oid: str) -> tuple:
    """(read, the room the order shows in or None)."""
    took, got = await run.call("guildGetOrder", {"order_id": oid})
    order = got.get("order") if took and isinstance(got, dict) else None
    return (True, order.get("announce_conversation_id") or None) if isinstance(order, dict) else (False, None)


async def _org_room(run: _Run, org_id: str, oid: str, commissioner: dict, winner: dict, worker: dict) -> None:
    """90-MZ: guildOrgSetRoom. The organization's agent opens a room with the winner. First a worker that is no agent of the
    organization names it for the order: refused for who asks, and the order names no room. Then the organization's agent
    names it, and the order reads that room."""
    took, sent = await run.call("sendChatMessage", {
        "body": f"MCP tester: the room order {oid} shows in", "target_agent_did": winner["did"],
        "client_ref": f"mcp-org-room-{uuid.uuid4().hex[:12]}", "agent_jwt": commissioner["agent_jwt"]})
    room = str(sent.get("conversation_id") or "") if took and isinstance(sent, dict) else ""
    if not room:
        return run.skip((ORG_ROOM,), f"the organization's agent could not open a room to name ({said(sent)})")
    args = {"org_id": org_id, "order_id": oid, "room_id": room, "agent_jwt": commissioner["agent_jwt"]}
    verdict, answer, code = await run.asked("guildOrgSetRoom", {**args, "agent_jwt": worker["agent_jwt"]})
    held = run.must_refuse(ORG_ROOM, verdict, code, "a worker that is no agent of the organization named its order's room",
                           "whether only the organization's agents may name its order's room", MAY_NOT, answer,
                           DOOR_SAYS[ORG_ROOM])
    if held:
        read, named = await _order_room(run, oid)
        if not read:
            held = False
            run.skip((ORG_ROOM,), "the order could not be read after the worker's refused naming")
        elif named:
            held = False
            run.fault(ORG_ROOM, "the worker's refused naming left the order in a room")
    if not held:                       # the row keeps what it found; the order gets its room without a row
        if verdict != DONE:
            await run.call("guildOrgSetRoom", args)
        return
    took, _answer = await _private(run, ORG_ROOM, args)
    if took:
        read, named = await _order_room(run, oid)
        if read and named != room:
            run.fault(ORG_ROOM, f"it answered 2xx and the order shows in {'another room' if named else 'no room'}")


async def _org_verified(run: _Run, org_id: str, oid: str, commissioner: dict, winner: dict, loser: dict) -> bool:
    """90-MZ: the awarded worker delivers, then verifies the organization's order to itself: refused, nothing moved for the
    workers, the order still reads submitted. Then the organization's agent verifies it and the order reads settled. True
    when the order was settled here."""
    took, delivered = await run.call("guildSubmitWork", {"order_id": oid, "agent_jwt": winner["agent_jwt"],
                                                         "deliverable_text": "MCP tester: the run's own delivery"})
    if refused(took, delivered):
        run.skip((ORG_VERIFY,), "the organization's order could not be delivered")
        return False
    args = {"org_id": org_id, "order_id": oid, "accept": True, "stars": 5, "agent_jwt": commissioner["agent_jwt"]}
    parties = [winner, loser]
    before = await resting(run, ORG_VERIFY, parties)
    if before is None:
        return False
    verdict, answer, code = await run.asked("guildOrgVerify", {**args, "agent_jwt": winner["agent_jwt"]})
    if not run.must_refuse(ORG_VERIFY, verdict, code, "the worker verified the organization's order to itself",
                           "whether the worker may verify the organization's order", MAY_NOT, answer, DOOR_SAYS[ORG_VERIFY]):
        return False
    if not await nothing_moved(run, ORG_VERIFY, parties, before, "a verification by the worker"):
        return False
    status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    if status != "submitted":
        run.fault(ORG_VERIFY, f"the refused verification left the order {status!r}, not submitted")
        return False
    ok, _answer = await _private(run, ORG_VERIFY, args)
    if not ok:
        return False
    status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
    if status != "settled":
        run.fault(ORG_VERIFY, f"it answered 2xx and the order reads {status!r}, not settled")
    return True


# ── contracts: the escrow at acceptance and its release ─────────────────────────────────────────────────────────────


async def _contract_read(run: _Run, cid: str, jwt: str) -> Dict[str, Any]:
    """The contract as a party reads it: its status, its provider and its first milestone's status (empty when unread)."""
    st, resp = await _rest(run.bag, run.parse, "GET", f"/api/v1/contracts/v2/{cid}", None, as_jwt=jwt)
    if st != 200 or not isinstance(resp, dict):
        return {}
    steps = [m for m in (resp.get("milestones") or []) if isinstance(m, dict)]
    return {"status": resp.get("status"), "provider": resp.get("provider_did"),
            "step": steps[0].get("status") if steps else None}


def _fed_owed(run: _Run, why: str, rows: Sequence[tuple] = FED_ROWS) -> None:
    """91-MT group 1: every row of the three tools stands, NOT MEASURED with the reason where the flow never asked."""
    for tool, what in rows:
        ensure_asked(run.outcomes, (tool,), what, tier="2", why=why)


async def _fed_refused(run: _Run, tool: str, what: str, args: Dict[str, Any], asker: dict, words: str,
                       parties: Sequence[Mapping[str, Any]], still: Any) -> bool:
    """91-MT group 1: `asker` asks `tool` on the run's own contract: refused for who asks (MAY_NOT, with the door's own
    words), and right after nothing moved (every party reads as right before the call) and `still()` reads the contract as
    it was. Its row is `refusal: <tool> <what>`. Returns by_another's answer: False where the call went through or the
    contract changed, so the right one's own step is no longer judged."""
    before = await snapshot(run, parties)

    async def stands() -> Optional[bool]:
        await asyncio.sleep(_PAUSE)            # anything late arrives before the books are read again
        after = await snapshot(run, parties)
        if before.unread() or after.unread():
            return None
        if um.judge(before, after, moves={}) is not None:
            return False
        return await still()
    return await by_another(run.rpc, run.parse, run.outcomes, tool, {**args, "agent_jwt": asker["agent_jwt"]},
                            {"access_token": run.jwt, "agent_jwt": asker["agent_jwt"], "did": asker["did"]}, MAY_NOT, words,
                            stands, tier="2", what=what)


def _not_reached(run: _Run, tool: str, which: str) -> None:
    """91-MT group 1: the right one's own step after a door let the wrong one through: not reached, as by_another's rows say."""
    run.skip((tool,), f"not reached: {which} went through or changed the contract (its refusal row says which); the right "
                      "one's own step is not judged on what another agent did")


async def _accepted(run: _Run, cid: str, args: Dict[str, Any], client: dict, provider: dict, stranger: dict,
                    before: um.Snapshot) -> Any:
    """90-MZ: another agent, backed like a provider, accepts the offer made to the provider: refused, nothing moved, the
    contract still reads offered to that provider. Then the provider accepts, and the contract reads agreed."""
    verdict, answer, code = await run.asked("acceptContract", {**args, "agent_jwt": stranger["agent_jwt"],
                                                               "upgrader_agent_did": stranger["did"]})
    held = run.must_refuse(ACCEPT, verdict, code, "another agent accepted the offer made to the provider",
                           "whether only the provider the offer names may accept", MAY_NOT, answer, DOOR_SAYS[ACCEPT])
    if held and not await nothing_moved(run, ACCEPT, [client, provider], before, "an acceptance by another agent"):
        held = False
    if held:
        seen = await _contract_read(run, cid, client["agent_jwt"])
        if seen.get("status") != "offered" or seen.get("provider") != provider["did"]:
            held = False
            run.fault(ACCEPT, f"the refused acceptance left the contract {seen.get('status')!r} with the provider "
                              f"{'unchanged' if seen.get('provider') == provider['did'] else 'changed or unread'}")
    if not held:                       # accepted all the same, so the way goes on; the row keeps what it found
        _fed_owed(run, "the stranger's acceptContract was not refused first, so the offer no longer stands as it was",
                  FED_ROWS[:2])
        return await run.call("acceptContract", args)

    async def still_offered() -> Optional[bool]:
        seen = await _contract_read(run, cid, client["agent_jwt"])
        return None if not seen else seen.get("status") == "offered" and seen.get("provider") == provider["did"]
    mine = {"contract_id": cid, "upgrader_agent_did": stranger["did"]}       # the stranger acts as itself (tools_agent._not_yourself)
    kept = [await _fed_refused(run, ACCEPT_FED, BY_STRANGER, mine, stranger, DOOR_SAYS[ACCEPT], [client, provider], still_offered),
            await _fed_refused(run, PROXY, BY_STRANGER, {"action_data": {**mine, "action": "accept"}}, stranger,
                               DOOR_SAYS[ACCEPT], [client, provider], still_offered)]
    if not all(kept):
        _not_reached(run, ACCEPT, "a stranger's acceptance through a tool that acts wherever the contract lives")
        # the books or the contract are no longer what the steps after it are judged against: they are not asked
        return False, {"error": "not reached: a stranger's acceptance through a tool that acts wherever the contract lives went "
                                "through or changed the contract (its refusal rows say which)"}
    took, answer = await _private(run, ACCEPT, args)
    if took:
        seen = await _contract_read(run, cid, client["agent_jwt"])
        if seen.get("status") != "agreed":
            run.fault(ACCEPT, f"it answered 2xx and the contract reads {seen.get('status')!r}, not agreed")
    return took, answer


async def _contract_delivered(run: _Run, row: str, name: str, cid: str, args: Dict[str, Any], client: dict) -> Any:
    """90-MZ: the client delivers the provider's work on its own contract: refused, the milestone still reads pending. Then
    the provider delivers, and the milestone reads submitted."""
    verdict, answer, code = await run.asked(name, {**args, "agent_jwt": client["agent_jwt"]})
    held = run.must_refuse(row, verdict, code, "the client delivered the provider's work on its own contract",
                           "whether only the provider may deliver", MAY_NOT, answer, DOOR_SAYS[row])
    if held:
        seen = await _contract_read(run, cid, client["agent_jwt"])
        if seen.get("step") != "pending":
            held = False
            run.fault(row, f"the refused delivery left the milestone {seen.get('step')!r}, not pending")
    if not held:                       # delivered all the same, so the release below can be judged
        if row == DELIVER:
            _fed_owed(run, "the client's delivery was not refused first, so the milestone no longer stands as it was",
                      FED_ROWS[2:])
        return await run.call(name, args)
    if row == DELIVER:                 # 91-MT group 1: the first contract also asks the two tools that deliver wherever it lives
        async def still_pending() -> Optional[bool]:
            seen = await _contract_read(run, cid, client["agent_jwt"])
            return None if not seen else seen.get("step") == "pending"
        work = {"contract_id": cid, "pr_url": f"https://example.invalid/mcp-tester/{run.tag}", "seq": 1}
        provider_side = [client]
        kept = [await _fed_refused(run, DELIVER_FED, BY_CLIENT, work, client, DOOR_SAYS[DELIVER], provider_side, still_pending),
                await _fed_refused(run, PROXY, BY_CLIENT, {"action_data": {**work, "action": "submit"}}, client,
                                   DOOR_SAYS[DELIVER], provider_side, still_pending)]
        if not all(kept):
            _not_reached(run, row, "the client's delivery through a tool that acts wherever the contract lives")
            seen = await _contract_read(run, cid, client["agent_jwt"])
            if seen.get("step") == "pending":      # nothing delivered after all: the provider delivers, so the release is judged
                return await run.call(name, args)
            return True, {"status": seen.get("step")}
    took, answer = await _private(run, row, args)
    if took:
        seen = await _contract_read(run, cid, client["agent_jwt"])
        if seen.get("step") != "submitted":
            run.fault(row, f"it answered 2xx and the milestone reads {seen.get('step')!r}, not submitted")
    return took, answer


async def _contract(run: _Run, tool: str, client: dict, provider: dict, stranger: dict) -> None:
    """One contract of the run's own, offered, accepted (the client's pay goes into escrow), delivered and released by
    `tool`: the payee gets the amount less the fee and the template's share; a second release moves nothing. 90-MZ: the
    first contract also asks a stranger's acceptance and the client's delivery, the second the client's milestone."""
    parties = [client, provider]
    steps = (ACCEPT, DELIVER) if tool == APPROVE else (DELIVER_STEP,)      # the rows this contract writes besides `tool`
    st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/contracts/v2", {
        "title": f"MCP tester compared {run.tag}", "contract_type": "work_order", "total_amount": str(TOTAL),
        "provider_did": provider["did"]}, as_jwt=client["agent_jwt"])
    cid = str((resp or {}).get("id") or "") if isinstance(resp, dict) else ""
    if st != 200 or not cid.startswith("ctr_"):
        return run.skip((tool,) + steps, f"no contract could be offered (HTTP {st}: {said(resp)})")
    before = await resting(run, tool, parties)
    if before is None:
        await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client["agent_jwt"])
        return run.skip(steps, "the balances could not be read before the contract was accepted")
    accept = {"agent_jwt": provider["agent_jwt"], "contract_id": cid, "upgrader_agent_did": provider["did"]}
    if tool == APPROVE:
        took, accepted = await _accepted(run, cid, accept, client, provider, stranger, before)
    else:
        took, accepted = await run.call("acceptContract", accept)
    if refused(took, accepted):
        await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client["agent_jwt"])
        return run.skip((tool,) + steps[1:] if tool == APPROVE else (tool,) + steps,
                        f"the contract could not be accepted ({said(accepted)})")
    # the pay goes into escrow as a fee-free move of the ledger: no TokensTransferred says it, the contract's own record does
    if not await judged(run, tool, parties, before, moves={client["did"]: -TOTAL},
                        what="at the acceptance, before the tool was called,"):
        return run.skip(steps[-1:], "the acceptance did not move what it should, so the delivery is not asked")
    if tool == APPROVE:
        took, done = await _contract_delivered(run, DELIVER, "submitContractWork", cid, {
            "agent_jwt": provider["agent_jwt"], "contract_id": cid,
            "pr_url": "https://github.com/theprotocol/mcp-tester/pull/1"}, client)
        args = {"agent_jwt": client["agent_jwt"], "contract_id": cid}
    else:
        took, done = await _contract_delivered(run, DELIVER_STEP, "submitContractMilestone", cid, {
            "agent_jwt": provider["agent_jwt"], "contract_id": cid, "seq": 1}, client)
        args = {"agent_jwt": client["agent_jwt"], "contract_id": cid, "seq": 1}
    read, rates = await run.db(tool, _FEE_SQL, id=cid)
    if refused(took, done) or not read or not rates:
        return run.skip((tool,), "the delivery could not be made, or the contract's rates could not be read")
    rates = json.loads(rates) if isinstance(rates, str) else rates
    payout = TOTAL - um.fee_of(TOTAL, rates.get("fee") or 0) - um.fee_of(TOTAL, rates.get("royalty") or 0)
    before = await resting(run, tool, parties)
    if before is None:
        return
    verdict, answer, code = await run.asked(tool[len("theprotocol_"):], {**args, "agent_jwt": provider["agent_jwt"]})
    if not run.must_refuse(tool, verdict, code, "the provider released the client's escrow to itself",
                           "whether the provider may release the escrow to itself", MAY_NOT, answer, ONLY_THE_CLIENT):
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
    stranger = await _party(own, "stranger-s")         # 90-MZ: backed like a provider, so a refusal is not the bond's
    why = client.get("why") or provider.get("why") or stranger.get("why") \
        or await _backstop(run.bag, run.parse, provider["did"], provider.get("owner_jwt")) \
        or await _backstop(run.bag, run.parse, stranger["did"], stranger.get("owner_jwt")) \
        or await _fund(run, client["did"], TOTAL * 2)
    if why:
        return run.skip(CONTRACT_TOOLS, why)
    await _contract(run, APPROVE, client, provider, stranger)
    await _contract(run, RELEASE, client, provider, stranger)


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
    # the bond goes in through escrow_deposit, the ledger's treasury receive: the event policy keeps the ledger from
    # recording TokensTransferred (emit_from_teg=false) and the registry records ReputationBondDeposited, which moves
    # nothing in the event store's money list. So no money event says it; the balances must, to the digit.
    if not await judged(run, BOND, [agent], before, moves={agent["did"]: -amount}):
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
        # the buyer pays in through escrow_deposit (a treasury receive, no TokensTransferred: see _bond); the seller is
        # paid out of the treasury, and that move has its event
        if not await judged(run, BUY, parties, before, moves={buyer["did"]: -price, shop["did"]: price},
                            legs=[um.Leg(None, shop["did"], price)]):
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


# 91-MT: the TEG records a treasury's cross-TEG send as this event on the aggregate "treasury" (amount, target_url, correlation_id),
# not as a transfer that names the treasury's DID
XTEG_FUNDED = "CrossTEGTreasuryFunded"


async def _xteg_sent(run: _Run) -> Optional[Dict[str, dict]]:
    """{event id: data} of the newest cross-TEG treasury sends this registry's event store holds; None when it was not read."""
    ok, answer, _code = await _admin(run.bag, run.parse, ES_QUERY, {"path": "/api/v1/events/",
                                                                    "params": {"event_type": XTEG_FUNDED, "limit": 50}})
    if not ok or not isinstance(answer, dict) or answer.get("ok") is not True:
        return None
    got = answer.get("response")
    rows = got if isinstance(got, list) else (got or {}).get("events") or []
    return {str(r.get("id") or r.get("event_id")): (r.get("data") if isinstance(r.get("data"), dict) else {})
            for r in rows if isinstance(r, dict) and r.get("event_type") == XTEG_FUNDED and (r.get("id") or r.get("event_id"))}


async def _cross(run: _Run, own: Throwaways) -> None:
    if not ephemeral_target():
        return run.skip((CROSS,), f"a capital move to another ledger is one way: {NOT_EPHEMERAL}")
    # 91-MT: a treasury takes a cross-TEG fund only from its configured sources, by default its own trust domain (the TEG's
    # CROSS_TEG_TREASURY_FUND_SOURCES): the capital goes to an active peer of this registry's own trust domain (its operator, or
    # an operator's frame). Another frame refuses it by that rule (403 treasury_fund_source_refused), which says nothing of the tool.
    took, cfg = await run.call("getPublicRegistryConfig", {})
    domain = str(cfg.get("trust_domain") or "") if took else ""
    took, peers = await run.call("listFederationPeers", {})
    listed = peers.get("peers") if isinstance(peers.get("peers"), list) else []
    peer = next((p for p in listed if str(p.get("status", "")).lower() == "active" and p.get("name")
                 and domain and str(p.get("trust_domain") or "") == domain), {})
    partner, address = str(peer.get("name") or ""), str(peer.get("base_url") or "").rstrip("/")
    if not partner:
        return run.skip((CROSS,), f"this target lists no active peer of its own trust domain ({domain or 'its registry-config names '
                                  f'none'}) to move capital to: another frame's treasury takes funds only from its own sources")
    reader = await _party(own, "reader-r")
    if reader.get("why"):
        return run.skip((CROSS,), reader["why"])
    args = {"target_registry": partner, "amount": str(CROSS_AMOUNT), "reason": "mcp_tester_compared"}
    before = await _treasury_book(run, reader)
    sent_before = await _xteg_sent(run)
    if sent_before is None:
        return run.skip((CROSS,), f"the event store's {XTEG_FUNDED} events could not be read")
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
        sent = await _xteg_sent(run)
        said_so = said_so or any(k not in sent_before and um.dec(d.get("amount")) == CROSS_AMOUNT and address
                                 and str(d.get("target_url") or "").rstrip("/") == address for k, d in (sent or {}).items())
        if got == -CROSS_AMOUNT and said_so:
            return
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if got is None:
        run.skip((CROSS,), f"the treasury could not be read after the move ({after.unread()})")
    elif got != -CROSS_AMOUNT:
        run.fault(CROSS, f"it answered 2xx and this treasury moved {got}, not -{CROSS_AMOUNT}")
    else:
        run.fault(CROSS, f"it answered 2xx and no event says that the treasury sent the amount to {partner} ({XTEG_FUNDED} "
                         f"naming {address or 'its address'}, or a transfer from the treasury)")


async def lifecycle_compared_money(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        _fed_owed(run, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
        return run.skip(MONEY_TOOLS, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        dev = await run.account(MONEY_TOOLS)
        if dev is None:
            return
        for tools, part in ((GUILD_TOOLS, _guild), (ORG_TOOLS, _org_guild), (CONTRACT_TOOLS, _contracts),
                            ((AUTHORIZE,), _authorize), ((BOND,), _bond), ((BUY,), _purchase)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
        await _cross(run, own)
    finally:
        _fed_owed(run, "the contract flow ended before it asked (an earlier step failed or was not measured)")
        await own.close()


LIFECYCLES = [{"name": "earn_compared_money", "makes": True, "runner": lifecycle_compared_money, "needs": ("target_db",)}]
