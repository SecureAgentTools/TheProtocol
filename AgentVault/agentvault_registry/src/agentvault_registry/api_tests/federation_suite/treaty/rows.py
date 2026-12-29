"""The rows of the refused table (87-TS): one per act a treaty with a partner root does not open, and the plain payment that it does.

Each `run` makes ONE call as a throwaway agent of side A (or of side B for the payment the other way) and returns what it answered.
A refusal comes before any lookup (a made-up order id, a fresh agent), so a refused row never depends on what the other side holds.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any, List, Optional, Tuple
from urllib.parse import urlparse

from .refused import THE_OTHER_OR_THE_TREATY, Ctx, Row
from .sides import Answer, Side, to_decimal, words_of

_HTTP_PREFIX = re.compile(r"^HTTP\s+(\d{3})\b")
_UPSTREAM = re.compile(r"\breturned HTTP\s+(\d{3})\b")      # the words of an MCP tool that passed an upstream refusal on: "sendChatMessage returned HTTP 403: ..."


def _origin(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    p = urlparse(u)
    return f"{p.scheme.lower()}://{p.netloc.lower()}" if p.scheme and p.netloc else u.lower()


def tool_answer(result: Any, refused: Optional[str]) -> Answer:
    """An MCP tool's (result, refusal words) as an Answer: a refusal carries its HTTP status when the words start with it."""
    if refused:
        m = _HTTP_PREFIX.match(refused)
        up = _UPSTREAM.search(refused)
        # the dispatcher answers 400 for a tool that failed; when the words say which status the route behind it returned, THAT is the answer's status
        return Answer(int(up.group(1)) if up else (int(m.group(1)) if m else 400), refused, result)
    return Answer(200, words_of(result), result)


async def chat_host(side: Side) -> str:
    """The chat address a side gives itself (its status route), '' when it answers none."""
    a = await side.rest("GET", "/api/v1/chat/federation/status")
    return _origin((a.body or {}).get("host_base_url", "")) if isinstance(a.body, dict) else ""


# -- probes: what an act would have left, as numbers or short strings (read before and after) ---------------------------

async def _outbox_to(ctx: Ctx) -> Any:
    host = await chat_host(ctx.b)
    a = await ctx.a.rest("GET", "/api/v1/admin/chat/federation/delivery/rows", params={"limit": 200, "peer": host or ctx.b.base_url})
    if a.status != 200:
        return f"UNREAD HTTP {a.status}"
    rows = a.body.get("rows") if isinstance(a.body, dict) else a.body
    return len(rows) if isinstance(rows, list) else f"UNREAD {words_of(a.body)[:80]}"


async def _conversations_of_a(ctx: Ctx) -> Any:
    who = await ctx.actor(ctx.a, "a")
    r, refused = await ctx.a.tool("listConversations", {"agent_jwt": who.jwt})
    if refused:
        return f"UNREAD {refused[:80]}"
    items = (r or {}).get("conversations") if isinstance(r, dict) else None
    return len(items) if isinstance(items, list) else f"UNREAD {words_of(r)[:80]}"


async def _inbox_of_b(ctx: Ctx) -> Any:
    who = await ctx.actor(ctx.b, "b")
    r, refused = await ctx.b.tool("getChatInbox", {"agent_jwt": who.jwt})
    if refused:
        return f"UNREAD {refused[:80]}"
    return words_of(r)[:300]


async def _authorizations_of_a(ctx: Ctx) -> Any:
    who = await ctx.actor(ctx.a, "a")
    r, refused = await ctx.a.tool("getMyPaymentAuthorizations", {"agent_jwt": who.jwt})
    if refused:
        return f"UNREAD {refused[:80]}"
    return words_of(r)[:300]


async def _grants_of_a(ctx: Ctx) -> Any:
    a = await ctx.a.rest("GET", "/api/v1/audit-grants")
    if a.status != 200:
        return f"UNREAD HTTP {a.status}"
    return words_of(a.body)[:300]


async def _contracts_of_a(ctx: Ctx) -> Any:
    who = await ctx.actor(ctx.a, "a")
    a = await ctx.a.rest("GET", "/api/v1/contracts/v2", jwt=who.jwt)
    if a.status != 200:
        return f"UNREAD HTTP {a.status}"
    return words_of(a.body)[:300]


# -- the acts ---------------------------------------------------------------------------------------------------------------

async def _chat_first_message(ctx: Ctx) -> Answer:
    me, you = await ctx.actor(ctx.a, "a"), await ctx.actor(ctx.b, "b")
    host = await chat_host(ctx.b)
    if not host:
        raise RuntimeError("the other side gives no chat address (host_base_url): nothing to address")
    r, refused = await ctx.a.tool("sendChatMessage", {
        "agent_jwt": me.jwt, "body": "treaty suite probe (87-TS)", "client_ref": f"treatysuite-{me.did[-8:]}",
        "target_remote_key": f"{you.did.lower()}@{host}"})
    return tool_answer(r, refused)


async def _chat_room_join(ctx: Ctx) -> Answer:
    host = await chat_host(ctx.b)
    if not host:
        raise RuntimeError("the other side gives no chat address (host_base_url): no room address can be made")
    me = await ctx.actor(ctx.a, "a")
    return await ctx.a.rest("POST", "/api/v1/chat/rooms/join", jwt=me.jwt,
                            body={"address": f"room:00000000-0000-4000-8000-treatysuite00@{host}"})


async def _guild_bid(ctx: Ctx) -> Answer:
    me = await ctx.actor(ctx.a, "a")
    return await ctx.a.rest("POST", "/api/v1/guild/cross-registry/proxy", jwt=me.jwt, body={
        "action": "bid", "order_id": "gwo_treatysuite00000000000000", "target_registry_url": ctx.b.base_url,
        "price": "1", "eta_seconds": 60, "pitch": "treaty suite probe (87-TS)"})


async def _a2a_authorize(ctx: Ctx) -> Answer:
    me, you = await ctx.actor(ctx.a, "a", fund="5"), await ctx.actor(ctx.b, "b")
    return await ctx.a.rest("POST", "/api/v1/a2a-payment/authorize", jwt=me.jwt, body={"target_agent_did": you.did, "amount": "1"})


async def _audit_grant(ctx: Ctx) -> Answer:
    return await ctx.a.rest("POST", "/api/v1/audit-grants", body={
        "scope_kind": "developer", "grantee_remote_registry": ctx.b.name, "grantee_remote_identity": "treatysuite-auditor",
        "purpose": "treaty suite probe (87-TS)", "reference": "87-TS", "expires_in_days": 1})


async def _contract_offer(ctx: Ctx) -> Answer:
    me, you = await ctx.actor(ctx.a, "a", fund="5"), await ctx.actor(ctx.b, "b")
    return await ctx.a.rest("POST", "/api/v1/contracts/v2", jwt=me.jwt, body={
        "title": "treaty suite probe (87-TS)", "provider_did": you.did, "total_amount": "1",
        "milestones": [{"title": "one", "amount": "1"}]})


async def _pay(ctx: Ctx, payer: Side, receiver: Side, amount: str) -> Answer:
    tag_p, tag_r = ("a", "b") if payer is ctx.a else ("b", "a")
    me, you = await ctx.actor(payer, tag_p, fund="20"), await ctx.actor(receiver, tag_r)
    return await payer.rest("POST", "/api/v1/teg/cross-registry-transfer", jwt=me.jwt,
                            body={"receiver_did": you.did, "amount": amount, "message": "treaty suite probe (87-TS)"})


BOARD_TRIES, BOARD_WAIT = 4, 12.0        # the network board keeps its answer for 30 s: a read just after a switch is read again


def board_expectation(own_peers: int, polled: Any, guild_on: bool) -> Tuple[bool, str]:
    """(ok, words) for one registry's board: EXACTLY the registries of its own network the board asks (see board_peers_of), one more while the Guild
    act is on (the partner's frame). A network with none of its own besides this one (one frame, no operator) polls none with the act off and exactly
    the partner's frame with it on: 0 is the right answer there, not a degraded board. One more than that with the act off is a finding (the act is not
    what it says); one fewer is a board that lost a registry. A count that is not a number is unreadable."""
    if not isinstance(polled, int) or isinstance(polled, bool):
        return False, f"the board's peers_polled reads {polled!r}, not a number"
    want = own_peers + (1 if guild_on else 0)
    state = "on" if guild_on else "off"
    return polled == want, f"polled {polled}; {own_peers} registr{'y' if own_peers == 1 else 'ies'} of its own network on the board's own list, so exactly {want} with the Guild act {state}"


def board_peers_of(licence_body: Any, sync_body: Any) -> Tuple[int, List[str]]:
    """(count, names) of the registries the Guild board asks on its own, read the way the board picks them (routers/guild.py `_active_peers`): the peer rows
    with status ACTIVE and an address that are not a frame of a partner root (typed `partner`, or a licence verdict partner or draining). The address and
    the type come from the sync page (`GET /api/v1/admin/federation-sync/peers`, which lists every row with its address), the licence verdict from the
    licence page (`GET /api/v1/admin/federation/licence/status`); an operator row typed `discovered` whose licence reads `revoked` is counted, as the board
    counts it (the public peer list leaves it out). ValueError names what could not be read: that is not measured, never a count of zero."""
    from agentvault_registry.services.federation_licence import is_partner_verdict
    lic = licence_body.get("peers") if isinstance(licence_body, dict) else None
    syn = sync_body.get("peers") if isinstance(sync_body, dict) else None
    if not isinstance(lic, list):
        raise ValueError("the licence status page lists no peers (the licence verdict of each row could not be read)")
    if not isinstance(syn, list):
        raise ValueError("the sync page lists no peers (the address and type of each row could not be read)")
    verdicts = {str(p.get("name")): p for p in lic if isinstance(p, dict) and p.get("name")}
    names: List[str] = []
    for p in syn:
        if not isinstance(p, dict) or str(p.get("status") or "").upper() != "ACTIVE" or not str(p.get("base_url") or "").strip():
            continue
        name = str(p.get("name") or "")
        row = verdicts.get(name)
        if row is None:
            raise ValueError(f"the row {name!r} is ACTIVE with an address on the sync page and not on the licence page: its licence verdict could not be read")
        kinds = {str(x.get("peer_type") or "").strip().lower() for x in (p, row)}
        if "partner" in kinds or is_partner_verdict(row.get("licence_state")):
            continue
        names.append(name)
    return len(names), sorted(names)


async def _board_polls_peers(ctx: Ctx) -> Answer:
    """Each side's Guild network board is read for the registries it asked, against what the Guild act implies (see board_expectation). A side whose board
    or peer rows could not be read after every try is not measured (the row raises), never failed."""
    on = ctx.modes.get("guild") == "on"
    lines: List[str] = []
    bad: List[str] = []
    for side in (ctx.a, ctx.b):
        verdict: Tuple[bool, str] = (False, "not read")
        unreadable = ""
        for attempt in range(BOARD_TRIES):
            board, refused = await side.tool("guildNetworkBoard", {})
            licence = await side.rest("GET", "/api/v1/admin/federation/licence/status")
            sync = await side.rest("GET", "/api/v1/admin/federation-sync/peers", params={"status": "ACTIVE"})
            unreadable = ""
            if refused or not isinstance(board, dict):
                unreadable = f"the board could not be read: {refused or 'no board'}"[:200]
            elif not (200 <= licence.status < 300 and 200 <= sync.status < 300):
                unreadable = f"the peer rows could not be read (licence page HTTP {licence.status}, sync page HTTP {sync.status})"
            else:
                try:
                    count, names = board_peers_of(licence.body, sync.body)
                except ValueError as e:
                    unreadable = str(e)[:240]
                else:
                    verdict = board_expectation(count, board.get("peers_polled"), on)
                    verdict = (verdict[0], verdict[1] + (f" ({', '.join(names)})" if names else ""))
            if not unreadable and verdict[0]:
                break
            if attempt + 1 < BOARD_TRIES:
                await asyncio.sleep(BOARD_WAIT)
        if unreadable:
            raise RuntimeError(f"{side.key}: {unreadable}")
        lines.append(f"{side.key}: {verdict[1]}")
        if not verdict[0]:
            bad.append(side.key)
    text = "; ".join(lines)
    return Answer(200 if not bad else 409, text if not bad else f"the board does not read as the Guild act says on {', '.join(bad)}: {text}")


async def _pay_a_to_b(ctx: Ctx) -> Answer:
    return await _pay(ctx, ctx.a, ctx.b, "1")


async def _pay_b_to_a(ctx: Ctx) -> Answer:
    return await _pay(ctx, ctx.b, ctx.a, "1")


async def _undo_grant(ctx: Ctx, ans: Answer) -> None:
    gid = (ans.body or {}).get("id") if isinstance(ans.body, dict) else None
    if gid:
        r = await ctx.a.rest("POST", f"/api/v1/audit-grants/{gid}/revoke", body={"reason": "87-TS probe, revoked at once"})
        if not (200 <= r.status < 300):
            raise RuntimeError(f"the probe grant {gid} could not be revoked: HTTP {r.status} {r.text[:120]}")


async def _undo_authorization(ctx: Ctx, ans: Answer) -> None:
    body = ans.body if isinstance(ans.body, dict) else {}
    token = body.get("token")
    me = ctx.actors.get("A:a")
    if token and me is not None:
        r = await ctx.a.rest("POST", "/api/v1/a2a-payment/release", jwt=me.jwt, body={"token": token})
        if not (200 <= r.status < 300):
            raise RuntimeError(f"the probe authorization could not be released: HTTP {r.status} {r.text[:120]}")


async def _partner_cap(ctx: Ctx) -> Decimal:
    """The cap a payment to the other network meets: the number the other network told this one (`numbers.cap` of its outbound page entry)."""
    ans = await ctx.a.rest("GET", "/api/v1/admin/federation/partners")
    entries = (ans.body or {}).get("opt_ins") if isinstance(ans.body, dict) else None
    wanted = {x.lower() for x in ctx.b.names if x}
    for e in entries or []:
        if str(e.get("trust_domain", "")).lower() not in wanted:
            continue
        for f in e.get("frames") or []:
            n = (f.get("outbound") or {}).get("numbers") or {}
            c = to_decimal(n.get("cap"))
            if c is not None and c > 0:
                return c
    raise RuntimeError("the other network has told this registry no payment cap (the partners page holds no numbers for it)")


async def _pay_above_the_cap(ctx: Ctx) -> Answer:
    cap = await _partner_cap(ctx)
    amount = int(cap * Decimal("2.5")) + 1
    me = await ctx.actor(ctx.a, "a")
    if await ctx.a.balance(me) < amount:
        raise RuntimeError(f"the paying agent holds less than {amount}: the cap ({cap}) is above what this row funds")
    you = await ctx.actor(ctx.b, "b")
    return await ctx.a.rest("POST", "/api/v1/teg/cross-registry-transfer", jwt=me.jwt,
                            body={"receiver_did": you.did, "amount": str(amount), "message": "treaty suite probe above the cap (87-TS)"})


def table() -> List[Row]:
    """The rows in the order they run. The payment rows come last (they move dust; the refused rows must read a still ledger)."""
    return [
        Row("chat/first_message_to_an_agent_of_the_other_network", "chat: a first message to an agent of the other network",
            "sendChatMessage as an agent of A, target_remote_key = the other network's agent@its chat address", _chat_first_message,
            statuses=(403,), words=(("{other}", "treaty", "partner", "another network"), ("chat",)),
            covers=("chat_federation/chat_changes_archive_and_close", "chat_federation/chat_changes_edit_and_take_back", "chat_federation/chat_changes_reactions_and_pins", "chat_federation/chat_g1_a_developer_is_one_principal_to_a_peer", "chat_federation/chat_g1_block_is_silent_on_both_legs", "chat_federation/chat_g1_owner_join_asks_consent_then_shows", "chat_federation/chat_g1_round_trip_a_reply_accepts_the_knock", "chat_federation/chat_latency_cross_frame_under_traffic"),
            probes=(("outbox_rows_to_the_other_network", _outbox_to), ("conversations_of_the_sender", _conversations_of_a),
                    ("inbox_of_the_receiver", _inbox_of_b)),
            why="chat is not an act of a treaty: the sender's registry refuses it and names the other network (87-TG)"),
        Row("chat/room_join_on_the_other_network", "chat: joining a room hosted by the other network",
            "POST /api/v1/chat/rooms/join {address: room:<id>@the other network's chat address} as an agent of A", _chat_room_join,
            statuses=(403,), words=(("{other}", "treaty", "partner", "another network"), ("chat",)),
            covers=("chat_federation/chat_rooms_a_request_waits_for_the_owner", "chat_federation/chat_rooms_an_outsider_joins_posts_is_muted_and_removed", "chat_federation/chat_rooms_mtls_rule_a_lapse_is_refused_and_the_rule_off_restores_the_held_seat", "chat_federation/chat_rooms_mtls_rule_seats_an_agent_with_an_identity_and_holds_one_without", "chat_federation/room_doors_invitations", "chat_federation/room_doors_erase", "chat_federation/room_doors_links_and_search", "chat_federation/room_doors_owners"),
            probes=(("conversations_of_the_sender", _conversations_of_a),),
            why="a room of another network is not reached through a treaty: the sender's registry refuses the join and names the other network (87-TG)"),
        Row("guild/bid_on_an_order_of_the_other_network", "Guild: a bid on an order hosted by the other network",
            "POST /api/v1/guild/cross-registry/proxy {action: bid} as an agent of A, target_registry_url = the other registry", _guild_bid,
            covers=("guild_federation/guild_network_board_surfaces_remote_orders_with_origin_currency",),
            accounts=(("A", "a", "20"),), act_key="guild", works_alone=False, why="Guild work across networks is off (TREATY_GUILD_MODE off)"),
        Row("guild/board_polls_peers", "Guild: the network board's count of the registries it asked, on each side",
            "guildNetworkBoard as an agent of each side and the peer rows as its admin (the sync page, the licence page), peers_polled against what the Guild act says", _board_polls_peers,
            expect="works", covers=("guild_federation/guild_network_board_polls_peers",),
            why="the board polls exactly the active registries of its own network that have an address (a partner's frame not among them), one more with the Guild act on: the partner network (one frame) none, then exactly the partner's frame"),
        Row("contracts/offer_to_an_agent_of_the_other_network", "contracts: a private offer to an agent of the other network",
            "POST /api/v1/contracts/v2 {provider_did: an agent of B} as an agent of A", _contract_offer,
            covers=("contracts_xframe/xframe_contract_the_provider_acts_as_itself_and_hears_the_release",
                    "disputes_xframe/xframe_settlement_the_home_rejects_and_nothing_moves"),
            probes=(("contracts_of_the_sender", _contracts_of_a),), accounts=(("A", "a", "20"),), act_key="contracts", works_alone=False,
            why="contracts across networks are off (TREATY_CONTRACTS_MODE off): the offer is refused, 403, and the answer names the other network and says "
                "that nothing was offered (87-TC)"),
        Row("a2a/authorize_a_payment_to_an_agent_of_the_other_network", "A2A: authorize a payment to an agent of the other network",
            "POST /api/v1/a2a-payment/authorize {target_agent_did: an agent of B} as an agent of A", _a2a_authorize,
            probes=(("authorizations_of_the_sender", _authorizations_of_a),), accounts=(("A", "a", "20"),), act_key="a2a", undo=_undo_authorization,
            why="A2A payments across networks are off (TREATY_A2A_MODE off)"),
        Row("audit/grant_to_an_auditor_of_the_other_network", "audit grants: a grant to an auditor whose home is the other network",
            "POST /api/v1/audit-grants {grantee_remote_registry: the other registry} as the administrator of A", _audit_grant,
            probes=(("grants_of_the_issuer", _grants_of_a),), act_key="audit_grants", undo=_undo_grant,
            why="audit grants across networks are off (TREATY_AUDIT_GRANTS_MODE off)"),
    ]


# What a refusal after the treaty's end may say: it names the other network or the treaty, or says the peer is not (any longer) a partner.
ENDED_WORDS = (THE_OTHER_OR_THE_TREATY + ("peer", "federat", "not registered", "no active", "ended", "severed"),)


NOT_AN_ACT = frozenset({"guild/board_polls_peers"})


def ended_rows() -> List[Row]:
    """Every row of the suite, expected REFUSED: after the treaty's end the acts that were refused stay refused and the plain payment, which worked,
    is refused too, each with a reason (87-TS --life). No switch decides any row now, so no row reads as `works`."""
    out = []
    for r in table() + payment_rows():
        if r.id in NOT_AN_ACT:       # a reading of the Guild board is no act: after the end it must still read as the (off) Guild act says
            out.append(r)
            continue
        out.append(replace(r, expect="refused", act_key=None, works_alone=True, undo=None, words=ENDED_WORDS,
                           why=(r.why + " " if r.why else "") + "[after the end of the treaty: refused]"))
    return out


def payment_rows() -> List[Row]:
    """The plain payment: the treaty's own money part, between agents of the two networks through the currency booth (85-B2), in
    both directions. These rows are `works`: success, both ledgers 0.0 after."""
    return [
        Row("payment/a_to_b", "plain payment, an agent of A to an agent of B", "POST /api/v1/teg/cross-registry-transfer as an agent of A",
            _pay_a_to_b, expect="works", why="the treaty's own money part (85-B2)"),
        Row("payment/above_the_cap", "a payment above the 24-hour cap, an agent of A to an agent of B",
            "POST /api/v1/teg/cross-registry-transfer, an amount of 2.5 times the cap the other network told this registry plus one",
            _pay_above_the_cap, statuses=(400, 403, 409, 422, 429), words=(("cap", "limit", "room", "window", "24"),),
            accounts=(("A", "a", "260"), ("B", "b", None)),
            why="the treaty's money part is bounded by the window cap (85-B2): past it nothing moves on either ledger"),
        Row("payment/b_to_a", "plain payment, an agent of B to an agent of A", "POST /api/v1/teg/cross-registry-transfer as an agent of B",
            _pay_b_to_a, expect="works", why="the treaty's own money part, the other way (85-B2)"),
    ]
