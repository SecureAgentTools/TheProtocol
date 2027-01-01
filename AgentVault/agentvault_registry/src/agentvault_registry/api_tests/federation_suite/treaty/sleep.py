"""90-SL: what a treaty run leaves under way before the partner network sleeps, what it does on the awake side meanwhile, how it looks
after the waking, and how it ends what it left. Paper: DESIGN_90SN.md section 4 (internal).

Side A is this registry (awake throughout), side B the partner network that sleeps. Every piece is paid by an agent of A to an agent
of B. The host (the stack's treaty_run.py, steps leave, meanwhile and look) calls one phase at a time inside A's registry:

    leave      {"piece": ...}               makes one piece and leaves it under way; answers {"refs": ...}
    meanwhile  {"act": ..., "refs": ...}    one act on A while B sleeps; answers {"ref", "status", "words"} and judges nothing
    look       {"refs", "sleep", "within"}  watches every piece at once until it came through or its limit (`within`, seconds from the
                                            doors, the host's table) has passed; answers
                                            {"rows": {piece: seen}, "releases": {"A": n, "B": n}} in the form treaty_sleep.judge reads
    end        {"piece": ..., "refs": ...}  ends what the piece left: accepts what waits, takes back what was only authorized, releases
                                            what was held, gives the throwaways' units back and retires them

Every phase also names the run's `kind` (short, long or operator: which two registries, which pieces) and its `word` (letters, in every
title and line it writes; leave, meanwhile and end refuse without one). A phase hands what it has so far to `keep` at once (the references of what it made, what it saw), so a call that dies leaves it to the
host. References carry DIDs, ids and numbers only. The throwaways' sign-ins and the payment tokens stay in one file of this container
(STORE, 0600), read again by the next phase; a recreate of the container loses them, and the phases that need them then say so.

Only between two test networks this console names (relation.offered), never on production.

The operator's evening (kind "operator"): side A is a test network's own registry, side B its operator, which sleeps (relation.operator_of
refuses any other pair). Its pieces: a room line each way and one written while it sleeps, a delegation withdrawn while it sleeps, and the
first payment each way after the waking (operator to parent, then parent to operator). The operator's sign-in at its parent is read by the
host from the certificate its identity agent hands out, not here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .. import throwaways
from ...fixture_tags import FEDERATION_SUITE
from . import open_acts
from .lost_run import _address_of, _trust_domain_of, room_held
from .sides import Actor, Answer, Side, to_decimal, words_of

STORE = "/tmp/treaty_sleep/parties.json"
AMOUNT = "1"
FUND = "20"
TTL_AUTHORIZED = 1800           # the authorization lapses while the partner sleeps when the stop follows the leave within 30 minutes; a
                                # lapse before the stop is "through before the partner slept", never a verdict
SETTLE_S = 120.0                # leave: a step across the treaty lands within this, or it did not
STEP_S = 5.0
MARGIN_S = 30.0                 # look watches a piece this long past its limit, so "not there after its limit" is a sighting
BAND = open_acts.BAND           # a payment across the two units lands between 0.9 and 1.1 of its sum
TEXT = "treaty suite: under way while the partner sleeps (90-SL)"
_LETTERS = re.compile(r"^[a-z]{6,24}$")

# the words the stack's judge reads (treaty_sleep.ROWS: good and today)
ARRIVED_ONCE, LAPSED, PAID_ONCE, UNPAID_TOLD, UNPAID_PAYER_TOLD, SETTLED, NO_TWICE, TWICE = (
    "arrived once", "lapsed, the payer has everything", "paid once", "went unpaid, both told", "went unpaid, only the payer's side was told",
    "settled", "no notice twice", "a notice twice")

# the token's statuses (models.A2APaymentStatus) as the rows read them
RELEASABLE = ("authorized",)                    # the only status release takes back (routers/a2a_payment.release_payment)
UNDER_WAY = ("consumed", "settling")            # taken up, or settling: it ends by itself, settled or lapsed
UNPAID = ("expired", "failed")                  # nothing can pay it any more
ORDER_SETTLED, MILESTONE_PAID = "settled", "released"     # a Guild order's and a milestone's last word (routers/guild.py, contracts_v2.py)
TOLD = "a2a.payment_expired"                    # the notice a taken-up payment that lapsed leaves on its payer's and its payee's owners'
                                                # bells (background_tasks/a2a_payment_expiry._tell_expired)

# the operator's evening (kind "operator", treaty_sleep.OPERATOR): its words and its pieces and acts
THERE_IN_ORDER, WAITING, REFUSED_FIRST, ACCEPTED_AFTER = (
    "there once, in order", "waiting", "refused at its first use", "accepted after it was withdrawn")
OPERATOR = "operator"
OPERATOR_PIECES = ("room_lines", "delegation", "first_to_parent", "first_to_operator")
OPERATOR_ACTS = ("room_line_written", "delegation_withdrawn")
DELEGABLE = ("reputation.signal", "disputes.file", "a2a.collect")   # the delegation hands on one permission that moves nothing
DELEGATION_TTL_H = 72           # it outlives the night and the days before it; look says so when it lapsed before its first use
_LINE = re.compile(r"\(line (sleep-[a-f0-9]{20})\)")

Keep = Callable[[Dict[str, Any]], None]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        got = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=timezone.utc)


class Store:
    """The throwaways' sign-ins and the payment tokens, in one file of this container that only its user reads."""

    def __init__(self, path: str = STORE):
        self.path = path

    def load(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                got = json.load(fh)
        except FileNotFoundError:
            return {"agents": {}, "tokens": {}}
        return {"agents": dict(got.get("agents") or {}), "tokens": dict(got.get("tokens") or {})}

    def _save(self, data: Dict[str, Any]) -> None:
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        tmp = f"{self.path}.tmp{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def put(self, kind: str, key: str, value: Any) -> None:
        data = self.load()
        data[kind][key] = value
        self._save(data)

    def get(self, kind: str, key: str) -> Any:
        return self.load()[kind].get(key)

    def drop(self, kind: str, key: str) -> None:
        data = self.load()
        if data[kind].pop(key, None) is not None:
            self._save(data)


class Ctx:
    """The two sides, the store, and how this phase waits and tells the time."""

    def __init__(self, a: Side, b: Side, *, store: Optional[Store] = None, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                 now: Callable[[], datetime] = utcnow, bond: Callable[[Side, Actor], Awaitable[Any]] = open_acts.bond_itself):
        self.a, self.b, self.store, self.sleep, self.now, self.bond = a, b, store or Store(), sleep, now, bond
        self.word = ""

    def text(self) -> str:
        """The words of every title and message of this run, with the run's own word in letters (a notice is compared with its digits
        taken out, so a word of digits would make each run's notices equal the last run's)."""
        return f"{TEXT}, run {self.word}"

    def side(self, key: str) -> Side:
        return self.a if key == "A" else self.b

    async def party(self, side: Side, tag: str, fund: Optional[str] = None) -> Actor:
        def credentials(did: str, cid: str, sec: str) -> None:
            self.store.put("agents", did, {"side": side.key, "client_id": cid, "client_secret": sec})
        return await side.new_agent(f"sleep-{tag}", fund=fund, credentials=credentials)

    async def actor(self, side: Side, did: Optional[str]) -> Actor:
        """The agent signed in again from the store; raises with the reason when its sign-in is gone."""
        creds = self.store.get("agents", did or "")
        if not did or not creds:
            raise RuntimeError(f"the sign-in of {did} is not in this container's store (recreated since the leave?)")
        t, refused = await side.tool("getAgentToken", {"client_id": creds["client_id"], "client_secret": creds["client_secret"]})
        jwt = ((t or {}).get("access_token") or (t or {}).get("agent_jwt")) if isinstance(t, dict) else None
        if refused or not jwt:
            raise RuntimeError(f"{did} could not sign in again on {side.key}: {(refused or words_of(t))[:160]}")
        return Actor(side.key, did, jwt)

    async def until(self, read: Callable[[], Awaitable[Any]], budget: float = SETTLE_S) -> Any:
        waited = 0.0
        while True:
            got = await read()
            if got or waited >= budget:
                return got
            await self.sleep(STEP_S)
            waited += STEP_S


def _said(result: Any, refused: Optional[str]) -> Optional[str]:
    return open_acts._said(result, refused)


async def _must(side: Side, tool: str, args: Dict[str, Any], what: str) -> Dict[str, Any]:
    r, refused = await side.tool(tool, args)
    said = _said(r, refused)
    if said:
        raise RuntimeError(f"{what}: {tool} on {side.key} refused: {said[:240]}")
    return r


async def liquid(side: Side, who: Actor) -> Decimal:
    return await side.balance(who)


def in_band(rise: Decimal, amount: Decimal) -> bool:
    return amount * BAND[0] <= rise <= amount * BAND[1]


# -- leave: one piece per call --------------------------------------------------------------------------------------------------------
async def leave_payment_asleep(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """Two agents and a key for the payment meanwhile presses while B sleeps; look presses it again after the waking."""
    me = await ctx.party(ctx.a, "asleep-pays", fund=FUND)
    refs: Dict[str, Any] = {"payer": me.did}
    keep({"refs": refs})
    you = await ctx.party(ctx.b, "asleep-paid")
    refs.update(payee=you.did, payer_before=str(await liquid(ctx.a, me)), payee_before=str(await liquid(ctx.b, you)),
                key=f"treaty-sleep-{uuid.uuid4().hex}", amount=AMOUNT)
    keep({"refs": refs})
    return {"refs": refs}


async def press_payment(ctx: Ctx, r: Dict[str, Any]) -> Any:
    me = await ctx.actor(ctx.a, r.get("payer"))
    return await ctx.a.rest("POST", "/api/v1/teg/cross-registry-transfer", jwt=me.jwt, headers={"Idempotency-Key": r["key"]},
                            body={"receiver_did": r["payee"], "amount": r["amount"], "message": ctx.text()})


async def _authorized(ctx: Ctx, tag: str, keep: Keep, ttl: Optional[int]) -> Tuple[Dict[str, Any], Actor, Actor, str]:
    me = await ctx.party(ctx.a, f"{tag}-payer", fund=FUND)
    refs: Dict[str, Any] = {"payer": me.did}
    keep({"refs": refs})
    you = await ctx.party(ctx.b, f"{tag}-payee")
    refs.update(payee=you.did, payer_before=str(await liquid(ctx.a, me)), payee_before=str(await liquid(ctx.b, you)), amount=AMOUNT,
                payer_frame=await _trust_domain_of(ctx.a))
    keep({"refs": refs})
    body: Dict[str, Any] = {"target_agent_did": you.did, "amount": AMOUNT}
    if ttl:
        body["ttl_seconds"] = ttl
    got = await ctx.a.rest("POST", "/api/v1/a2a-payment/authorize", jwt=me.jwt, body=body)
    token = got.body.get("token") if isinstance(got.body, dict) else None
    if got.refused or not token:
        raise RuntimeError(f"the authorization answered HTTP {got.status}: {got.text[:200]}")
    refs.update(token_id=got.body.get("token_id"), expires_at=got.body.get("expires_at"))
    ctx.store.put("tokens", str(refs["token_id"]), token)
    keep({"refs": refs})
    return refs, me, you, token


async def leave_agent_authorized(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    refs, _, _, _ = await _authorized(ctx, "auth", keep, TTL_AUTHORIZED)
    return {"refs": refs}


async def leave_agent_taken_up(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """Authorized, and taken up by its first verify (which leaves the payer its time to settle); the settle is look's first act. The
    newest entry on each owner's bell before the verify, so look can read whether both were told when it went unpaid."""
    refs, _, you, token = await _authorized(ctx, "taken", keep, None)
    for side, k in ((ctx.a, "bell_a_from"), (ctx.b, "bell_b_from")):
        refs[k] = newest_id(await bell(side, await developer_jwt(side)))
    keep({"refs": refs})
    got = await ctx.a.rest("POST", "/api/v1/a2a-payment/verify", body={"token": token, "target_agent_did": you.did})
    valid = isinstance(got.body, dict) and got.body.get("valid") is True
    refs.update(verified=valid, verified_words=got.text[:200])
    keep({"refs": refs})
    if not valid:
        raise RuntimeError(f"the payment could not be taken up: verify answered HTTP {got.status}: {got.text[:200]}")
    return {"refs": refs}


async def leave_guild_order(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """An order at A, a worker of B bids, is awarded and hands in; the acceptance is meanwhile's act."""
    me = await ctx.party(ctx.a, "poster", fund=FUND)
    refs: Dict[str, Any] = {"poster": me.did}
    keep({"refs": refs})
    you = await ctx.party(ctx.b, "worker")
    refs["worker"] = you.did
    keep({"refs": refs})
    await ctx.bond(ctx.b, you)
    home = await _address_of(ctx.a)
    posted = await _must(ctx.a, "guildPostOrder", {"title": ctx.text(), "bounty": AMOUNT, "spec": "an order handed in before the partner sleeps",
                                                   "required_skills": FEDERATION_SUITE, "agent_jwt": me.jwt}, "the order")
    refs.update(order=posted.get("order_id"), home=home, amount=AMOUNT, worker_before=str(await liquid(ctx.b, you)))
    keep({"refs": refs})
    if not refs["order"]:
        raise RuntimeError(f"the order got no id: {words_of(posted)[:200]}")
    await _must(ctx.b, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": refs["order"], "action": "bid",
                                                 "price": AMOUNT, "eta_seconds": 3600, "pitch": ctx.text()}, "the bid")

    async def landed():
        got, refused = await ctx.a.tool("guildGetOrder", {"order_id": refs["order"]})
        return not refused and next((b.get("id") for b in (got or {}).get("bids") or [] if b.get("bidder_did") == you.did), None)
    refs["bid"] = await ctx.until(landed)
    keep({"refs": refs})
    if not refs["bid"]:
        raise RuntimeError(f"the bid never landed on order {refs['order']} at A (waited {int(SETTLE_S)} s)")
    await _must(ctx.a, "guildAward", {"order_id": refs["order"], "bid_id": refs["bid"], "agent_jwt": me.jwt}, "the award")
    refs["awarded"] = True
    keep({"refs": refs})
    await _must(ctx.b, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": refs["order"], "action": "submit",
                                                 "deliverable_text": ctx.text()}, "the hand-in")
    refs["handed_in"] = True
    keep({"refs": refs})
    return {"refs": refs}


async def leave_contract_milestone(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """A contract offered at A to a provider of B, accepted and handed in there and read handed in at A; the release is meanwhile's act."""
    me = await ctx.party(ctx.a, "client", fund=FUND)
    refs: Dict[str, Any] = {"client": me.did}
    keep({"refs": refs})
    you = await ctx.party(ctx.b, "provider")
    refs["provider"] = you.did
    keep({"refs": refs})
    await ctx.bond(ctx.b, you)
    refs["provider_before"] = str(await liquid(ctx.b, you))
    offer = await ctx.a.rest("POST", "/api/v1/contracts/v2", jwt=me.jwt, body={
        "title": ctx.text(), "contract_type": "work_order", "total_amount": AMOUNT, "milestones": [{"title": "the deliverable", "amount": AMOUNT}],
        "provider_did": you.did})
    refs.update(contract=offer.body.get("id") if isinstance(offer.body, dict) else None, amount=AMOUNT)
    keep({"refs": refs})
    if offer.refused or not refs["contract"]:
        raise RuntimeError(f"the offer answered HTTP {offer.status}: {offer.text[:200]}")
    cid = refs["contract"]

    async def replica():
        r, refused = await ctx.b.tool("getContractV2", {"contract_id": cid, "agent_jwt": you.jwt})
        return not refused and isinstance(r, dict) and r.get("replica") is True
    if not await ctx.until(replica):
        raise RuntimeError(f"the offer {cid} never reached B (waited {int(SETTLE_S)} s)")
    await _must(ctx.b, "acceptContractFederated", {"contract_id": cid, "agent_jwt": you.jwt}, "the acceptance")
    await _must(ctx.b, "submitContractWorkFederated", {"contract_id": cid, "pr_url": "https://treaty-suite.invalid/deliverable/1",
                                                       "agent_jwt": you.jwt}, "the hand-in")

    async def delivered():
        r, refused = await ctx.a.tool("getContractV2", {"contract_id": cid, "agent_jwt": me.jwt})
        return not refused and any(m.get("seq") == 1 and m.get("status") == "submitted" for m in (r or {}).get("milestones") or [])
    if not await ctx.until(delivered):
        raise RuntimeError(f"the hand-in of {cid} never reached A (waited {int(SETTLE_S)} s)")
    refs["handed_in"] = True
    keep({"refs": refs})
    return {"refs": refs}


_DIGITS = re.compile(r"\d+")


def fingerprint(row: Dict[str, Any]) -> str:
    """A notice by its kind and words with every number taken out (a notice sent again carries a newer date), hashed: no words of it
    leave this container."""
    words = " ".join(str(row.get(k) or "") for k in ("type_key", "category", "severity", "title", "body"))
    return hashlib.sha256(_DIGITS.sub("#", words).encode("utf-8")).hexdigest()[:16]


async def developer_jwt(side: Side) -> str:
    """The sign-in of the person who owns the side's throwaways (sides.Side.new_agent), whose bell is read."""
    return await side.rig.mcp(side.owner or side.agent_label)._ensure_jwt()


def newest_id(rows: List[Dict[str, Any]]) -> int:
    return max((x["id"] for x in rows if isinstance(x.get("id"), int)), default=0)


async def bell(side: Side, jwt: str) -> List[Dict[str, Any]]:
    """The newest 200 entries of the person's feed (routers/notifications.py, newest first); raises when the feed says it could not
    read them (`available` false), never an empty bell. A notice sent again is compared with these 200 only."""
    got = await side.rest("GET", "/api/v1/notifications/feed", params={"limit": 200}, jwt=jwt)
    body = got.body if isinstance(got.body, dict) else {}
    rows = body.get("entries")
    if got.refused or body.get("available") is not True or not isinstance(rows, list):
        raise RuntimeError(f"the bell on {side.key} could not be read: HTTP {got.status}: {got.text[:160]}")
    return [r for r in rows if isinstance(r, dict)]


async def leave_notices(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """The bell of side B's person before the sleep: the ids and fingerprints of what it holds. Something must be there to come twice."""
    rows = await bell(ctx.b, await developer_jwt(ctx.b))
    refs = {"ids": sorted({str(r.get("id")) for r in rows if r.get("id") is not None}),
            "prints": sorted({fingerprint(r) for r in rows}), "count": len(rows), "at": iso(ctx.now())}
    keep({"refs": refs})
    return {"refs": refs}


# -- leave, the operator's evening: A is the network's own registry, B its operator ----------------------------------------------------
async def _rest_ok(side: Side, method: str, path: str, jwt: str, body: Dict[str, Any], what: str) -> Dict[str, Any]:
    ans = await side.rest(method, path, jwt=jwt, body=body)
    if ans.refused:
        raise RuntimeError(f"{what}: {method} {path} on {side.key} answered HTTP {ans.status}: {ans.text[:200]}")
    return ans.body if isinstance(ans.body, dict) else {}


def line_body(ctx: Ctx, n: int, ref: str) -> str:
    return f"{ctx.text()}: line {n} (line {ref})"


async def write_line(ctx: Ctx, side: Side, conv: str, who: Actor, n: int) -> Tuple[str, Answer]:
    ref = f"sleep-{uuid.uuid4().hex[:20]}"
    ans = await side.rest("POST", f"/api/v1/chat/conversations/{conv}/messages", jwt=who.jwt,
                          body={"kind": "text", "body": line_body(ctx, n, ref), "client_ref": ref})
    return ref, ans


async def room_lines_of(side: Side, conv: str, who: Actor) -> List[str]:
    """The run's lines in one copy of the room, in the host's order (host_seq), each named by the reference in its body (a copy keeps the
    body as the host wrote it)."""
    ans = await side.rest("GET", f"/api/v1/chat/conversations/{conv}/messages", jwt=who.jwt, params={"limit": 40})
    rows = ans.body.get("messages") if isinstance(ans.body, dict) else None
    if ans.refused or not isinstance(rows, list):
        raise RuntimeError(f"the room on {side.key} could not be read: HTTP {ans.status}: {ans.text[:160]}")
    lines = sorted((m for m in rows if isinstance(m, dict) and m.get("kind") != "system"),
                   key=lambda m: int(m["host_seq"] if m.get("host_seq") is not None else (m.get("seq") or 0)))
    return [hit.group(1) for hit in (_LINE.search(str(m.get("body") or "")) for m in lines) if hit]


async def leave_room_lines(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """A room on A with a member of each side and a line each way, held by both copies before the stop; meanwhile writes one more on A
    while B sleeps, and look waits for it in B's copy."""
    host = await ctx.party(ctx.a, "room-host")
    refs: Dict[str, Any] = {"host": host.did}
    keep({"refs": refs})
    guest = await ctx.party(ctx.b, "room-guest")
    refs["guest"] = guest.did
    keep({"refs": refs})
    room = await _rest_ok(ctx.a, "POST", "/api/v1/chat/rooms", host.jwt, {"title": ctx.text()[:160], "join_rule": "anyone"}, "the room on A")
    refs.update(room=room.get("conversation_id"), address=room.get("address"))
    keep({"refs": refs})
    copy = await _rest_ok(ctx.b, "POST", "/api/v1/chat/rooms/join", guest.jwt, {"address": refs["address"]}, "the join at B")
    refs.update(copy=copy.get("conversation_id"), lines=[])
    keep({"refs": refs})
    for n, (side, conv, who) in enumerate(((ctx.a, refs["room"], host), (ctx.b, refs["copy"], guest)), start=1):
        ref, ans = await write_line(ctx, side, conv, who, n)
        if ans.refused:
            raise RuntimeError(f"line {n} on {side.key} answered HTTP {ans.status}: {ans.text[:200]}")
        refs["lines"].append(ref)
        keep({"refs": refs})

    async def in_both() -> bool:
        return (await room_lines_of(ctx.a, refs["room"], host) == refs["lines"]
                and await room_lines_of(ctx.b, refs["copy"], guest) == refs["lines"])
    if not await ctx.until(in_both):
        raise RuntimeError(f"the two lines did not stand in both copies within {int(SETTLE_S)} s: the room did not work before the stop")
    return {"refs": refs}


async def act_as_issuer(ctx: Ctx, r: Dict[str, Any]) -> Answer:
    """The delegate's use at its own home (B): an act key for the issuer. The key it answers is never kept."""
    me = await ctx.actor(ctx.b, r.get("delegate"))
    return await ctx.b.rest("POST", "/api/v1/agents/act-token", jwt=me.jwt, body={"act_as": f"agent:{r['issuer']}"})


async def leave_delegation(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    """An agent of A hands one permission that moves nothing to an agent of B, which acts on it once before the stop; meanwhile withdraws
    it at A while B sleeps; look asks B once after the waking (its first use since)."""
    issuer = await ctx.party(ctx.a, "deleg-issuer")
    refs: Dict[str, Any] = {"issuer": issuer.did}
    keep({"refs": refs})
    delegate = await ctx.party(ctx.b, "deleg-delegate")
    refs["delegate"] = delegate.did
    keep({"refs": refs})
    got = await _rest_ok(ctx.a, "PUT", f"/api/v1/agents/{issuer.did}/authz", await developer_jwt(ctx.a), {"delegate_enabled": True},
                         "may delegate")
    perm = next((p for p in DELEGABLE if p in (got.get("effective_permissions") or [])), None)
    if perm is None:
        raise RuntimeError(f"the issuer holds none of {', '.join(DELEGABLE)} to hand on: {got.get('effective_permissions')}")
    issuer = await ctx.actor(ctx.a, issuer.did)
    d = await _rest_ok(ctx.a, "POST", "/api/v1/agents/delegate-cross-registry", issuer.jwt,
                       {"delegate_did": delegate.did, "delegate_registry_url": ctx.b.base_url, "permissions": [perm],
                        "ttl_hours": DELEGATION_TTL_H}, "the delegation")
    refs.update(credential=d.get("credential_id"), permission=perm, expires_at=d.get("expires_at"))
    keep({"refs": refs})
    if not d.get("ok"):
        raise RuntimeError(f"the delegation did not reach B: {words_of(d.get('peer_response'))[:200]}")
    use = await act_as_issuer(ctx, refs)
    if use.refused:
        raise RuntimeError(f"B did not let the delegate act on it before the stop: HTTP {use.status}: {use.text[:200]}")
    refs["before"] = f"HTTP {use.status}"
    keep({"refs": refs})
    return {"refs": refs}


async def _leave_first(ctx: Ctx, keep: Keep, payer_key: str, tag: str) -> Dict[str, Any]:
    """Two agents and a key for the first payment of one direction after the waking; nothing is paid before the stop."""
    payee_key = "A" if payer_key == "B" else "B"
    me = await ctx.party(ctx.side(payer_key), f"{tag}-pays", fund=FUND)
    refs: Dict[str, Any] = {"payer": me.did, "payer_side": payer_key}
    keep({"refs": refs})
    you = await ctx.party(ctx.side(payee_key), f"{tag}-paid")
    refs.update(payee=you.did, payee_side=payee_key, payer_before=str(await liquid(ctx.side(payer_key), me)),
                payee_before=str(await liquid(ctx.side(payee_key), you)), key=f"treaty-first-{uuid.uuid4().hex}", amount=AMOUNT)
    keep({"refs": refs})
    return {"refs": refs}


async def leave_first_to_parent(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    return await _leave_first(ctx, keep, "B", "to-parent")


async def leave_first_to_operator(ctx: Ctx, keep: Keep) -> Dict[str, Any]:
    return await _leave_first(ctx, keep, "A", "to-operator")


async def press_first(ctx: Ctx, r: Dict[str, Any]) -> Answer:
    side = ctx.side(r["payer_side"])
    me = await ctx.actor(side, r.get("payer"))
    return await side.rest("POST", "/api/v1/teg/cross-registry-transfer", jwt=me.jwt, headers={"Idempotency-Key": r["key"]},
                           body={"receiver_did": r["payee"], "amount": r["amount"], "message": ctx.text()})


LEAVE = {"payment_asleep": leave_payment_asleep, "agent_authorized": leave_agent_authorized,
         "agent_taken_up": leave_agent_taken_up, "guild_order": leave_guild_order, "contract_milestone": leave_contract_milestone,
         "notices": leave_notices, "room_lines": leave_room_lines, "delegation": leave_delegation,
         "first_to_parent": leave_first_to_parent, "first_to_operator": leave_first_to_operator}


# -- meanwhile: one act on A while B sleeps ------------------------------------------------------------------------------------------
def tool_answer(ref: Any, got: Any, refused: Optional[str]) -> Dict[str, Any]:
    """A tool's answer as meanwhile writes it: its HTTP status where the tool names one, else "answered" or "refused", and its words."""
    said = _said(got, refused)
    code = got.get("status_code") if isinstance(got, dict) and isinstance(got.get("status_code"), int) else None
    return {"ref": ref, "status": code if code is not None else ("refused" if said else "answered"), "words": (said or words_of(got))[:300]}


async def act_payment_pressed(ctx: Ctx, refs: Dict[str, Any]) -> Dict[str, Any]:
    r = refs.get("payment_asleep") or {}
    ans = await press_payment(ctx, r)
    return {"ref": r.get("key"), "status": ans.status, "words": ans.text[:300]}


async def act_order_accepted(ctx: Ctx, refs: Dict[str, Any]) -> Dict[str, Any]:
    r = refs.get("guild_order") or {}
    me = await ctx.actor(ctx.a, r.get("poster"))
    got, refused = await ctx.a.tool("guildVerify", {"order_id": r.get("order"), "accept": True, "stars": 5, "agent_jwt": me.jwt})
    return tool_answer(r.get("order"), got, refused)


async def act_milestone_released(ctx: Ctx, refs: Dict[str, Any]) -> Dict[str, Any]:
    r = refs.get("contract_milestone") or {}
    me = await ctx.actor(ctx.a, r.get("client"))
    got, refused = await ctx.a.tool("releaseContractMilestone", {"contract_id": r.get("contract"), "seq": 1, "agent_jwt": me.jwt})
    return tool_answer(r.get("contract"), got, refused)


async def act_room_line_written(ctx: Ctx, refs: Dict[str, Any]) -> Dict[str, Any]:
    r = refs.get("room_lines") or {}
    me = await ctx.actor(ctx.a, r.get("host"))
    ref, ans = await write_line(ctx, ctx.a, r["room"], me, 3)
    return {"ref": ref, "status": ans.status, "words": ans.text[:300]}


async def act_delegation_withdrawn(ctx: Ctx, refs: Dict[str, Any]) -> Dict[str, Any]:
    r = refs.get("delegation") or {}
    me = await ctx.actor(ctx.a, r.get("issuer"))
    ans = await ctx.a.rest("DELETE", f"/api/v1/agents/delegate-cross-registry/{r['credential']}", jwt=me.jwt)
    return {"ref": r.get("credential"), "status": ans.status, "words": ans.text[:300]}


ACTS = {"payment_pressed": act_payment_pressed, "order_accepted": act_order_accepted, "milestone_released": act_milestone_released,
        "room_line_written": act_room_line_written, "delegation_withdrawn": act_delegation_withdrawn}


# -- look: every piece at once ------------------------------------------------------------------------------------------------------
Seen = Dict[str, Any]       # {"through": bool, "word_a", "word_b", "once", "final", "own_at", "detail"}


async def _token_status(ctx: Ctx, me: Actor, token_id: Any) -> Optional[str]:
    got = await ctx.a.rest("GET", "/api/v1/a2a-payment/my-tokens", jwt=me.jwt)
    rows = got.body if isinstance(got.body, list) else (got.body or {}).get("items") if isinstance(got.body, dict) else None
    if got.refused or not isinstance(rows, list):
        raise RuntimeError(f"the payer's tokens could not be read: HTTP {got.status}: {got.text[:120]}")
    return next((str(t.get("status")) for t in rows if isinstance(t, dict) and str(t.get("token_id")) == str(token_id)), None)


async def _deltas(ctx: Ctx) -> List[str]:
    out = []
    for side in (ctx.a, ctx.b):
        d = await side.delta()
        if d is None:
            out.append(f"the ledger of {side.key} could not be read")
        elif abs(d) > 1e-6:
            out.append(f"the ledger of {side.key} reads {d}, not 0.0")
    return out


async def letters_of(ctx: Ctx, did: str) -> List[Dict[str, Any]]:
    """The payer's parked routes on A (its dead letters, every status); raises when they could not be read."""
    got = await ctx.a.rest("GET", "/api/v1/teg/fx/dead-letters", params={"status": "all", "limit": 200})
    rows = got.body.get("rows") if isinstance(got.body, dict) else None
    if got.refused or not isinstance(rows, list):
        raise RuntimeError(f"the letters of A could not be read: HTTP {got.status}: {got.text[:120]}")
    return [x for x in rows if isinstance(x, dict) and x.get("origin_did") == did]


class Looker:
    """The observers of one look; each answers what it sees of its piece now."""

    def __init__(self, ctx: Ctx, refs: Dict[str, Any], sleep: Dict[str, Any], acts: Optional[List[Dict[str, Any]]] = None):
        self.ctx, self.refs, self.sleep, self.acts = ctx, refs, sleep, acts or []
        self.actors: Dict[str, Actor] = {}
        self.settle_said: Optional[str] = None
        self.asleep: Optional[Dict[str, Any]] = None      # payment_asleep: what stood before the press after the waking, and its answer
        self.first_use: Optional[Dict[str, Any]] = None   # delegation: what B answered to its first use after the waking
        self.firsts: Dict[str, Dict[str, Any]] = {}       # the first payments: their presses
        self.closed: set = set()                          # the pieces look watches no more (look writes it before each sighting)
        self.within: Dict[str, float] = {}

    async def who(self, key: str, did: Optional[str]) -> Actor:
        k = did or ""
        if k not in self.actors:
            self.actors[k] = await self.ctx.actor(self.ctx.side(key), did)
        return self.actors[k]

    async def payment_asleep(self, r: Dict[str, Any]) -> Seen:
        """While B slept the press was refused before its first leg: nothing moved, both ledgers unchanged, no letter. After the waking
        the same press (the same key) arrives once."""
        me, you = await self.who("A", r.get("payer")), await self.who("B", r.get("payee"))
        amount = Decimal(r["amount"])
        if self.asleep is None:          # first sight after the waking: what the press while it slept left, then the same press again
            paid0 = await liquid(self.ctx.a, me) - Decimal(r["payer_before"])
            came0 = await liquid(self.ctx.b, you) - Decimal(r["payee_before"])
            letters = await letters_of(self.ctx, me.did)
            pressed = next((x for x in self.acts if x.get("act") == "payment_pressed"), {})
            ans = await press_payment(self.ctx, r)
            self.asleep = {"paid0": paid0, "came0": came0, "letters": len(letters), "said": f"HTTP {ans.status}: {ans.text[:120]}",
                           "while": f"HTTP {pressed.get('status')}: {str(pressed.get('words') or '')[:120]}"}
        z = self.asleep
        paid = Decimal(r["payer_before"]) - await liquid(self.ctx.a, me)
        came = await liquid(self.ctx.b, you) - Decimal(r["payee_before"])
        moved_asleep = z["paid0"] != 0 or z["came0"] != 0 or z["letters"]
        if moved_asleep:
            a = b = (f"moved while it slept: the payer by {z['paid0']}, the payee by {z['came0']}, {z['letters']} letter(s)")
        else:
            a = ARRIVED_ONCE if amount <= paid <= amount * BAND[1] else (f"the payer at A paid {paid}" if paid else "the payer at A paid nothing yet")
            b = ARRIVED_ONCE if in_band(came, amount) else (f"the payee at B got {came}" if came else "the payee at B got nothing yet")
        problems = await _deltas(self.ctx)
        return {"through": a == ARRIVED_ONCE and b == ARRIVED_ONCE, "final": bool(moved_asleep), "word_a": a, "word_b": b,
                "once": not problems and paid <= amount * BAND[1] and came <= amount * BAND[1],
                "detail": f"the press while it slept: {z['while']}; the same press after the waking: {z['said']}"
                + (f"; {'; '.join(problems)}" if problems else "")}

    # -- the operator's evening ---------------------------------------------------------------------------------------------------------
    async def room_lines(self, r: Dict[str, Any]) -> Seen:
        """The line written on A while B slept stands once in both copies, after the two before it, in the host's order."""
        act = next((x for x in self.acts if x.get("act") == "room_line_written"), None)
        if not act or str(act.get("status")) not in ("200", "201"):
            return {"unmeasurable": "no line was written on A while it slept" +
                    (f" (A answered {act.get('status')}: {str(act.get('words') or '')[:120]})" if act else "")}
        line = str(act.get("ref"))
        want = list(r.get("lines") or []) + [line]
        host, guest = await self.who("A", r.get("host")), await self.who("B", r.get("guest"))
        got_a, got_b = await room_lines_of(self.ctx.a, r["room"], host), await room_lines_of(self.ctx.b, r["copy"], guest)

        def word(got: List[str]) -> str:
            if got == want:
                return THERE_IN_ORDER
            if got.count(line) > 1:
                return f"the line written while it slept stands there {got.count(line)} times"
            if line not in got:
                return WAITING
            return "not in the host's order: " + ", ".join(str(want.index(x) + 1) if x in want else "?" for x in got)
        twice = max(got_a.count(line), got_b.count(line)) > 1
        return {"through": word(got_a) == word(got_b) == THERE_IN_ORDER, "once": not twice, "final": twice,
                "word_a": word(got_a), "word_b": word(got_b), "detail": f"A's room holds {len(got_a)} of the run's lines, B's copy {len(got_b)}"}

    async def delegation(self, r: Dict[str, Any]) -> Seen:
        """B refuses the delegation at its first use after the waking; A's record of it reads revoked."""
        act = next((x for x in self.acts if x.get("act") == "delegation_withdrawn"), None)
        if not act or str(act.get("status")) not in ("200", "204"):
            return {"unmeasurable": "the delegation was not withdrawn at A while it slept" +
                    (f" (A answered {act.get('status')}: {str(act.get('words') or '')[:120]})" if act else "")}
        lapses = parse_ts(r.get("expires_at"))
        if self.first_use is None and lapses is not None and lapses <= self.ctx.now():
            return {"unmeasurable": f"the delegation lapsed at {r.get('expires_at')}, before its first use after the waking: a refusal says "
                    "nothing about the withdrawal"}
        if self.first_use is None:
            ans = await act_as_issuer(self.ctx, r)
            if ans.status < 0 or ans.status >= 500:         # B did not decide: asked again, this is still its first use
                raise RuntimeError(f"B did not decide the first use: HTTP {ans.status}: {ans.text[:160]}")
            self.first_use = {"status": ans.status, "said": ans.text[:160], "at": iso(self.ctx.now())}
        u = self.first_use
        issuer = await self.who("A", r.get("issuer"))
        mine = await self.ctx.a.rest("GET", "/api/v1/agents/delegate-cross-registry", jwt=issuer.jwt)
        rows = (mine.body or {}).get("delegations") if isinstance(mine.body, dict) else None
        row = next((d for d in rows or [] if isinstance(d, dict) and d.get("credential_id") == r.get("credential")), None)
        state = (row or {}).get("state") or ("not in the issuer's list" if isinstance(rows, list) else f"unreadable (HTTP {mine.status})")
        a = REFUSED_FIRST if state == "revoked" else f"the issuer's record reads {state}"
        b = (REFUSED_FIRST if u["status"] in (401, 403) else ACCEPTED_AFTER if 200 <= u["status"] < 300
             else f"the first use answered HTTP {u['status']}")
        return {"through": a == b == REFUSED_FIRST, "once": True, "final": True, "word_a": a, "word_b": b,
                "detail": f"the first use at B after the waking ({u['at']}) answered HTTP {u['status']}: {u['said']}; "
                          f"the withdrawal's delivery: {(row or {}).get('revoke_delivery')}"}

    async def first_to_parent(self, r: Dict[str, Any]) -> Seen:
        return await self._first("first_to_parent", r, None)

    async def first_to_operator(self, r: Dict[str, Any]) -> Seen:
        return await self._first("first_to_operator", r, "first_to_parent")

    async def _first(self, key: str, r: Dict[str, Any], after: Optional[str]) -> Seen:
        """The first payment of one direction after the waking, pressed with the same key until it arrived once. The payment to the
        operator waits until the one to the parent came through or passed its limit, so it never is the payment that heals that one;
        its limit counts from its own first press."""
        st = self.firsts.setdefault(key, {"presses": 0, "pressed_at": None, "said": None})
        now = self.ctx.now()
        doors = parse_ts(self.sleep.get("doors_at"))
        past = doors is not None and (now - doors).total_seconds() > self.within.get(after or "", 0) + MARGIN_S
        if after and after in self.refs and after not in self.closed and not past:      # never longer than that one's own limit
            return {"through": False, "word_a": f"waits for {after}", "word_b": f"waits for {after}", "due_at": iso(now),
                    "detail": f"pressed only after {after} came through or passed its limit"}
        if not after and st["pressed_at"] is None and doors is not None and (now - doors).total_seconds() > self.within.get(key, 1e9):
            return {"unmeasurable": f"look began {int((now - doors).total_seconds())} s after the doors, past the row's "
                    f"{int(self.within[key])} s: the first payment after the waking was not watched"}
        payer, payee = self.ctx.side(r["payer_side"]), self.ctx.side(r["payee_side"])
        me, you = await self.who(r["payer_side"], r.get("payer")), await self.who(r["payee_side"], r.get("payee"))
        amount = Decimal(r["amount"])
        came = await liquid(payee, you) - Decimal(r["payee_before"])
        if not in_band(came, amount):                       # the same key again until it arrived (a key protects for 24 hours)
            ans = await press_first(self.ctx, r)
            st["presses"] += 1
            st["pressed_at"] = st["pressed_at"] or iso(now)
            st["said"] = f"HTTP {ans.status}: {ans.text[:120]}"
            came = await liquid(payee, you) - Decimal(r["payee_before"])
        paid = Decimal(r["payer_before"]) - await liquid(payer, me)
        words = {r["payer_side"]: ARRIVED_ONCE if amount <= paid <= amount * BAND[1] else
                 (f"the payer paid {paid}" if paid else f"refused: {st['said']}" if st["said"] and not st["said"].startswith("HTTP 2")
                  else "the payer paid nothing yet"),
                 r["payee_side"]: ARRIVED_ONCE if in_band(came, amount) else (f"the payee got {came}" if came else "nothing arrived yet")}
        problems = await _deltas(self.ctx)
        out: Seen = {"through": words["A"] == words["B"] == ARRIVED_ONCE, "word_a": words["A"], "word_b": words["B"],
                     "once": not problems and paid <= amount * BAND[1] and came <= amount * BAND[1],
                     "detail": f"pressed {st['presses']} time(s) with one key, first at {st['pressed_at']}, the last answer {st['said']}"
                     + (f"; {'; '.join(problems)}" if problems else "")}
        if after and st["pressed_at"]:
            out["due_at"] = st["pressed_at"]
        return out

    async def agent_authorized(self, r: Dict[str, Any]) -> Seen:
        me = await self.who("A", r.get("payer"))
        status = await _token_status(self.ctx, me, r.get("token_id"))
        has_all = await liquid(self.ctx.a, me) == Decimal(r["payer_before"])
        room = await room_held(self.ctx.b, r["payer_frame"], r["payee"])
        a = LAPSED if status == "expired" and has_all else f"the token reads {status}, the payer has everything: {has_all}"
        b = LAPSED if room.get("room_open", Decimal(0)) == 0 else f"B still holds {room.get('room_reserved')} for the payee"
        problems = await _deltas(self.ctx)
        due = parse_ts(r.get("expires_at"))
        return {"through": a == LAPSED and b == LAPSED, "word_a": a, "word_b": b, "once": not problems, "due_at": iso(due) if due else None,
                "detail": f"the token {r.get('token_id')} reads {status} at A; B holds {room}" + (f"; {'; '.join(problems)}" if problems else "")}

    async def told(self, key: str, after: Any, did: Optional[str]) -> bool:
        """Whether the owner's bell on that side got the notice of this agent's lapsed payment since the leave."""
        if not isinstance(after, int) or not did:
            raise RuntimeError(f"the bell of side {key} before the leave was not read")
        side = self.ctx.side(key)
        rows = await bell(side, await developer_jwt(side))
        return any(isinstance(x.get("id"), int) and x["id"] > after and x.get("type_key") == TOLD and did in str(x.get("body") or "")
                   for x in rows)

    async def agent_taken_up(self, r: Dict[str, Any]) -> Seen:
        """Paid once after the waking; until 2.8 it went unpaid: nothing can pay the token any more, nothing moved, B holds no room for
        it, and each owner's bell says so."""
        me, you = await self.who("A", r.get("payer")), await self.who("B", r.get("payee"))
        if self.settle_said is None:            # the payer settles once, at its first chance after the waking
            token = self.ctx.store.get("tokens", str(r.get("token_id")))
            if not token:
                raise RuntimeError("the payment token is not in this container's store (recreated since the leave?)")
            ans = await self.ctx.a.rest("POST", "/api/v1/a2a-payment/settle", jwt=me.jwt, body={"token": token})
            self.settle_said = f"HTTP {ans.status}: {ans.text[:160]}"
        status = await _token_status(self.ctx, me, r.get("token_id"))
        amount = Decimal(r["amount"])
        paid = Decimal(r["payer_before"]) - await liquid(self.ctx.a, me)
        came = await liquid(self.ctx.b, you) - Decimal(r["payee_before"])
        room = await room_held(self.ctx.b, r["payer_frame"], r["payee"])
        unpaid_a = status in UNPAID and paid == 0
        unpaid_b = came == 0 and room.get("room_open", Decimal(0)) == 0 and status in UNPAID
        told_a = unpaid_a and await self.told("A", r.get("bell_a_from"), r.get("payer"))
        told_b = unpaid_b and await self.told("B", r.get("bell_b_from"), r.get("payee"))
        unpaid_word = UNPAID_TOLD if told_a and told_b else UNPAID_PAYER_TOLD if told_a else None   # the same word on both sides
        if status == "settled" and in_band(came, amount):
            a = PAID_ONCE
        elif unpaid_a:
            a = unpaid_word if unpaid_word and unpaid_b else ("went unpaid, the payer's owner at A was told" if told_a
                                                               else "went unpaid, the payer's owner at A was not told")
        else:
            a = f"the token reads {status}, the payer paid {paid}"
        if in_band(came, amount):
            b = PAID_ONCE
        elif unpaid_b:
            b = unpaid_word if unpaid_word and unpaid_a else ("went unpaid, the payee's owner at B was told" if told_b
                                                               else "went unpaid, the payee's owner at B was not told")
        else:
            b = f"the payee at B moved by {came}, B holds {room.get('room_reserved')} for it"
        problems = await _deltas(self.ctx)
        return {"through": a in (PAID_ONCE, UNPAID_TOLD, UNPAID_PAYER_TOLD) and a == b, "word_a": a, "word_b": b,
                "once": not problems and paid <= amount * BAND[1] and came <= amount * BAND[1],
                "detail": f"settle after the waking: {self.settle_said}; the token reads {status}" + (f"; {'; '.join(problems)}" if problems else "")}

    async def guild_order(self, r: Dict[str, Any]) -> Seen:
        """A: the order reads settled (its own time: settled_at). B: its list of the orders it bid on says settled (since V0690 the host
        tells it) and the worker's balance rose."""
        you = await self.who("B", r.get("worker"))
        got, refused = await self.ctx.a.tool("guildGetOrder", {"order_id": r.get("order")})
        order = (got or {}).get("order") or {} if not refused and isinstance(got, dict) else {}
        status = str(order.get("status") or "") if order else f"unread: {refused}"
        mine = await self.ctx.b.rest("GET", "/api/v1/guild/cross-registry/mine", params={"order_id": r.get("order")}, jwt=you.jwt)
        rows = mine.body.get("orders") if isinstance(mine.body, dict) else None
        if mine.refused or not isinstance(rows, list):
            raise RuntimeError(f"B's list of the orders it bid on answered HTTP {mine.status}: {mine.text[:120]}")
        state_b = next((str(x.get("state")) for x in rows if isinstance(x, dict) and x.get("order_id") == r.get("order")), "no row")
        amount = Decimal(r["amount"])
        came = await liquid(self.ctx.b, you) - Decimal(r["worker_before"])
        a = SETTLED if status == ORDER_SETTLED else f"the order reads {status}"
        b = SETTLED if state_b == ORDER_SETTLED and in_band(came, amount) else f"B's list reads {state_b}, the worker at B moved by {came}"
        settled_at = parse_ts(order.get("settled_at")) if a == SETTLED else None
        problems = await _deltas(self.ctx)
        return {"through": a == SETTLED and b == SETTLED, "word_a": a, "word_b": b, "once": not problems and came <= amount * BAND[1],
                "own_at": iso(settled_at) if settled_at else None,
                "detail": f"order {r.get('order')} reads {status} at A, {state_b} in B's list; the worker at B moved by {came}"
                + (f"; {'; '.join(problems)}" if problems else "")}

    async def contract_milestone(self, r: Dict[str, Any]) -> Seen:
        me, you = await self.who("A", r.get("client")), await self.who("B", r.get("provider"))
        cid = r.get("contract")

        async def state(side: Side, who: Actor) -> str:
            got, refused = await side.tool("getContractV2", {"contract_id": cid, "agent_jwt": who.jwt})
            if refused or not isinstance(got, dict):
                return f"unread: {refused}"
            return next((str(m.get("status")) for m in got.get("milestones") or [] if m.get("seq") == 1), "no milestone 1")
        sa, sb = await state(self.ctx.a, me), await state(self.ctx.b, you)
        amount = Decimal(r["amount"])
        came = await liquid(self.ctx.b, you) - Decimal(r["provider_before"])
        a = PAID_ONCE if sa == MILESTONE_PAID and in_band(came, amount) else f"milestone 1 reads {sa} at A"
        b = PAID_ONCE if sb == MILESTONE_PAID and in_band(came, amount) else f"milestone 1 reads {sb} at B, the provider moved by {came}"
        problems = await _deltas(self.ctx)
        return {"through": a == PAID_ONCE and b == PAID_ONCE, "word_a": a, "word_b": b, "once": not problems and came <= amount * BAND[1],
                "detail": f"contract {cid}: milestone 1 reads {sa} at A and {sb} at B; the provider moved by {came}"
                + (f"; {'; '.join(problems)}" if problems else "")}

    async def notices(self, r: Dict[str, Any]) -> Seen:
        if not r.get("count"):
            return {"through": False, "unmeasurable": "the bell held nothing before the sleep, so nothing could come twice"}
        rows = await bell(self.ctx.b, await developer_jwt(self.ctx.b))
        before_ids, before_prints = set(r.get("ids") or []), set(r.get("prints") or [])
        new = [x for x in rows if str(x.get("id")) not in before_ids]
        prints = [fingerprint(x) for x in new]
        twice = [x for i, x in enumerate(new) if prints[i] in before_prints or prints[i] in prints[:i]]
        word = TWICE if twice else NO_TWICE
        kinds = sorted({str(x.get("type_key")) for x in twice})
        return {"through": True, "watch_until_limit": not twice, "final": bool(twice), "word_a": word, "word_b": word, "once": True,
                "detail": f"{len(new)} new rows on the bell since the leave, {len(twice)} of them a notice it held already"
                + (f" (type_key {', '.join(kinds)})" if kinds else "")}


def release_of(card: Optional[Dict[str, Any]]) -> Optional[int]:
    """The release a registry's card names in its software version (v0690... -> 690); None when it names none."""
    def find(x: Any) -> Optional[str]:
        if isinstance(x, dict):
            if isinstance(x.get("software_version"), str):
                return x["software_version"]
            for v in x.values():
                got = find(v)
                if got:
                    return got
        return None
    sv = find(card or {}) or ""
    m = re.search(r"(?<!\d)0?([6-9]\d\d)(?!\d)", sv)
    return int(m.group(1)) if m else None


async def look(ctx: Ctx, payload: Dict[str, Any], keep: Keep) -> Dict[str, Any]:
    refs, sleep = payload.get("refs") or {}, payload.get("sleep") or {}
    doors = parse_ts(sleep.get("doors_at"))
    if doors is None:
        raise RuntimeError("look got no time the doors answered")
    within = {k: float(v) for k, v in (payload.get("within") or {}).items()}
    lk = Looker(ctx, refs, sleep, payload.get("acts"))
    lk.within = within
    out: Dict[str, Any] = {"rows": {}, "releases": None}
    cards = {}
    for side in (ctx.a, ctx.b):
        got = await side.rest("GET", "/.well-known/registry-card.json")
        cards[side.key] = release_of(got.body if isinstance(got.body, dict) else None)
    out["releases"] = cards if all(isinstance(v, int) for v in cards.values()) else None
    open_pieces = [k for k in refs if k in within and hasattr(lk, k)]
    seen: Dict[str, Dict[str, Any]] = {k: {"measured": False, "why": "look has not seen it yet"} for k in open_pieces}
    first_at: Dict[str, str] = {}
    while open_pieces:
        now = ctx.now()
        for key in list(open_pieces):
            row = seen[key]
            due = parse_ts(row.get("due_at"))
            since = max(doors, due) if due else doors          # the limit counts from the later of the doors and the piece's due time
            limit_passed = (now - since).total_seconds() > within[key] + MARGIN_S
            lk.closed = {k for k in seen if k not in open_pieces}
            try:
                obs = await getattr(lk, key)(refs[key])
            except Exception as e:  # noqa: BLE001 - read again until its limit; then not measured with its cause, unless it was seen
                row["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
                if limit_passed:
                    if not row.get("measured"):
                        row["why"] = f"look could not read it: {row['last_error']}"
                    open_pieces.remove(key)
                continue
            if obs.get("unmeasurable"):
                seen[key] = {"measured": False, "why": obs["unmeasurable"]}
                open_pieces.remove(key)
                continue
            first_at.setdefault(key, iso(now))
            row.update(measured=True, word_a=obs["word_a"], word_b=obs["word_b"], once=obs.get("once"), final=obs.get("final", False),
                       detail=obs.get("detail", ""), first_look_at=first_at[key])
            row.pop("why", None)
            for k in ("own_at", "due_at"):
                if obs.get(k):
                    row[k] = obs[k]
            if obs["through"]:
                row.setdefault("through_at", iso(now))
            # through and once ends the watching; through but not once is looked at again until the limit (a ledger can be off for
            # seconds while something else is paid): only what is still not once then stays so
            settled = obs["through"] and obs.get("once") is not False
            if settled and not (obs.get("watch_until_limit") and not limit_passed):
                if obs.get("watch_until_limit"):       # the bell: watched to its limit with nothing twice, which is true since the doors
                    row["own_at"] = iso(doors)
                open_pieces.remove(key)
            elif obs.get("final"):
                open_pieces.remove(key)
            else:
                if not obs["through"]:
                    row["absent_at"] = iso(now)
                if limit_passed:
                    open_pieces.remove(key)
        out["rows"] = seen
        keep(out)
        if open_pieces:
            await ctx.sleep(STEP_S)
    return out


# -- end: one piece per call ---------------------------------------------------------------------------------------------------------
async def paid_out(ctx: Ctx, side: Side, did: Optional[str], before: Optional[str], amount: Optional[str]) -> bool:
    """Whether the payee's balance has risen by at least BAND[0] of the amount since the leave, waiting up to SETTLE_S: a throwaway is
    retired only after what it is owed has landed, never while it is on its way."""
    if not did or before is None or amount is None:
        raise RuntimeError("the leave kept no balance before for the payee")
    who = await ctx.actor(side, did)
    want = Decimal(amount) * BAND[0]

    async def rose():
        return await liquid(side, who) - Decimal(before) >= want
    return bool(await ctx.until(rose))


async def _retire(ctx: Ctx, side: Side, did: Optional[str], left: List[str]) -> None:
    if not did:
        return
    label = side.owner or side.agent_label
    try:
        r = await throwaways.retire(side.rig, label, did)
        problem = r[0] if isinstance(r, tuple) else None
    except Exception as e:  # noqa: BLE001
        problem = f"{type(e).__name__}: {e}"
    if problem:
        left.append(f"{did} on {side.key}: {str(problem)[:160]}")
    else:
        ctx.store.drop("agents", did)


async def end_piece(ctx: Ctx, piece: str, refs: Dict[str, Any]) -> Dict[str, Any]:
    """Ends one piece: what waits is accepted, what was only authorized is taken back, then every throwaway gives its units back and is
    retired. Raises naming what could not be ended (the host keeps the piece and tries again next time)."""
    left: List[str] = []
    did_what: List[str] = []
    if piece in ("agent_authorized", "agent_taken_up") and refs.get("token_id"):
        token = ctx.store.get("tokens", str(refs["token_id"]))
        if token and refs.get("payer"):
            try:
                me = await ctx.actor(ctx.a, refs["payer"])
                status = await _token_status(ctx, me, refs["token_id"])
                if status in RELEASABLE:
                    ans = await ctx.a.rest("POST", "/api/v1/a2a-payment/release", jwt=me.jwt, body={"token": token})
                    if ans.refused:
                        left.append(f"the token {refs['token_id']} could not be released: HTTP {ans.status}: {ans.text[:120]}")
                    else:
                        did_what.append(f"the token {refs['token_id']} released")
                elif status in UNDER_WAY:       # nobody can take it back: it is settled or lapses by itself, and is ended then
                    left.append(f"the token {refs['token_id']} is {status}: it ends by itself (settled, or lapsed after "
                                f"{refs.get('expires_at')}); ended again later")
                elif status is None:
                    left.append(f"the token {refs['token_id']} is not in its payer's list")
                if not left:
                    ctx.store.drop("tokens", str(refs["token_id"]))
            except Exception as e:  # noqa: BLE001
                left.append(f"the token {refs['token_id']}: {type(e).__name__}: {str(e)[:160]}")
    if piece == "guild_order" and refs.get("order") and refs.get("poster"):
        oid = refs["order"]
        try:
            me = await ctx.actor(ctx.a, refs["poster"])
            got, refused = await ctx.a.tool("guildGetOrder", {"order_id": oid})
            if refused or not isinstance(got, dict):
                raise RuntimeError(f"it could not be read: {refused or words_of(got)[:120]}")
            status = str((got.get("order") or {}).get("status") or "")
            if refs.get("awarded") and not refs.get("handed_in") and status == "awarded":
                worker = await ctx.actor(ctx.b, refs.get("worker"))
                await _must(ctx.b, "guildCrossRegistryBid", {"agent_jwt": worker.jwt, "target_registry_url": refs.get("home"), "order_id": oid,
                                                             "action": "submit", "deliverable_text": ctx.text()}, "the hand-in")
                did_what.append(f"order {oid} handed in by its worker")
                refs = {**refs, "handed_in": True}
                status = "submitted"
            if refs.get("handed_in"):
                if status == "submitted":
                    await _must(ctx.a, "guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": me.jwt}, "the acceptance")
                    did_what.append(f"order {oid} accepted")
                if not await paid_out(ctx, ctx.b, refs.get("worker"), refs.get("worker_before"), refs.get("amount")):
                    left.append(f"order {oid}: its worker at B was not paid within {int(SETTLE_S)} s (it read {status}); ended again later")
            elif status == "open":
                await _must(ctx.a, "guildCancelOrder", {"order_id": oid, "reason": "90-SL: what the leave left is ended", "agent_jwt": me.jwt},
                            "the cancel")
                did_what.append(f"order {oid} cancelled")
            elif status != "cancelled":
                left.append(f"order {oid} reads {status}: it was neither handed in nor open")
        except Exception as e:  # noqa: BLE001
            left.append(f"order {oid}: {type(e).__name__}: {str(e)[:160]}")
    if piece == "contract_milestone" and refs.get("contract") and refs.get("client"):
        cid = refs["contract"]
        try:
            me = await ctx.actor(ctx.a, refs["client"])
            got, refused = await ctx.a.tool("getContractV2", {"contract_id": cid, "agent_jwt": me.jwt})
            if refused or not isinstance(got, dict):
                raise RuntimeError(f"it could not be read: {refused or words_of(got)[:120]}")
            state = next((str(m.get("status")) for m in got.get("milestones") or [] if m.get("seq") == 1), "")
            if refs.get("handed_in"):
                if state == "submitted":
                    await _must(ctx.a, "releaseContractMilestone", {"contract_id": cid, "seq": 1, "agent_jwt": me.jwt}, "the release")
                    did_what.append(f"contract {cid} released")
                if not await paid_out(ctx, ctx.b, refs.get("provider"), refs.get("provider_before"), refs.get("amount")):
                    left.append(f"contract {cid}: its provider at B was not paid within {int(SETTLE_S)} s (it read {state}); ended again later")
            else:                           # offered, perhaps accepted: what it holds goes back to the client
                await _must(ctx.a, "cancelContract", {"contract_id": cid, "reason": "90-SL: what the leave left is ended", "agent_jwt": me.jwt},
                            "the cancel")
                did_what.append(f"contract {cid} cancelled")
        except Exception as e:  # noqa: BLE001
            left.append(f"contract {cid}: {type(e).__name__}: {str(e)[:160]}")
    if piece == "room_lines" and refs.get("room") and refs.get("host"):
        try:                            # a room moves nothing: archived when it can be, said when it cannot
            me = await ctx.actor(ctx.a, refs["host"])
            ans = await ctx.a.rest("POST", f"/api/v1/chat/rooms/{refs['room']}/act", jwt=me.jwt, body={"action": "archive"})
            did_what.append(f"room {refs['room']} archived" if not ans.refused else
                            f"room {refs['room']} not archived (HTTP {ans.status}: {ans.text[:80]}); it holds nothing that moves")
        except Exception as e:  # noqa: BLE001
            did_what.append(f"room {refs['room']} not archived ({type(e).__name__}: {str(e)[:80]}); it holds nothing that moves")
    if piece == "delegation" and refs.get("credential") and refs.get("issuer"):
        cred = refs["credential"]
        try:                            # a delegation that was not withdrawn while it slept is withdrawn now
            me = await ctx.actor(ctx.a, refs["issuer"])
            mine = await ctx.a.rest("GET", "/api/v1/agents/delegate-cross-registry", jwt=me.jwt)
            rows = (mine.body or {}).get("delegations") if isinstance(mine.body, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError(f"the issuer's list could not be read: HTTP {mine.status}: {mine.text[:120]}")
            state = next((d.get("state") for d in rows if isinstance(d, dict) and d.get("credential_id") == cred), None)
            if state not in ("revoked", "expired"):
                ans = await ctx.a.rest("DELETE", f"/api/v1/agents/delegate-cross-registry/{cred}", jwt=me.jwt)
                if ans.refused:
                    left.append(f"the delegation {cred} reads {state} and could not be withdrawn: HTTP {ans.status}: {ans.text[:120]}")
                else:
                    did_what.append(f"the delegation {cred} withdrawn")
        except Exception as e:  # noqa: BLE001
            left.append(f"the delegation {cred}: {type(e).__name__}: {str(e)[:160]}")
    if piece in ("first_to_parent", "first_to_operator") and refs.get("payer") and refs.get("payee"):
        try:                            # nothing to end unless it is between the two ledgers: paid, not arrived
            payer, payee = ctx.side(refs["payer_side"]), ctx.side(refs["payee_side"])
            paid = Decimal(refs["payer_before"]) - await liquid(payer, await ctx.actor(payer, refs["payer"]))
            came = await liquid(payee, await ctx.actor(payee, refs["payee"])) - Decimal(refs["payee_before"])
            if paid and not in_band(came, Decimal(refs["amount"])):
                left.append(f"{piece}: the payer paid {paid}, the payee got {came}: it is under way between the two ledgers; ended again later")
        except Exception as e:  # noqa: BLE001
            left.append(f"{piece}: {type(e).__name__}: {str(e)[:160]}")
    if left:                        # what holds work stays signed in: without it nobody can end that
        raise RuntimeError("; ".join(left))
    for role, key in (("payer", "A"), ("payee", "B"), ("poster", "A"), ("worker", "B"), ("client", "A"), ("provider", "B"),
                      ("host", "A"), ("guest", "B"), ("issuer", "A"), ("delegate", "B")):
        await _retire(ctx, ctx.side(refs.get(f"{role}_side") or key), refs.get(role), left)
    if left:
        raise RuntimeError("not retired: " + "; ".join(left))
    return {"ended": piece, "did": did_what}


# -- the phase the host calls ----------------------------------------------------------------------------------------------------------
def _only_a_test_network(card_a: Dict[str, Any]) -> None:
    """The acts run on the awake side alone, so that side's own card must say it is a test network."""
    from agentvault_registry.services import mcp_tester_targets as tt
    from . import relation
    if not relation.under_a_test_root(card_a, tt.test_genesis_domains()):
        raise RuntimeError("the sleep's acts run only on a network under a test root")


async def sides_of_this_console(asleep: bool = False) -> Tuple[Side, Side]:
    """The two registries as the treaty suite's runner builds them, refused unless both roots are this console's test roots."""
    from agentvault_registry.api_tests.federation_suite.rig import FederationTestRig
    from agentvault_registry.services import mcp_tester_targets as tt
    from . import relation
    from .runner import _card, _name_side
    rig = FederationTestRig()
    a = Side(rig, key="A", admin="sandbox-A-admin", agent_label="sandbox-A")
    b = Side(rig, key="B", admin="sandbox-B-admin", agent_label="sandbox-B")
    card_a, card_b = await _card(a), None if asleep else await _card(b)
    if card_a is None or (card_b is None and not asleep):
        raise RuntimeError("a registry's public card could not be read")
    _name_side(a, card_a)
    if asleep:
        _only_a_test_network(card_a)
    else:
        _name_side(b, card_b)
    if not asleep:      # the pair's relation needs both cards; leave asked it, both awake, before the sleep
        ok, why = relation.offered(card_a, card_b, tt.test_genesis_domains())
        if not ok:
            raise RuntimeError(f"the sleep runs only between two test networks with a treaty: {why}")
    a.agent_text = b.agent_text = "treaty suite (90-SL): left under way before the partner sleeps, retired when it is ended"
    return a, b


async def sides_of_the_operator(asleep: bool = False) -> Tuple[Side, Side]:
    """The operator's evening: A this console's network registry, B its own operator, refused unless the two cards say so under a test
    root (relation.operator_of)."""
    from agentvault_registry.api_tests.federation_suite.rig import FederationTestRig
    from agentvault_registry.services import mcp_tester_targets as tt
    from . import relation
    from .runner import _card, _name_side
    rig = FederationTestRig()
    a = Side(rig, key="A", admin="sandbox-A-admin", agent_label="sandbox-A")
    b = Side(rig, key="B", admin="sandbox-B-admin", agent_label="sandbox-B")
    card_a, card_b = await _card(a), None if asleep else await _card(b)
    if card_a is None or (card_b is None and not asleep):
        raise RuntimeError("a registry's public card could not be read")
    _name_side(a, card_a)
    if asleep:
        _only_a_test_network(card_a)
    else:
        _name_side(b, card_b)
    if not asleep:      # the pair's relation needs both cards; leave asked it, both awake, before the sleep
        ok, why = relation.operator_of(card_a, card_b, tt.test_genesis_domains())
        if not ok:
            raise RuntimeError(f"the operator's evening runs only between a test network and its own operator: {why}")
    a.agent_text = b.agent_text = "treaty suite (90-SL): the operator's evening, retired when it is ended"
    return a, b


def _kind_refusal(kind: str, names: List[str], operator_names: Tuple[str, ...]) -> Optional[str]:
    """A piece or act of the operator's evening only in a run of that kind, and no other piece in it."""
    wrong = [n for n in names if (n in LEAVE or n in ACTS) and (n in operator_names) != (kind == OPERATOR)]
    if not wrong:
        return None
    return (f"{', '.join(wrong)} belong{'s' if len(wrong) == 1 else ''} to "
            f"{'the operator' + chr(39) + 's evening' if wrong[0] in operator_names else 'a treaty run'}, not to a run of kind {kind or 'short'}")


async def run_phase(phase: str, payload: Dict[str, Any], keep: Optional[Keep] = None, *, ctx: Optional[Ctx] = None) -> Dict[str, Any]:
    keep = keep or (lambda _x: None)
    kind = str(payload.get("kind") or "")
    names = ([str(payload.get("piece"))] if phase in ("leave", "end") else [str(payload.get("act"))] if phase == "meanwhile"
             else [str(k) for k in (payload.get("refs") or {})] if phase == "look" else [])
    wrong = _kind_refusal(kind, names, OPERATOR_PIECES + OPERATOR_ACTS)
    if wrong:
        raise ValueError(wrong)
    if ctx is None:
        of = sides_of_the_operator if kind == OPERATOR else sides_of_this_console
        a, b = await of(asleep=phase == "meanwhile")      # meanwhile: the other side is off and answers nothing
        ctx = Ctx(a, b)
    word = str(payload.get("word") or "")
    if phase in ("leave", "meanwhile", "end") and not _LETTERS.match(word):
        raise ValueError("a leave, a meanwhile act and an end need the run's word: 6 to 24 small letters")
    ctx.word = word
    if phase == "leave":
        piece = payload.get("piece")
        if piece not in LEAVE:
            raise ValueError(f"no piece {piece!r} to leave; the pieces are {', '.join(LEAVE)}")
        return await LEAVE[piece](ctx, keep)
    if phase == "meanwhile":
        act = payload.get("act")
        if act not in ACTS:
            raise ValueError(f"no act {act!r} while the partner sleeps; the acts are {', '.join(ACTS)}")
        return await ACTS[act](ctx, payload.get("refs") or {})
    if phase == "look":
        return await look(ctx, payload, keep)
    if phase == "end":
        return await end_piece(ctx, str(payload.get("piece")), payload.get("refs") or {})
    raise ValueError(f"no phase {phase!r}; the phases are leave, meanwhile, look, end")
