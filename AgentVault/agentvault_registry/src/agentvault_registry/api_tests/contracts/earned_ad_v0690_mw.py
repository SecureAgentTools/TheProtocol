"""The writing tools that had no row reading their effect back, each now called once and read back (order 90-MW).

signOutAgentEverywhere        the owner signs the run's agent out: the stored credential counter moved by one, the old
                              token is refused with the sentence for an ended token, a new sign-in works at once; the
                              same call by another person is refused and moves nothing.
adminSignOutAgentEverywhere   the same, by the administrator, on the run's second agent.
createContract                an offer to the run's provider: the contract read shows it waiting, for that provider and
                              that amount, and nothing is held at the offer.
refuseContract                the provider refuses that offer: the contract read says cancelled with a "refused" event
                              carrying the reason, and no unit moved; the client cannot refuse it, and a second
                              refusal is refused.
cancelContract                a second offer, withdrawn by the client: the contract read says cancelled. First (90-MZ)
                              the provider withdraws it: refused as the one who did not make it, and it still reads offered.
rejectContractMilestone       an accepted contract whose milestone was delivered, rejected by the client: the contract
                              reads disputed, the milestone rejected and the dispute the answer named, and nothing
                              moves (the escrow stays); the provider cannot reject. The run then rules that dispute for
                              the client (updateDisputeRuling): the escrow comes back to the client once, with its
                              event, the provider gets nothing, and the contract reads completed with nothing held.
                              One row for the whole way.

Units are judged as everywhere in the tester (earned_ad_compared_money): both parties' balances on the registry and the
ledger, what each holds, and the money events that name them.

Every row is `admin_effect: <tool>`; the run's people, agents and contracts are its own, made only where the target
itself states "sandbox", and taken away.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund, judged, nothing_moved, resting
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT_OR_HIDDEN, MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _d, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import (Throwaways, call_verdict, effect, effect_name,
                                                                      effect_unmeasured, lc, said)

SIGN_OUT = "theprotocol_signOutAgentEverywhere"
ADMIN_SIGN_OUT = "theprotocol_adminSignOutAgentEverywhere"
CREATE = "theprotocol_createContract"
REFUSE = "theprotocol_refuseContract"
CANCEL = "theprotocol_cancelContract"
REJECT = "theprotocol_rejectContractMilestone"
RULING = "theprotocol_updateDisputeRuling"
SIGN_OUT_TOOLS = (SIGN_OUT, ADMIN_SIGN_OUT)
CONTRACT_TOOLS = (CREATE, REFUSE, CANCEL, REJECT)
TOOLS = SIGN_OUT_TOOLS + CONTRACT_TOOLS

FUND, TOTAL = Decimal("5"), Decimal("2")
REASON = "MCP tester: the run's own offer, refused on purpose"
ENDED = "this token ended"                      # security.AGENT_SIGNED_OUT, the sentence for a token the counter ended
NOT_YOURS = "No such agent"                     # services/agent_sign_out: another person's agent reads as none
ONLY_PROVIDER = "Only the provider this offer was made to can refuse it"
ONLY_CLIENT = "Only the client can reject"
ONLY_CLIENT_WITHDRAWS = "Only the client can withdraw an offer"
_EPOCH_SQL = "SELECT coalesce(credential_epoch, 0) FROM agents WHERE did = :d"


def _dec(v: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None


async def _contract(run: _Run, who: dict, cid: str) -> dict:
    took, read = await run.call("theprotocol_getContractV2", {"contract_id": cid, "agent_jwt": who["agent_jwt"]})
    return _d(read) if took and isinstance(read, dict) and not read.get("error") else {}


async def _rest_as(run: _Run, token: str) -> tuple:
    """The agent's own profile through REST with `token`: the MCP bridge turns an ended token into an anonymous caller,
    so only the route itself shows the sentence."""
    return await _rest(run.bag, run.parse, "GET", "/api/v1/agents/me", as_jwt=token)


# ── signing out everywhere ───────────────────────────────────────────────────────────────────────────────────────


async def _sign_out(run: _Run, tool: str, agent: dict, stranger_jwt: str = "") -> None:
    """One sign-out everywhere: the counter moved by one, the old token refused with its sentence, a new one works."""
    old = agent["agent_jwt"]
    st, _me = await _rest_as(run, old)
    read, before = await run.db(tool, _EPOCH_SQL, d=agent["did"])
    if st != 200 or not read or before is None:
        return run.skip((tool,), f"before the sign-out the agent's token opened its profile with HTTP {st} and its counter "
                                 f"read {'nothing' if not read else before!r}, so a refusal afterwards would prove nothing")
    if stranger_jwt:                    # another person's agent reads as none and nothing moves
        ok, body, code = await run.rpc(tool, {"agent_did": agent["did"]}, jwt=stranger_jwt, timeout=40)
        answer = run.parse(body) if isinstance(body, dict) else {}
        verdict = call_verdict(bool(ok), body, answer if isinstance(answer, dict) else {}, code)
        if not run.must_refuse(tool, verdict, code, "another person signed the run's agent out",
                               "whether another person may sign the agent out", MAY_NOT_OR_HIDDEN):
            return
        if NOT_YOURS not in said(answer):
            return run.fault(tool, f"another person was refused, but not as for an agent that is not theirs ({said(answer)[:120]})")
    if tool == ADMIN_SIGN_OUT:
        ok, _answer = await effect(run.bag, run.parse, tool, {"agent_did": agent["did"]}, run.outcomes)
    else:
        ok, _answer = await run.write(tool, {"agent_did": agent["did"]})
    if not ok:
        return
    read, after = await run.db(tool, _EPOCH_SQL, d=agent["did"])
    st_old, said_old = await _rest_as(run, old)
    took, fresh = await run.call("theprotocol_getAgentToken", {"client_id": agent["client_id"],
                                                               "client_secret": agent["client_secret"]})
    new = (fresh.get("access_token") or fresh.get("token")) if took else None
    st_new = (await _rest_as(run, new))[0] if new else 0
    if new:
        agent["agent_jwt"] = new
    if not read or after is None:
        return run.skip((tool,), "the agent's credential counter could not be read after the sign-out")
    if int(after) != int(before) + 1:
        return run.fault(tool, f"it answered 2xx and the agent's credential counter reads {after!r}, not {int(before) + 1}")
    if st_old != 401 or ENDED not in said(said_old):
        return run.fault(tool, f"after the sign-out the old token opens the agent's profile with HTTP {st_old} "
                               f"({said(said_old)[:100]}), not 401 for an ended token")
    if st_new != 200:
        run.fault(tool, f"after the sign-out a new sign-in {'answered no token' if not new else f'opens nothing (HTTP {st_new})'}")


# ── offers ─────────────────────────────────────────────────────────────────────────────────────────────────────────
# Units are judged as everywhere in the tester (earned_ad_compared_money): both parties' balances on the registry and the
# ledger, what each holds, and the money events that name them; a call that must move nothing is held to that too.


async def _offer(run: _Run, client: dict, provider: dict, tag: str, *, measured: bool) -> str:
    args = {"title": f"MCP tester 90-MW {tag} {run.tag}", "total_amount": str(TOTAL), "provider_did": provider["did"],
            "agent_jwt": client["agent_jwt"]}
    if measured:
        ok, made = await run.write(CREATE, args)
    else:
        ok, made = await run.call(CREATE, args)
    cid = str(_d(made).get("id") or _d(made).get("contract_id") or "") if ok else ""
    return cid if cid.startswith("ctr_") else ""


async def _offers(run: _Run, client: dict, provider: dict) -> None:
    parties = [client, provider]
    before = await resting(run, CREATE, parties)
    if before is None:
        return run.skip((REFUSE,), "the books did not come to rest before the offer")
    cid = await _offer(run, client, provider, "refused", measured=True)
    if not cid:
        return run.skip((CREATE, REFUSE), "no offer of the run's own could be made")
    read = await _contract(run, client, cid)
    if read.get("status") != "offered" or read.get("provider_did") != provider["did"] \
            or _dec(read.get("total_amount")) != TOTAL:
        run.fault(CREATE, f"it answered with {cid} and the contract read says status={read.get('status')!r}, "
                          f"provider={str(read.get('provider_did'))[-12:]!r}, total={read.get('total_amount')!r}")
        return run.skip((REFUSE,), "the offer it would refuse does not read as made")
    if not await nothing_moved(run, CREATE, parties, before, "an offer (nothing is held before it is accepted)"):
        return run.skip((REFUSE,), "the offer it would refuse moved units already, so what the refusal moves is not its own")

    verdict, answer, code = await run.asked(REFUSE, {"contract_id": cid, "reason": REASON, "agent_jwt": client["agent_jwt"]})
    if not run.must_refuse(REFUSE, verdict, code, "the client refused the offer it made itself",
                           "whether the client may refuse its own offer", MAY_NOT):
        return
    if ONLY_PROVIDER not in said(answer):
        return run.fault(REFUSE, f"the client was refused, but not as the one who made the offer ({said(answer)[:120]})")
    ok, _answer = await run.write(REFUSE, {"contract_id": cid, "reason": REASON, "agent_jwt": provider["agent_jwt"]})
    if not ok:
        return
    read = await _contract(run, client, cid)
    refused = [e for e in read.get("events") or [] if isinstance(e, dict) and e.get("event_type") == "refused"]
    if read.get("status") != "cancelled":
        return run.fault(REFUSE, f"it answered 2xx and the contract reads status={read.get('status')!r}, not cancelled")
    if len(refused) != 1 or _d(refused[0].get("payload")).get("reason") != REASON:
        return run.fault(REFUSE, f"the contract holds {len(refused)} 'refused' event(s), and not the reason that was given")
    if not await nothing_moved(run, REFUSE, parties, before, "a refused offer"):
        return
    verdict, _answer, code = await run.asked(REFUSE, {"contract_id": cid, "reason": REASON,
                                                      "agent_jwt": provider["agent_jwt"]})
    run.must_refuse(REFUSE, verdict, code, "an offer already refused was refused a second time",
                    "whether a refused offer can be refused again")


async def _withdrawn(run: _Run, client: dict, provider: dict) -> None:
    cid = await _offer(run, client, provider, "withdrawn", measured=False)
    if not cid:
        return run.skip((CANCEL,), "no offer of the run's own could be made to withdraw")
    args = {"contract_id": cid, "reason": "MCP tester: withdrawn on purpose", "agent_jwt": client["agent_jwt"]}
    verdict, answer, code = await run.asked(CANCEL, {**args, "agent_jwt": provider["agent_jwt"]})
    held = run.must_refuse(CANCEL, verdict, code, "the provider withdrew the client's offer",
                           "whether only the client may withdraw its offer", MAY_NOT, answer, ONLY_CLIENT_WITHDRAWS)
    if held:
        read = await _contract(run, client, cid)
        if read.get("status") != "offered":
            held = False
            run.fault(CANCEL, f"the provider's refused withdrawal left the offer status={read.get('status')!r}, not offered")
    if not held:                       # withdrawn all the same, so no offer of the run's stays open
        await run.call(CANCEL, args)
        return
    ok, _answer = await run.write(CANCEL, args)
    if not ok:
        return
    read = await _contract(run, client, cid)
    if read.get("status") != "cancelled" or not read.get("cancelled_at"):
        run.fault(CANCEL, f"it answered 2xx and the contract reads status={read.get('status')!r}, "
                          f"cancelled_at={read.get('cancelled_at')!r}")


# ── a delivered milestone, rejected, and its dispute ruled ────────────────────────────────────────────────────────────


async def _rule_for_client(run: _Run, dispute_id: Any) -> str:
    """The run rules its own dispute for the client (its two parties are the run's own agents): the client, who filed
    it, wins, so the escrow goes back to it (services/contract_settlement: the provider's share is none). Returns why it
    could not be ruled, empty when it was."""
    rpc_admin = lc()._admin_bridge(run.bag)
    if rpc_admin is None:
        return "this flow carries no admin bridge"
    if not str(dispute_id or "").isdigit():
        return f"the rejection named no dispute ({dispute_id!r})"
    ok, body, code = await rpc_admin(RULING, {"dispute_id": int(dispute_id), "ruling": "IN_FAVOR_OF_COMPLAINANT",
                                              "note": "MCP tester: the run's own dispute, ruled for the client"},
                                     jwt=run.bag.developer_jwt, timeout=40)
    answer = run.parse(body) if isinstance(body, dict) else {}
    if not ok or not isinstance(answer, dict) or answer.get("error"):
        return f"{RULING.removeprefix('theprotocol_')} answered HTTP {code}: {said(answer)[:120]}"
    return ""


async def _close_unjudged(run: _Run, client: dict, cid: str) -> None:
    """A delivered contract the run could not judge is still closed: the client rejects it and the dispute is ruled."""
    took, answer = await run.call(REJECT, {"contract_id": cid, "seq": 1, "agent_jwt": client["agent_jwt"]})
    if took and isinstance(answer, dict):
        await _rule_for_client(run, answer.get("ddr_dispute_id"))


async def _rejected(run: _Run, client: dict, provider: dict, provider_owner_jwt: str) -> None:
    """One row for the whole way: the provider cannot reject; the client's rejection disputes the contract and keeps the
    escrow where it is; the run's ruling for the client brings the escrow back to it once, with its event, and leaves
    nothing held (90-MW, session-lead's word of 27 December 18:12Z)."""
    why = await _backstop(run.bag, run.parse, provider["did"], provider_owner_jwt)
    if why:
        return run.skip((REJECT,), f"the provider could not accept a contract: {why}")
    cid = await _offer(run, client, provider, "rejected", measured=False)
    if not cid:
        return run.skip((REJECT,), "no offer of the run's own could be made")
    took, accepted = await run.call("theprotocol_acceptContract", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                                   "upgrader_agent_did": provider["did"]})
    if not took or accepted.get("error"):
        await run.call(CANCEL, {"contract_id": cid, "agent_jwt": client["agent_jwt"]})
        return run.skip((REJECT,), f"the provider could not accept the run's contract ({said(accepted)[:120]})")
    took, delivered = await run.call("theprotocol_submitContractMilestone", {"agent_jwt": provider["agent_jwt"],
                                                                             "contract_id": cid, "seq": 1})
    if not took or delivered.get("error"):
        await _close_unjudged(run, client, cid)
        return run.skip((REJECT,), f"the provider could not deliver the milestone ({said(delivered)[:120]})")
    parties = [client, provider]
    before = await resting(run, REJECT, parties)                       # after the escrow, before the rejection
    if before is None:
        return await _close_unjudged(run, client, cid)
    args = {"contract_id": cid, "seq": 1, "reason": "MCP tester: rejected on purpose"}
    verdict, answer, code = await run.asked(REJECT, {**args, "agent_jwt": provider["agent_jwt"]})
    if not run.must_refuse(REJECT, verdict, code, "the provider rejected its own delivery",
                           "whether the provider may reject its own delivery", MAY_NOT):
        await _rule_for_client(run, answer.get("ddr_dispute_id"))         # a dispute the provider's own rejection opened
        return await _close_unjudged(run, client, cid)
    if ONLY_CLIENT not in said(answer):
        run.fault(REJECT, f"the provider was refused, but not as the one who delivered ({said(answer)[:120]})")
        return await _close_unjudged(run, client, cid)
    ok, answer = await run.write(REJECT, {**args, "agent_jwt": client["agent_jwt"]})
    if not ok:
        return
    dispute = answer.get("ddr_dispute_id")
    ruled = False
    try:
        read = await _contract(run, client, cid)
        stones = [m for m in read.get("milestones") or [] if isinstance(m, dict) and m.get("seq") == 1]
        if read.get("status") != "disputed" or not stones or stones[0].get("status") != "rejected":
            return run.fault(REJECT, f"it answered 2xx and the contract reads status={read.get('status')!r}, milestone "
                                     f"{stones[0].get('status') if stones else 'missing'!r}")
        if dispute is None or str(read.get("dispute_id")) != str(dispute):
            return run.fault(REJECT, f"the answer names dispute {dispute!r} and the contract {read.get('dispute_id')!r}")
        if not await nothing_moved(run, REJECT, parties, before, "the rejection (the escrow stays until the ruling)"):
            return
        not_ruled = await _rule_for_client(run, dispute)
        ruled = not not_ruled
        if not_ruled:
            return run.skip((REJECT,), f"the rejection disputed the contract and kept the escrow, and the run's dispute could "
                                       f"not be ruled, so the escrow's way back is not measured: {not_ruled}")
        if not await judged(run, REJECT, parties, before, moves={client["did"]: TOTAL},
                            legs=[um.Leg(None, client["did"], TOTAL)], what="after the ruling for the client,"):
            return
        read = await _contract(run, client, cid)
        if read.get("status") != "completed" or ("held" in read and _dec(read.get("held")) != 0):
            run.fault(REJECT, f"after the ruling for the client the contract reads status={read.get('status')!r}, "
                              f"held={read.get('held')!r}")
    finally:
        if not ruled:
            await _rule_for_client(run, dispute)


# ── the run ────────────────────────────────────────────────────────────────────────────────────────────────────────


async def _staged(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], tools: tuple) -> Optional[_Run]:
    """The run, where the target itself states "sandbox"; else every row of `tools` says why and None."""
    took, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        for tool in tools:
            effect_unmeasured(outcomes, tool, f"the run's own people and agents are made only where the target itself states "
                                              f"'sandbox': {why}")
        return None
    run = _Run(rpc, parse, bag, outcomes)
    run.own = Throwaways(rpc, parse, bag, "v0690-mw")
    return run


def _rest_said(outcomes: Dict[str, dict], tools: tuple, why: str) -> None:
    for tool in tools:
        if effect_name(tool) not in outcomes:
            effect_unmeasured(outcomes, tool, why)


async def lifecycle_v0690_mw_contracts(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = await _staged(rpc, parse, bag, outcomes, CONTRACT_TOOLS)
    if run is None:
        return
    try:
        owner = await run.account(CONTRACT_TOOLS)
        made = owner and await run.agents(owner, "cp", CONTRACT_TOOLS)
        if not made:
            return
        client, provider = made
        funded = await _fund(run, client["did"], FUND)
        if funded:
            return run.skip(CONTRACT_TOOLS, funded)
        for part in (_offers, _withdrawn):
            await part(run, client, provider)
        await _rejected(run, client, provider, owner["access_token"])
        _rest_said(outcomes, CONTRACT_TOOLS, "this part of the run did not reach the tool")
    except Exception as e:  # noqa: BLE001 - a part that breaks must not leave the others without a word
        _rest_said(outcomes, CONTRACT_TOOLS, f"the run broke before it reached the tool ({type(e).__name__}: {str(e)[:120]})")
    finally:
        await run.own.close()


async def lifecycle_v0690_mw_sign_out(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = await _staged(rpc, parse, bag, outcomes, SIGN_OUT_TOOLS)
    if run is None:
        return
    try:
        owner = await run.account(SIGN_OUT_TOOLS)
        stranger = owner and await run.own.developer("v0690-mw-stranger")
        if not owner or stranger.get("why"):
            return _rest_said(outcomes, SIGN_OUT_TOOLS, f"no throwaway person: {(stranger or {}).get('why') or 'see the rows'}")
        made = await run.agents(owner, "cp", SIGN_OUT_TOOLS)
        if not made:
            return
        await _sign_out(run, SIGN_OUT, made[0], stranger_jwt=stranger["access_token"])
        await _sign_out(run, ADMIN_SIGN_OUT, made[1])
        _rest_said(outcomes, SIGN_OUT_TOOLS, "this part of the run did not reach the tool")
    except Exception as e:  # noqa: BLE001
        _rest_said(outcomes, SIGN_OUT_TOOLS, f"the run broke before it reached the tool ({type(e).__name__}: {str(e)[:120]})")
    finally:
        await run.own.close()


LIFECYCLES = [{"name": "earn_v0690_mw_contracts", "makes": True, "runner": lifecycle_v0690_mw_contracts, "needs": ("target_db",)},
              {"name": "earn_v0690_mw_sign_out", "makes": True, "runner": lifecycle_v0690_mw_sign_out, "needs": ("target_db",)}]
