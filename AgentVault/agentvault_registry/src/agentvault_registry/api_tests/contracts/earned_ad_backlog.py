"""The five backlog tools, on items of a throwaway organization.

earn_backlog   two throwaway developers, D (who founds the organization) and M (a member of it). proposeBacklogItem files
               an item of the organization's own (never the public protocol list); getBacklogItem reads it back against
               listBacklog; raiseBacklogHand is M's "I would take this"; D accepts it by the route (no tool accepts);
               scheduleBacklogItem posts its Guild order with a dust bounty out of the organization's treasury, read on
               the order itself; dropBacklogItem drops it after the order is cancelled, and drops a second item still only
               proposed. The treasury's dust goes back to the frame's treasury before the organization is deleted.

The order is cancelled by the organization's own route (what its owner's Cancel does; no tool rides it), and the run's own
row "backlog: ..." says whether that route freed it. Where it did not, the organization's agent door cancels it, so the
run leaves no order open.

Acting on the backlog needs an active link to the code host. No route makes one where repository accounts are off, so the
run writes the two link rows into the target's database, marked (user names 'mcpt-...', a negative host id), and removes
them before the developers are deleted; a run first removes marked rows an interrupted run left. Because it writes to the
database, it runs only where the target itself states "sandbox" (sandbox_stated), and only on the registry that governs
code; elsewhere every row is NOT MEASURED with the reason.
"""
from __future__ import annotations

import random
import secrets
from decimal import Decimal
from typing import Any, Dict, List, Optional

from agentvault_registry.api_tests.contracts.earned_agent_public import (
    DUST, _check, _d, _db_write, _org_treasury_balance, _rest, sandbox_stated,
)
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, MAY_NOT_OR_HIDDEN
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, ensure_asked, not_reached, refusal_step, said, step, tool_row, unmeasured,
)

PROPOSE = "theprotocol_proposeBacklogItem"
GET = "theprotocol_getBacklogItem"
HAND = "theprotocol_raiseBacklogHand"
SCHEDULE = "theprotocol_scheduleBacklogItem"
DROP = "theprotocol_dropBacklogItem"
TIERS = {PROPOSE: "3", GET: "1", HAND: "3", SCHEDULE: "3", DROP: "3"}
CLOSED_ROW = "backlog: the organization's own cancel route frees the order the run scheduled"

# the marks of the link rows the run writes: what a later run may remove is exactly this
LINK_PREFIX = "mcpt-"
LEFTOVERS_SQL = ("DELETE FROM repo_accounts WHERE username LIKE 'mcpt-%' AND host_user_id < 0 AND developer_id IN "
                 "(SELECT id FROM developers WHERE name LIKE 'mcp-throwaway-%')")
LINK_SQL = ("INSERT INTO repo_accounts (developer_id, username, host_user_id, state) VALUES (:d, :u, :h, 'active') "
            "ON CONFLICT DO NOTHING")
UNLINK_SQL = "DELETE FROM repo_accounts WHERE developer_id = :d AND host_user_id = :h"


# 91-MT: who may not, on the run's own organization's backlog (services/backlog)
BY_OUTSIDER = "by a developer outside the organization"
BY_MEMBER = "by a plain member"
NO_ORGANIZATION = "no organization with that id"            # services/backlog.propose: not a member, 404
NOT_A_DECIDER = ("an organization's backlog is decided by its owners, its admins and the leads of the item's "
                 "line")                                    # services/backlog._decision, 403 (NOT_DECIDER)
WHO = {PROPOSE: BY_OUTSIDER, SCHEDULE: BY_MEMBER, DROP: BY_MEMBER}


def _nm(outcomes: Dict[str, dict], why: str, tools: Optional[Dict[str, str]] = None) -> None:
    for tool, tier in (tools or TIERS).items():
        if tool not in outcomes:
            unmeasured(outcomes, tool, tier, why)
    if tools is None:                                        # 91-MT: the who rows stand too, with the same reason
        for tool, what in WHO.items():
            ensure_asked(outcomes, (tool,), what, why=why)


async def _linked(bag: Any, dev: Dict[str, Any], links: List[Dict[str, Any]]) -> Dict[str, Any]:
    """91-MT: a developer of the run's own linked to the code host as the others are (marked, removed after), or {"why"}."""
    host_id = -random.randint(1_000_000, 2_000_000_000)
    n, why_db = await _db_write(bag, LINK_SQL, {"d": int(dev["developer_id"]),
                                                "u": f"{LINK_PREFIX}{secrets.token_hex(6)}", "h": host_id})
    if why_db or n != 1:
        return {"why": f"the developer could not be linked to the code host ({why_db or n})"}
    links.append({"d": int(dev["developer_id"]), "h": host_id})
    return dev


# ── what each answer must say (pure: tests/test_mcp_backlog_lifecycle.py feeds them wrong answers) ────────────────────


def proposed_problem(answer: Any, org_id: str, title: str, bounty: str) -> Optional[str]:
    """proposeBacklogItem: the item of that organization, proposed, with its suggested bounty."""
    a = _d(answer)
    if not str(a.get("id") or ""):
        return "the answer names no item id"
    if _d(a.get("organization")).get("id") != org_id:
        return f"the item belongs to {_d(a.get('organization')).get('id')!r}, not the organization asked for"
    if a.get("title") != title or a.get("state") != "proposed":
        return f"the item reads title {a.get('title')!r}, state {a.get('state')!r}: not the item just proposed"
    if a.get("suggested_bounty") != float(bounty):
        return f"its suggested bounty reads {a.get('suggested_bounty')!r}, not {bounty}"
    return None


def item_problem(item: Any, listed: Any, item_id: str, title: str, org_id: str) -> Optional[str]:
    """getBacklogItem as a member, against the organization's own list: the same item, the same title and state."""
    a = _d(item)
    if a.get("id") != item_id or a.get("title") != title or _d(a.get("organization")).get("id") != org_id:
        return f"answered item {a.get('id')!r} ({a.get('title')!r}), not the one asked for"
    mine = [x for x in _d(listed).get("items") or [] if isinstance(x, dict) and x.get("id") == item_id]
    if len(mine) != 1:
        return f"the organization's own list holds the item {len(mine)} time(s)"
    if mine[0].get("state") != a.get("state"):
        return f"the item reads state {a.get('state')!r} and the list reads {mine[0].get('state')!r}"
    return None


def hand_problem(answer: Any, after: Any, item_id: str) -> Optional[str]:
    """raiseBacklogHand once, and the item read after it."""
    a = _d(answer)
    if a.get("item_id") != item_id or a.get("hands") != 1 or a.get("my_hand") is not True:
        return f"the answer reads {a}: expected one hand, mine, on the item asked for"
    got = _d(after)
    if got.get("hands") != 1 or got.get("my_hand") is not True:
        return f"read back, the item shows hands {got.get('hands')!r}, my_hand {got.get('my_hand')!r}"
    return None


def scheduled_problem(answer: Any, order: Any, treasury_did: str, bounty: str, before: Decimal,
                      after: Optional[Decimal]) -> Optional[str]:
    """scheduleBacklogItem: the item scheduled, its order posted by the treasury with the bounty, the treasury down by it."""
    a = _d(answer)
    oid = _d(a.get("links")).get("order_id")
    if a.get("state") != "scheduled" or not oid:
        return f"the item reads state {a.get('state')!r} and order {oid!r}: not scheduled with an order"
    o = _d(order)
    o = _d(o.get("order")) or o
    if o.get("order_id", o.get("id")) != oid:
        return f"the order read back is {o.get('order_id', o.get('id'))!r}, not {oid!r}"
    if o.get("poster_did") != treasury_did:
        return f"the order's poster is {o.get('poster_did')!r}, not the organization's treasury"
    if Decimal(str(o.get("bounty"))) != Decimal(bounty):
        return f"the order's bounty reads {o.get('bounty')!r}, not {bounty}"
    if o.get("status") != "open":
        return f"the order is {o.get('status')!r}, not open"
    if after is None or after != before - Decimal(bounty):
        return f"the treasury holds {after} after the schedule; it held {before} and the bounty is {bounty}"
    return None


def dropped_problem(answer: Any, after: Any, reason: str) -> Optional[str]:
    """dropBacklogItem, and the item read after it."""
    a, b = _d(answer), _d(after)
    if a.get("state") != "dropped" or a.get("drop_reason") != reason:
        return f"the answer reads state {a.get('state')!r}, reason {a.get('drop_reason')!r}: not the drop just made"
    if b.get("state") != "dropped" or b.get("drop_reason") != reason:
        return f"read back, the item is {b.get('state')!r} with reason {b.get('drop_reason')!r}"
    return None


def closed_problem(status: int, answer: Any, order_status: Optional[str]) -> Optional[str]:
    """The organization's own cancel route: 200, and the order then reads cancelled."""
    if status != 200:
        return f"the organization's own cancel route answered HTTP {status}: {said(answer)}"
    if order_status != "cancelled":
        return f"the route answered 200 and the order reads {order_status!r}, not cancelled"
    return None


async def _order_status(rpc: Any, parse: Any, order_id: str, jwt: str) -> Optional[str]:
    ok, body, _code = await rpc("theprotocol_guildGetOrder", {"order_id": order_id}, jwt=jwt, timeout=30)
    o = _d(parse(body)) if ok else {}
    o = _d(o.get("order")) or o
    return str(o.get("status")) if o.get("status") else None


async def _cancel_by_agent_door(rpc: Any, parse: Any, bag: Any, t: Throwaways, owner: Dict[str, Any], org_id: str,
                                order_id: str) -> str:
    """The cleanup where the owner's route fails: an agent of the run with the organization's post-for-org grant cancels
    through the agent door. Returns why it could not, or ""."""
    c = await t.agent(owner, "canceller")
    if c.get("why"):
        return f"no agent of the run's own ({c['why']})"
    ok, _body, code = await rpc("theprotocol_assignAgentToOrg", {"org_id": org_id, "agent_did": c["did"]},
                                jwt=owner["access_token"], timeout=30)
    if not ok:
        return f"the agent could not be assigned to the organization (HTTP {code})"
    st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{c['did']}/delegations", {
        "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]},
        as_jwt=owner["access_token"])
    if st != 200:
        return f"the agent got no grant of the organization (HTTP {st}: {said(resp)})"
    ok, body, code = await rpc("theprotocol_guildOrgCancel", {
        "org_id": org_id, "order_id": order_id, "reason": "MCP tester: the run's own order"}, jwt=c["agent_jwt"],
        timeout=30)
    return "" if ok else f"guildOrgCancel answered HTTP {code}: {said(parse(body))}"


# ── the lifecycle ────────────────────────────────────────────────────────────────────────────────────────────────


async def lifecycle_earn_backlog(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_backlog."""
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        return _nm(outcomes, "the backlog needs a code-host link, which the run writes into the database, so only "
                             f"where the target itself states 'sandbox': {why}")
    ok, body, code = await rpc("theprotocol_getCodeChangeAuthority", {}, jwt=bag.developer_jwt, timeout=30)
    if not (ok and _d(parse(body)).get("self") is True):
        return _nm(outcomes, "the backlog is kept on the registry that governs code, and this is not it "
                             f"(getCodeChangeAuthority HTTP {code})")
    _n, why_db = await _db_write(bag, LEFTOVERS_SQL, {})
    if why_db:
        return _nm(outcomes, f"the target's database could not be written ({why_db})")

    t = Throwaways(rpc, parse, bag, "backlog")
    links: List[Dict[str, Any]] = []
    stray: List[str] = []                                    # 91-MT: an item another was let file, dropped after
    org_id, djwt, treasury_did, order_id = "", "", "", ""
    try:
        d = await t.developer("backlog-owner")
        m = await t.developer("backlog-member")
        if d.get("why") or m.get("why"):
            return _nm(outcomes, f"no two developers of the run's own: {d.get('why') or m.get('why')}")
        djwt, mjwt = d["access_token"], m["access_token"]
        for dev in (d, m):
            host_id = -random.randint(1_000_000, 2_000_000_000)
            n, why_db = await _db_write(bag, LINK_SQL, {"d": int(dev["developer_id"]),
                                                        "u": f"{LINK_PREFIX}{secrets.token_hex(6)}", "h": host_id})
            if why_db or n != 1:
                return _nm(outcomes, f"the run's developer could not be linked to the code host ({why_db or n})")
            links.append({"d": int(dev["developer_id"]), "h": host_id})

        ok, body, code = await rpc("theprotocol_createOrganization", {
            "name": f"mcp-fixture-backlog-{secrets.token_hex(4)}",
            "description": "The MCP tester's organization: deleted after its run."}, jwt=djwt, timeout=60)
        org_id = str(_d(parse(body)).get("id") or "") if ok else ""
        if not org_id:
            return _nm(outcomes, f"no organization of the run's own (HTTP {code})")
        ok, body, code = await rpc("theprotocol_inviteOrganizationMember",
                                   {"org_id": org_id, "email": m["email"], "role": "member"}, jwt=djwt, timeout=60)
        token = str(_d(parse(body)).get("token") or "") if ok else ""
        ok2, _b, code2 = (await rpc("theprotocol_acceptOrgInvitation", {"token": token}, jwt=mjwt, timeout=60)
                          if token else (False, {}, code))
        if not ok2:
            return _nm(outcomes, f"the run's member could not join its organization (HTTP {code}, {code2})")

        def item_args(title: str) -> Dict[str, Any]:
            return {"scope": "organization", "organization_id": org_id, "title": title, "kind": "test", "size": "S",
                    "problem": "An item the MCP tester filed to read back and drop.", "proof": "It is read back.",
                    "suggested_bounty": float(DUST)}

        title = f"mcp-fixture backlog {secrets.token_hex(4)}"
        ok, made = await step(rpc, parse, PROPOSE, "3", item_args(title), djwt, outcomes)
        item_id = str(_d(made).get("id") or "")
        if ok:
            _check(outcomes, PROPOSE, proposed_problem(made, org_id, title, DUST))
        if not item_id:
            return _nm(outcomes, "no item of the run's own was filed (see proposeBacklogItem's row)")
        ok, got = await step(rpc, parse, GET, "1", {"item_id": item_id}, mjwt, outcomes)
        if ok:
            st_l, listed = await _rest(bag, parse, "GET", "/api/v1/backlog", as_jwt=mjwt,
                                       params={"organization_id": org_id})
            _check(outcomes, GET, item_problem(got, listed, item_id, title, org_id) if st_l == 200
                   else f"the organization's own list answered HTTP {st_l}")
            # 90-MX: the item filed is what the member reads and the organization's own list holds once: proposeBacklogItem's row too
            if st_l == 200:
                _check(outcomes, PROPOSE, item_problem(got, listed, item_id, title, org_id))
        s = await t.developer("backlog-stranger")
        if not s.get("why"):
            await refusal_step(rpc, parse, GET, "1", {"item_id": item_id}, s["access_token"], outcomes,
                               "an item of an organization the caller does not belong to", codes=(404,))
        # 91-MT: a developer outside the organization, linked like the others, files an item into its backlog
        outsider = await _linked(bag, s, links) if not s.get("why") else s
        stitle = f"mcp-fixture backlog not theirs {secrets.token_hex(4)}"

        async def no_item_of_theirs() -> Optional[bool]:
            st_l, listed = await _rest(bag, parse, "GET", "/api/v1/backlog", as_jwt=djwt, params={"organization_id": org_id})
            if st_l != 200:
                return None
            theirs = [str(i.get("id")) for i in _d(listed).get("items") or [] if isinstance(i, dict) and i.get("title") == stitle]
            stray.extend(x for x in theirs if x not in stray)
            return not theirs
        await by_another(rpc, parse, outcomes, PROPOSE, item_args(stitle), outsider, MAY_NOT_OR_HIDDEN, NO_ORGANIZATION,
                         no_item_of_theirs, what=BY_OUTSIDER)
        ok, hand = await step(rpc, parse, HAND, "3", {"item_id": item_id}, mjwt, outcomes)
        if ok:
            st_g, after = await _rest(bag, parse, "GET", f"/api/v1/backlog/{item_id}", as_jwt=mjwt)
            _check(outcomes, HAND, hand_problem(hand, after, item_id) if st_g == 200
                   else f"the item could not be read back (HTTP {st_g})")
        await refusal_step(rpc, parse, HAND, "3", {"item_id": item_id}, mjwt, outcomes, "a second hand on the item",
                           codes=(409,), text="already")

        second = f"mcp-fixture backlog second {secrets.token_hex(4)}"
        ok2, body2, _c = await rpc(PROPOSE, item_args(second), jwt=djwt, timeout=60)
        second_id = str(_d(parse(body2)).get("id") or "") if ok2 else ""
        drop_judged = True
        if second_id:                                        # 91-MT: a plain member drops an item it did not propose

            async def second_proposed() -> Optional[bool]:
                st_g, it = await _rest(bag, parse, "GET", f"/api/v1/backlog/{second_id}", as_jwt=djwt)
                return None if st_g != 200 else _d(it).get("state") == "proposed"
            drop_judged = await by_another(rpc, parse, outcomes, DROP, {"item_id": second_id, "reason": "not mine to drop"},
                                           m, MAY_NOT, NOT_A_DECIDER, second_proposed, what=BY_MEMBER)
        else:
            ensure_asked(outcomes, (DROP,), BY_MEMBER, why="the second item was not filed")

        st_a, acc = await _rest(bag, parse, "POST", f"/api/v1/backlog/{item_id}/accept", {}, as_jwt=djwt)
        if st_a != 200:
            _nm(outcomes, f"the item could not be accepted by its owner (HTTP {st_a}: {str(_d(acc))[:120]})",
                {SCHEDULE: "3"})
        else:
            st_t, resp = await _rest(bag, parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=djwt)
            treasury_did = str(_d(resp).get("treasury_agent_did") or "")
            funded = 0
            if treasury_did:
                funded, _r = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
                    "target_agent_did": treasury_did, "amount": DUST, "reason": "admin_grant",
                    "reference_id": f"mcp-fixture-backlog-{secrets.token_hex(6)}"})
            before = await _org_treasury_balance(bag, parse, org_id, djwt) if funded == 200 else None
            if before is None or before < Decimal(DUST):
                _nm(outcomes, f"the organization's treasury could not be made and funded (HTTP {st_t}, fund {funded}, "
                              f"holds {before})", {SCHEDULE: "3"})
            else:
                seen: List[str] = []

                async def still_accepted() -> Optional[bool]:  # 91-MT: a plain member schedules the accepted item first
                    st_g, it = await _rest(bag, parse, "GET", f"/api/v1/backlog/{item_id}", as_jwt=djwt)
                    held = await _org_treasury_balance(bag, parse, org_id, djwt)
                    if st_g != 200 or held is None:
                        return None
                    oid = str(_d(_d(it).get("links")).get("order_id") or "")
                    seen.extend([oid] if oid else [])
                    return _d(it).get("state") == "accepted" and not oid and held == before
                judged = await by_another(rpc, parse, outcomes, SCHEDULE, {"item_id": item_id, "bounty": DUST,
                                                                           "deadline_seconds": 3600},
                                          m, MAY_NOT, NOT_A_DECIDER, still_accepted, what=BY_MEMBER)
                ok, sched = (await step(rpc, parse, SCHEDULE, "3", {"item_id": item_id, "bounty": DUST,
                                                                    "deadline_seconds": 3600}, djwt, outcomes)
                             if judged else (False, {}))
                order_id = str(_d(_d(sched).get("links")).get("order_id") or "") if judged else (seen[-1] if seen else "")
                if not judged:
                    not_reached(outcomes, SCHEDULE, what=BY_MEMBER)
                if ok:
                    ok_o, order_b, code_o = await rpc("theprotocol_guildGetOrder", {"order_id": order_id}, jwt=djwt,
                                                      timeout=30)
                    after = await _org_treasury_balance(bag, parse, org_id, djwt)
                    _check(outcomes, SCHEDULE,
                           scheduled_problem(sched, parse(order_b) if ok_o else {}, treasury_did, DUST, before, after)
                           if ok_o else f"the order it names could not be read (HTTP {code_o})")
                    ok3, again, _c3 = await rpc(SCHEDULE, {"item_id": item_id, "bounty": DUST,
                                                           "deadline_seconds": 3600}, jwt=djwt, timeout=60)
                    repeat = str(_d(_d(parse(again)).get("links")).get("order_id") or "") if ok3 else ""
                    if ok3 and repeat != order_id:
                        _check(outcomes, SCHEDULE, f"a second schedule answered another order ({repeat!r}, not "
                                                   f"{order_id!r}): one item has one order")
                    await refusal_step(rpc, parse, DROP, "3", {"item_id": item_id, "reason": "while ordered"}, djwt,
                                       outcomes, "an item whose order holds its bounty", codes=(409,), text="order")
                if order_id:
                    st_c, answer = await _rest(bag, parse, "POST",
                                               f"/api/v1/organizations/{org_id}/work-orders/{order_id}/cancel", {},
                                               as_jwt=djwt)
                    problem = closed_problem(st_c, answer, await _order_status(rpc, parse, order_id, djwt))
                    door = await _cancel_by_agent_door(rpc, parse, bag, t, d, org_id, order_id) if problem else ""
                    freed = await _order_status(rpc, parse, order_id, djwt) == "cancelled"
                    if problem and freed:
                        problem += "; the organization's agent door cancelled it instead"
                    elif not freed:
                        problem = f"{problem or 'the order is not cancelled'}; the agent door could not cancel it either " \
                                  f"({door}): order {order_id} stays open until it lapses"
                    tool_row(CLOSED_ROW, outcomes, "3", not problem, st_c, 0,
                             f"BUG-FIND: {problem}" if problem else None, {"order_id": order_id})
                    if freed:
                        order_id = ""

        reason = f"mcp-tester: done with it {secrets.token_hex(3)}"
        target = item_id if not order_id else second_id
        if not target:
            _nm(outcomes, "no item was left that may be dropped (its order is still open)", {DROP: "3"})
        elif not drop_judged:
            not_reached(outcomes, DROP, what=BY_MEMBER)
            await rpc(DROP, {"item_id": target, "reason": reason}, jwt=djwt, timeout=60)
        else:
            ok, dropped = await step(rpc, parse, DROP, "3", {"item_id": target, "reason": reason}, djwt, outcomes)
            if ok:
                st_g, after = await _rest(bag, parse, "GET", f"/api/v1/backlog/{target}", as_jwt=djwt)
                _check(outcomes, DROP, dropped_problem(dropped, after, reason) if st_g == 200
                       else f"the dropped item could not be read back (HTTP {st_g})")
        if second_id and target != second_id:                    # the proposed one goes too: nothing of the run stays open
            await rpc(DROP, {"item_id": second_id, "reason": reason}, jwt=djwt, timeout=60)
    finally:
        for sid in stray:                                        # 91-MT: an item another was let file goes too
            await rpc(DROP, {"item_id": sid, "reason": "filed by somebody outside the organization"}, jwt=djwt, timeout=60)
        for tool, what in WHO.items():
            ensure_asked(outcomes, (tool,), what, why=str((outcomes.get(tool) or {}).get("skip_reason") or "").replace(
                "NOT MEASURED: ", "", 1) or "the backlog's chain ended before this act")
        if order_id:                                             # the run broke off with its order open
            st_c, _a = await _rest(bag, parse, "POST",
                                   f"/api/v1/organizations/{org_id}/work-orders/{order_id}/cancel", {}, as_jwt=djwt)
            if st_c != 200:
                await _cancel_by_agent_door(rpc, parse, bag, t, d, org_id, order_id)
        if treasury_did:
            left = await _org_treasury_balance(bag, parse, org_id, djwt)
            if left is not None and left > 0:
                await bag.rpc_admin("theprotocol_tegTreasuryReceive", {
                    "source_agent_did": treasury_did, "amount": format(left, "f"), "reason": "mcp_tester_fixture_retired",
                    "reference_id": f"mcp-fixture-backlog-back-{treasury_did[-12:]}"}, jwt=bag.developer_jwt, timeout=30)
        for row in links:                                        # before the accounts: a link would ask the code host
            await _db_write(bag, UNLINK_SQL, row)
        if org_id:
            try:
                await rpc("theprotocol_deleteOrganization", {"org_id": org_id}, jwt=djwt, timeout=60)
            except Exception:  # noqa: BLE001 — cleanup is never a finding
                pass
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_backlog", "makes": True, "runner": lifecycle_earn_backlog, "needs": ("target_db",)},
]
