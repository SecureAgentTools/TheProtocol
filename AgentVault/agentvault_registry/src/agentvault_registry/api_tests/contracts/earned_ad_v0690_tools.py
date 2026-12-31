"""The tools and routes V0690 adds or changes, met from outside with the run's own accounts (order 90-MT, points 1 and 2).

Each subject has three rows, `v0690: <subject>: the right call | the refusal | who may not`: one right call judged on its
effect, one refusal with its sentence, and a caller the door must turn away. "Who may not" goes through the run's own
agent and developer tokens, never through the administrator the admin bridge signs in as.

getChatInbox                an offer to the run's provider waits in its contracts as "answer" and is gone once it is
                            withdrawn; a room id over 36 characters is refused; a developer's read says the section is
                            an agent's, and an agent of another person sees nothing of the offer.
guildPostOrder test         an order posted with its test answers the test's kind, and the order read shows it; a test of
                            no known kind posts nothing and moves nothing; a developer's token posts nothing.
guildPostOrder key          (point 2) the same post sent twice under one Idempotency-Key is one order and one hold on the
                            ledger; the same key with another bounty is refused and moves nothing; another agent's same
                            key and body is an order of its own, never the first one's.
guild from-template award  (90-GP) an order posted at the template's door (POST /api/v1/guild/orders/from-template, a
                            starter work type) that names another person's agent and says its bid at or under the
                            bounty is the award: the post and the order read carry the flag and the name, the order
                            came from the work type, and the bounty is held once; the flag without a name posts
                            nothing and moves nothing; a developer's token posts nothing. Nobody bids: an award at
                            once could not be taken back (cancel takes an open order only), and 21-guild walks an
                            award to its payment.
getGuildNetworkOrder        one task of another registry, read through this one: its id and title as the board shows
                            them, its text; an id the other registry does not hold is refused naming that registry; a
                            caller that is not signed in is refused.
listChatRoomFiles           a file the run's agent sent in its own conversation is listed for the other seat, with its
                            name, size and sender; a page over 100 is refused; an agent without a seat is refused.
supportReplyTicket picture  a picture the desk sends with a reply reaches the person's ticket read; a file that is no
                            picture, and a reply with neither words nor a picture, are refused; the person cannot use the
                            desk's door, and another person cannot read the ticket.
adminListOpenTransfers      the administrators' list of sends without a known end says what the database says; a
                            developer and an agent are refused.
pushLoginDirect             the yes and the no to a sign-in without a session: both doors refuse a sign-in they do not
                            know. The right call and "who may not" need a phone's enrolled key and a person's
                            fingerprint, which no tool and no run holds: those two rows say so.

A tool that the target does not serve yet (getGuildNetworkOrder, listChatRoomFiles, adminListOpenTransfers and the
key on guildPostOrder land with V0690's last server commits) is reached through its route; each row says which way it
went (`args_used.via`). The picture in a support reply and the sign-in without a session have no tool by design.
Everything the run makes is its own and is taken away.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import struct
import time
import uuid
import zlib
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _db_one, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import Throwaways, lc, said, unmeasured
from agentvault_registry.api_tests.contracts.mcp_switches import GUILD_ACCEPTANCE_OFF
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the board leaves the run's orders out

TIER = "v0690"
RIGHT, REFUSAL, WHO = "the right call", "the refusal", "who may not"
PARTS = (RIGHT, REFUSAL, WHO)
INBOX, TEST, KEY = "getChatInbox", "guildPostOrder test", "guildPostOrder key"
BOARD, FILES, PICTURE = "getGuildNetworkOrder", "listChatRoomFiles", "supportReplyTicket picture"
BOARD_TRIED = 5                 # tasks of the network board read in the search for one with a text
OPEN, PUSH = "adminListOpenTransfers", "pushLoginDirect"
TEMPLATE = "guild from-template award"
SUBJECTS = (INBOX, TEST, KEY, TEMPLATE, BOARD, FILES, PICTURE, OPEN, PUSH)
# what had no row of its own before this batch (the note of 90-MT counts them): every subject but the two whose tool
# had rows of other parts (getChatInbox's generic contract, guildPostOrder's effect rows without a test or a key)
TOOLS_NEW = (BOARD, FILES, OPEN)                 # tools that land in V0690
TOOLS_CHANGED = (INBOX, TEST, KEY)               # tools V0690 changes
NO_TOOL = (PICTURE, PUSH)                        # routes with no tool by design
ROUTES_CHANGED = (TEMPLATE,)                     # a route V0690 changes that no tool serves (90-GP: the template's door)

FUND = Decimal("6")
# 90-MV: what getMyBalance answers for the units an agent may spend (mcp/tools_agent.py get_my_balance); the batch read a
# field the tool never sends, so every balance read as unread
BALANCE_FIELD = "liquid_balance"
BOUNTY = Decimal("1")
ROOM_MAX = 36
FILES_MAX = 100
WAITING_S = 3600                                 # background_tasks/open_transfer_sweeper.WAITING_S: listed from here
NOT_FOUND = "Tool not found"
NOT_TAKEN = ("unexpected keyword argument", "Invalid params")
KEY_VIA = "route POST /api/v1/guild/orders with an Idempotency-Key (the target's tool takes no key yet)"
FROM_TEMPLATE = "/api/v1/guild/orders/from-template"
TEMPLATE_VIA = "route POST /api/v1/guild/orders/from-template (no tool serves the template's door)"
# a starter the registry checks itself (services/work_types "data-file-schema", kind schema): no attestor, no host checker
WORK_TYPE = "data-file-schema"
WORK_TYPE_TERMS = {"description": "the MCP tester's own records, never delivered", "format": "json"}
WORK_TYPE_TEST = {"params": {"schema": {"type": "array"}}}
NEEDS_NAME = "award_to_intended needs intended_worker_did"
TEMPLATE_CLOSED = ("work_type_not_open", "switched_off", "switched off")
# 90-MV: the door answers "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)" (services/work_types.SWITCHED_OFF)
TESTS_OFF = ("switched_off", "agreed tests are switched off")
AGENTS_ONLY = "this section is an agent's"
ONLY_PICTURES = "a support thread takes pictures only"
NEEDS_WORDS = "a reply needs words or a picture"
PHONE = ("needs a sign-in waiting for a phone's enrolled key and a person's fingerprint over its challenge: no tool and "
         "no run holds one (a tool cannot hold a person's fingerprint), so only the refusals are measured")
FAKE_ASSERTION = {"authenticator_data": "AAAA", "client_data_json": "e30", "signature": "AAAA"}


def row(subject: str, part: str) -> str:
    return f"v0690: {subject}: {part}"


def all_rows() -> List[str]:
    return [row(s, p) for s in SUBJECTS for p in PARTS]


def _dec(value: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _text(answer: Any) -> str:
    return json.dumps(answer, default=str) if not isinstance(answer, str) else answer


def png() -> bytes:
    """One pixel, a real PNG: the registry reads the first bytes, never the name or the declared type alone."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x2a\x6b\x8c")) + chunk(b"IEND", b""))


def multipart(filename: str, mime: str, data: bytes) -> Tuple[bytes, str]:
    boundary = "mt90" + uuid.uuid4().hex
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode()
    return head + data + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


class Batch:
    """The run, its accounts and its rows."""

    def __init__(self, run: _Run, owner: dict, a: dict, b: dict, stranger_dev: dict, stranger: dict,
                 config: Optional[Dict[str, Any]] = None):
        self.run, self.owner, self.a, self.b = run, owner, a, b
        self.config = config if isinstance(config, dict) else {}
        self.stranger_dev, self.stranger = stranger_dev, stranger
        self.outcomes = run.outcomes

    def judged(self, subject: str, part: str, t0: float, fail: Optional[str], code: Any = "200", via: str = "") -> None:
        name = row(subject, part)
        if fail is not None:
            lc()._bugfind(self.outcomes, name, TIER, f"{name}: {fail}")
        else:
            self.outcomes[name] = lc()._make_outcome(name, TIER, True, str(code), int((time.time() - t0) * 1000), None, {})
        if via:
            self.outcomes[name]["args_used"] = {**(self.outcomes[name].get("args_used") or {}), "via": via}

    def unmeasured(self, subject: str, part: str, why: str) -> None:
        unmeasured(self.outcomes, row(subject, part), TIER, why)

    async def rest(self, method: str, path: str, body: Any = None, *, as_jwt: Optional[str] = None,
                   params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
        """One REST call through adminRequest, sent with `as_jwt` (the run's own token) and allowlisted headers."""
        if not headers:
            return await _rest(self.run.bag, self.run.parse, method, path, body, as_jwt=as_jwt, params=params)
        args: Dict[str, Any] = {"method": method, "endpoint": path, "headers": headers}
        if body is not None:
            args["body"] = body
        if as_jwt:
            args["developer_jwt"] = as_jwt
        try:
            _ok, raw, code = await self.run.bag.rpc_admin("theprotocol_adminRequest", args, jwt=self.run.bag.developer_jwt,
                                                          timeout=40)
        except Exception as e:  # noqa: BLE001
            return 0, {"why": f"adminRequest raised {type(e).__name__}"}
        got = self.run.parse(raw) if isinstance(raw, dict) else {}
        got = got if isinstance(got, dict) else {}
        try:
            st = int(got.get("status_code"))
        except (TypeError, ValueError):
            st = int(code) if str(code).isdigit() else 0
        return st, (got.get("response") if "response" in got else got)

    async def reach(self, tool: str, args: Dict[str, Any], method: str, path: str, *, jwt: str = "", admin: bool = False,
                    params: Optional[Dict[str, Any]] = None, body: Any = None) -> Tuple[str, int, Any]:
        """(how it went, the HTTP status, the answer): the tool where the target serves it, else its route with the same
        token (`jwt`: an agent's or a developer's; the administrator's for `admin`)."""
        rpc = self.run.bag.rpc_admin if admin else self.run.rpc
        ok, raw, code = await rpc(f"theprotocol_{tool}", args, jwt=(self.run.bag.developer_jwt if admin else jwt), timeout=40)
        text = _text(raw)
        missing = NOT_FOUND in text
        if not missing and not (not ok and any(w in text for w in NOT_TAKEN)):
            answer = self.run.parse(raw) if ok and isinstance(raw, dict) else raw
            took = bool(ok) and isinstance(answer, dict) and not (answer.get("error") or answer.get("upstream_error"))
            return "tool", (200 if took else (int(code) if str(code).isdigit() else 0)), answer
        why = "the target serves no such tool yet" if missing else f"the tool did not take these arguments ({said(raw)})"
        st, answer = await self.rest(method, path, body, as_jwt=(None if admin else jwt), params=params)
        return f"route {method} {path.split('?')[0]} ({why})", st, answer

    async def balance(self, who: dict) -> Optional[Decimal]:
        ok, answer = await self.run.call("getMyBalance", {"agent_jwt": who["agent_jwt"]})
        return _dec(answer.get(BALANCE_FIELD) if ok else None)

    def tests_off(self) -> Optional[str]:
        """Why a post with an agreed test cannot be judged here, or None: the registry states its guild_acceptance_mode and it is
        not off (90-MV: a registry with the mode off refuses every such post, rightly; that is the switch's row, not this one)."""
        mode = self.config.get("guild_acceptance_mode")
        if mode is None:
            return ("the target's registry-config states no guild_acceptance_mode, so whether agreed tests are on is not guessed "
                    f"({GUILD_ACCEPTANCE_OFF.key})")
        if str(mode) == "off":
            return f"agreed tests are switched off here: the registry-config's {GUILD_ACCEPTANCE_OFF.key} reads off"
        return None


def unread(before: Optional[Decimal], after: Optional[Decimal]) -> str:
    """90-MV: a balance that could not be read is no move of units; the row is not measured, with what was read."""
    return f"the agent's balance could not be read before and after the call ({before} -> {after})"


def _refused(st: int) -> bool:
    """A plain refusal. 422 counts: here the arguments that do not fit ARE the rule a refusal row asks about."""
    return 400 <= st < 500 and st not in (408, 429)


async def _ask(bt: "Batch", tool: str, args: Dict[str, Any], jwt: str = "") -> Tuple[bool, Any, int]:
    """(took, the answer, the HTTP status) of one tool call, the status as the tool carried it (0: none)."""
    ok, raw, code = await bt.run.rpc(f"theprotocol_{tool}", args, jwt=jwt or bt.run.jwt, timeout=40)
    answer = bt.run.parse(raw) if ok and isinstance(raw, dict) else raw
    took = bool(ok) and isinstance(answer, dict) and not (answer.get("error") or answer.get("upstream_error"))
    return took, answer, (200 if took else (int(code) if str(code).isdigit() else 0))


# ── getChatInbox: an offer that waits on the provider ────────────────────────────────────────────────────────


def _contracts(answer: Any) -> Dict[str, Any]:
    section = answer.get("contracts") if isinstance(answer, dict) else None
    return section if isinstance(section, dict) else {}


def _waiting(section: Dict[str, Any], cid: str) -> Optional[dict]:
    return next((i for i in section.get("items") or [] if isinstance(i, dict) and i.get("id") == cid), None)


async def _inbox(bt: Batch, **args: Any) -> Tuple[bool, Any, int]:
    return await _ask(bt, "getChatInbox", args)


async def _inbox_rows(bt: Batch) -> None:
    run, a, b = bt.run, bt.a, bt.b
    t0 = time.time()
    took, made, code = await _ask(bt, "createContract", {"title": f"MCP tester v0690 inbox {run.tag}", "total_amount": "1",
                                                         "provider_did": b["did"], "agent_jwt": a["agent_jwt"]})
    cid = str(made.get("id") or made.get("contract_id") or "") if took else ""
    if not cid:
        for part in (RIGHT, WHO):
            bt.unmeasured(INBOX, part, f"no offer of the run's own could be made (HTTP {code}: {said(made)})")
    else:
        try:
            ok, seen, code = await _inbox(bt, agent_jwt=b["agent_jwt"])
            section = _contracts(seen)
            hit = _waiting(section, cid)
            fail = None
            if not ok:
                fail = f"the provider's inbox was refused (HTTP {code}: {said(seen)})"
            elif section.get("read_failed"):
                fail = f"the provider's contracts could not be read: {section.get('reason')}"
            elif section.get("switched_off"):
                bt.unmeasured(INBOX, RIGHT, f"the contracts section is switched off here: {section.get('reason')}")
                fail = "off"
            elif hit is None:
                fail = f"the offer {cid} to the provider is not among its contracts ({section.get('count')} listed)"
            elif hit.get("waits") != "answer":
                fail = f"the offer waits on the provider as {hit.get('waits')!r}, not 'answer'"
            # who may not: another person's agent sees nothing of it, and a developer's read says the section is an agent's
            t1 = time.time()
            ok_s, theirs, code_s = await _inbox(bt, agent_jwt=bt.stranger["agent_jwt"])
            ok_d, dev, code_d = await _dev_inbox(bt)
            dsec = _contracts(dev)
            if not ok_s:
                bt.judged(INBOX, WHO, t1, f"another person's agent could not read its own inbox (HTTP {code_s}: {said(theirs)})", code_s)
            elif _waiting(_contracts(theirs), cid) is not None:
                bt.judged(INBOX, WHO, t1, f"an agent of another person sees the offer {cid} among its contracts", code_s)
            elif not ok_d:
                bt.judged(INBOX, WHO, t1, f"the owner's own inbox was refused (HTTP {code_d}: {said(dev)})", code_d)
            elif dsec.get("applies") is not False or AGENTS_ONLY not in str(dsec.get("reason") or ""):
                bt.judged(INBOX, WHO, t1, f"a developer's read of the contracts reads {said(dsec)}, not the section an agent's "
                                          f"({AGENTS_ONLY!r})", code_d)
            else:
                bt.judged(INBOX, WHO, t1, None, code_d)
            took, _ = await run.call("cancelContract", {"contract_id": cid, "reason": "MCP tester: the run's own offer",
                                                        "agent_jwt": a["agent_jwt"]})
            cid_kept = cid
            cid = ""
            if fail is None:
                ok2, after, code2 = await _inbox(bt, agent_jwt=b["agent_jwt"])
                if not took:
                    fail = "the offer could not be withdrawn"
                elif not ok2:
                    fail = f"the provider's inbox was refused after the withdrawal (HTTP {code2}: {said(after)})"
                elif _waiting(_contracts(after), cid_kept) is not None:
                    fail = f"the withdrawn offer {cid_kept} still waits on the provider"
            if fail != "off":
                bt.judged(INBOX, RIGHT, t0, fail, code)
        finally:
            if cid:
                await run.call("cancelContract", {"contract_id": cid, "reason": "MCP tester: the run's own offer",
                                                  "agent_jwt": a["agent_jwt"]})
    t2 = time.time()
    ok, answer, code = await _inbox(bt, room="r" * (ROOM_MAX + 1), agent_jwt=b["agent_jwt"])
    if ok:
        bt.judged(INBOX, REFUSAL, t2, f"a room id of {ROOM_MAX + 1} characters was taken: {said(answer)}", code)
    elif not _refused(code):
        bt.unmeasured(INBOX, REFUSAL, f"no refusal and no plain answer came back (HTTP {code})")
    elif not any(w in _text(answer) for w in (str(ROOM_MAX), "room")):
        bt.judged(INBOX, REFUSAL, t2, f"refused, but not for the room id's length: {said(answer)}", code)
    else:
        bt.judged(INBOX, REFUSAL, t2, None, code)


async def _dev_inbox(bt: Batch) -> Tuple[bool, Any, int]:
    return await _ask(bt, "getChatInbox", {}, jwt=bt.owner["access_token"])


# ── guildPostOrder: its test, and the same post twice under one key (point 2) ───────────────────────────────────


def hash_test(tag: str) -> Dict[str, Any]:
    """A test the registry checks itself: the delivery's digest (services/acceptance, kind hash_match)."""
    return {"type": "theprotocol.acceptance/1", "kind": "hash_match", "checker": {"kind": "registry"},
            "params": {"delivery_digest": "sha256:" + hashlib.sha256(f"mt90-{tag}".encode()).hexdigest()},
            "verdict_within_hours": 24}


def _order_args(bt: Batch, who: dict, title: str, **more: Any) -> Dict[str, Any]:
    return {"title": title, "bounty": str(BOUNTY), "spec": "The MCP tester's own order, cancelled at once.",
            "stake_required": "0", "required_skills": _FIXTURE_TAGS, "agent_jwt": who["agent_jwt"], **more}


async def _cancel(bt: Batch, who: dict, oid: str) -> bool:
    took, _ = await bt.run.call("guildCancelOrder", {"order_id": oid, "reason": "MCP tester: the run's own order",
                                                     "agent_jwt": who["agent_jwt"]})
    return took


async def _test_rows(bt: Batch) -> None:
    run, a = bt.run, bt.a
    t0 = time.time()
    off = bt.tests_off()
    if off:
        took, made, code = False, {}, 0
    else:
        b0 = await bt.balance(a)
        took, made, code = await _ask(bt, "guildPostOrder", _order_args(bt, a, f"MCP tester v0690 test {run.tag}",
                                                                          test=hash_test(run.tag)))
    oid = str(made.get("order_id") or "") if took else ""
    if off or (not took and any(w in _text(made) for w in TESTS_OFF)):
        why = off or f"tests at a post are switched off here (GUILD_ACCEPTANCE_MODE): {said(made)}"
        bt.unmeasured(TEST, RIGHT, why)
        bt.unmeasured(TEST, REFUSAL, why)
    elif not oid:
        bt.judged(TEST, RIGHT, t0, f"an order with a test the registry checks itself was refused (HTTP {code}: {said(made)})", code)
    else:
        try:
            # a public read (guildGetOrder is no tier 2 tool, so it takes no inline agent_jwt); the route gives the order's row
            # under "order", its test as acceptance_kind (routers/guild.get_order)
            took, got = await run.call("guildGetOrder", {"order_id": oid})
            row = (got.get("order") or {}) if took and isinstance(got, dict) else {}
            shown = {"kind": row.get("acceptance_kind")} if row.get("acceptance_kind") else {}
            b1 = await bt.balance(a)
            fail = None
            if str((made.get("test") or {}).get("kind")) != "hash_match":
                fail = f"the post answered test {said(made.get('test'))}, not its kind hash_match"
            elif not isinstance(shown, dict) or shown.get("kind") != "hash_match":
                fail = f"the order read shows test {said(shown)}, not the one posted"
            elif b0 is not None and b1 is not None and b0 - b1 != BOUNTY:
                fail = f"the poster's balance went {b0} -> {b1}, not down by the bounty {BOUNTY} once"
            if fail is None and (b0 is None or b1 is None):
                bt.unmeasured(TEST, RIGHT, "the order and its test are right; " + unread(b0, b1))
            else:
                bt.judged(TEST, RIGHT, t0, fail, code)
        finally:
            await _cancel(bt, a, oid)
        t1 = time.time()
        b2 = await bt.balance(a)
        took, answer, code = await _ask(bt, "guildPostOrder", _order_args(bt, a, f"MCP tester v0690 no test {run.tag}",
                                                                            test={"kind": "no-such-kind"}))
        b3 = await bt.balance(a)
        if took:
            if answer.get("order_id"):
                await _cancel(bt, a, str(answer["order_id"]))
            bt.judged(TEST, REFUSAL, t1, f"an order with a test of no known kind was posted: {said(answer)}", code)
        elif not _refused(code):
            bt.unmeasured(TEST, REFUSAL, f"no refusal and no plain answer came back (HTTP {code})")
        elif "kind" not in _text(answer):
            bt.judged(TEST, REFUSAL, t1, f"refused, but not for the test's kind: {said(answer)}", code)
        elif b2 is None or b3 is None:
            bt.unmeasured(TEST, REFUSAL, unread(b2, b3))
        elif b3 != b2:
            bt.judged(TEST, REFUSAL, t1, f"the refused post moved units: {b2} -> {b3}", code)
        else:
            bt.judged(TEST, REFUSAL, t1, None, code)
    t2 = time.time()
    b4 = await bt.balance(a)
    took, answer, code = await _ask(bt, "guildPostOrder", {"title": f"MCP tester v0690 by a person {run.tag}",
                                                           "bounty": str(BOUNTY), "test": hash_test(run.tag),
                                                           "required_skills": _FIXTURE_TAGS},
                                    jwt=bt.owner["access_token"])
    b5 = await bt.balance(a)
    if took and answer.get("order_id"):
        bt.judged(TEST, WHO, t2, f"a developer's token posted an order: {said(answer)}", code)
    elif not _refused(code):
        bt.unmeasured(TEST, WHO, f"no refusal and no plain answer came back (HTTP {code}: {said(answer)})")
    elif b4 is None or b5 is None:
        bt.unmeasured(TEST, WHO, unread(b4, b5))
    elif b5 != b4:
        bt.judged(TEST, WHO, t2, f"the refused post moved units of the run's agent: {b4} -> {b5}", code)
    else:
        bt.judged(TEST, WHO, t2, None, code)


async def _holds(bt: Batch, who: dict, oid: str) -> Optional[List[Decimal]]:
    """The agent's ledger entries that hold the order's bounty (the escrow rail's reference guildref:<id>:hold)."""
    ok, got = await bt.run.call("getMyTegTransactions", {"limit": 100, "agent_jwt": who["agent_jwt"]})
    rows = got.get("transactions") if ok and isinstance(got, dict) else None
    if not isinstance(rows, list):
        return None
    mark = f"guildref:{oid}:hold"
    return [_dec(r.get("amount")) or Decimal(0) for r in rows
            if isinstance(r, dict) and mark in str(r.get("attached_message") or "")]


async def _keyed(bt: Batch, who: dict, key: str, bounty: Decimal) -> Tuple[str, int, Dict[str, Any]]:
    """One post under an Idempotency-Key: the tool's own key first (90-GW: theprotocol_guildPostOrder takes idempotency_key
    and sends it as the header), the route with the header second, where the target's tool does not take a key yet."""
    body = {"title": f"MCP tester v0690 key {bt.run.tag}", "bounty": str(bounty), "spec": "The MCP tester's keyed order.",
            "stake_required": "0", "required_skills": _FIXTURE_TAGS}
    ok, raw, code = await bt.run.rpc("theprotocol_guildPostOrder", {**body, "idempotency_key": key,
                                                                     "agent_jwt": who["agent_jwt"]}, jwt=bt.run.jwt, timeout=40)
    if not (not ok and any(w in _text(raw) for w in NOT_TAKEN)):
        answer = bt.run.parse(raw) if ok and isinstance(raw, dict) else raw
        answer = answer if isinstance(answer, dict) else {"error": said(raw)}
        took = bool(ok) and not (answer.get("error") or answer.get("upstream_error"))
        return "tool", (200 if took else (int(code) if str(code).isdigit() else 0)), answer
    st, answer = await bt.rest("POST", "/api/v1/guild/orders", body, as_jwt=who["agent_jwt"], headers={"Idempotency-Key": key})
    return KEY_VIA, st, answer if isinstance(answer, dict) else {}


async def _key_rows(bt: Batch) -> None:
    a, b = bt.a, bt.b
    key = f"mt90-{bt.run.tag}-{uuid.uuid4().hex[:8]}"
    made: List[Tuple[dict, str]] = []
    try:
        t0 = time.time()
        b0 = await bt.balance(a)
        via, st1, first = await _keyed(bt, a, key, BOUNTY)
        oid = str(first.get("order_id") or "")
        if oid:
            made.append((a, oid))
        if not oid:
            why = f"the keyed post was refused (HTTP {st1}: {said(first)})"
            if st1 == 0:
                for part in PARTS:
                    bt.unmeasured(KEY, part, f"the keyed post could not be sent: {said(first)}")
                return
            bt.judged(KEY, RIGHT, t0, why, st1, via)
        else:
            _via2, st2, again = await _keyed(bt, a, key, BOUNTY)
            b1 = await bt.balance(a)
            holds = await _holds(bt, a, oid)
            fail = None
            if str(again.get("order_id") or "") != oid:
                if again.get("order_id"):
                    made.append((a, str(again["order_id"])))
                fail = f"the same post sent again under its key answered order {again.get('order_id')!r} (HTTP {st2}), not {oid}"
            elif b0 is None or b1 is None:
                bt.unmeasured(KEY, RIGHT, "one order for two sends; " + unread(b0, b1))
                fail = "unread"
            elif b0 - b1 != BOUNTY:
                fail = f"the poster's balance went {b0} -> {b1} after two sends, not down by the bounty {BOUNTY} once"
            elif holds is None:
                bt.unmeasured(KEY, RIGHT, "one order and one bounty taken; the poster's ledger could not be read for the hold")
                fail = "unread"
            elif len(holds) != 1 or holds[0] != BOUNTY:
                fail = f"the ledger holds {len(holds)} entries under guildref:{oid}:hold ({[str(h) for h in holds]}), not one of {BOUNTY}"
            if fail != "unread":
                bt.judged(KEY, RIGHT, t0, fail, st2, via)
        t1 = time.time()
        b2 = await bt.balance(a)
        _via3, st3, other = await _keyed(bt, a, key, BOUNTY + 1)
        b3 = await bt.balance(a)
        if other.get("order_id") and str(other["order_id"]) != oid:
            made.append((a, str(other["order_id"])))
            bt.judged(KEY, REFUSAL, t1, f"the same key with another bounty posted order {other['order_id']}", st3, via)
        elif not _refused(st3):
            bt.unmeasured(KEY, REFUSAL, f"no refusal and no plain answer came back (HTTP {st3}: {said(other)})")
        elif b2 is None or b3 is None:
            bt.unmeasured(KEY, REFUSAL, unread(b2, b3))
        elif b3 != b2:
            bt.judged(KEY, REFUSAL, t1, f"the refused post moved units: {b2} -> {b3}", st3, via)
        else:
            bt.judged(KEY, REFUSAL, t1, None, st3, via)
        t2 = time.time()
        a4, c4 = await bt.balance(a), await bt.balance(b)
        _via4, st4, theirs = await _keyed(bt, b, key, BOUNTY)
        a5, c5 = await bt.balance(a), await bt.balance(b)
        toid = str(theirs.get("order_id") or "")
        if toid:
            made.append((b, toid))
        if not toid:
            bt.judged(KEY, WHO, t2, f"another agent's post under the same key was refused (HTTP {st4}: {said(theirs)})", st4, via)
        elif oid and toid == oid:
            bt.judged(KEY, WHO, t2, f"another agent's post under the same key answered the first agent's order {oid}", st4, via)
        elif None in (a4, a5, c4, c5):
            bt.unmeasured(KEY, WHO, f"the other agent got its own order; the balances could not be read (first {a4} -> {a5}, "
                                    f"other {c4} -> {c5})")
        elif a5 != a4 or c4 - c5 != BOUNTY:
            bt.judged(KEY, WHO, t2, f"the first agent went {a4} -> {a5} and the other {c4} -> {c5}: not the other alone paying "
                                    f"its own bounty", st4, via)
        else:
            bt.judged(KEY, WHO, t2, None, st4, via)
    finally:
        for who, oid in made:
            await _cancel(bt, who, oid)


# ── the template's door: the named worker's award (90-GP) ─────────────────────────────────────────────────


def _from_template_body(bt: Batch, title: str, **more: Any) -> Dict[str, Any]:
    return {"work_type": WORK_TYPE, "title": title, "terms": dict(WORK_TYPE_TERMS), "test": json.loads(json.dumps(WORK_TYPE_TEST)),
            "bounty": float(BOUNTY), "required_skills": list(_FIXTURE_TAGS), **more}


async def _template_rows(bt: Batch) -> None:
    run, a, named = bt.run, bt.a, bt.stranger
    t0 = time.time()
    off = bt.tests_off()      # the work type's order carries an agreed test: the door asks GUILD_ACCEPTANCE_MODE first
    if off:
        st, made = 0, {}
    else:
        b0 = await bt.balance(a)
        st, made = await bt.rest("POST", FROM_TEMPLATE, _from_template_body(bt, f"MCP tester v0690 named award {run.tag}",
                                                                            intended_worker_did=named["did"], award_to_intended=True),
                                 as_jwt=a["agent_jwt"])
    made = made if isinstance(made, dict) else {}
    oid = str(made.get("order_id") or "")
    if off or (not oid and _refused(st) and any(w in _text(made) for w in TEMPLATE_CLOSED)):
        why = off or f"the work type {WORK_TYPE} does not post here (switched off here): {said(made)}"
        bt.unmeasured(TEMPLATE, RIGHT, why)
        bt.unmeasured(TEMPLATE, REFUSAL, why)
    elif not oid:
        if st == 0:
            bt.unmeasured(TEMPLATE, RIGHT, f"the post could not be sent: {said(made)}")
        else:
            bt.judged(TEMPLATE, RIGHT, t0, f"a post at the template's door naming another person's agent as the award was refused "
                                           f"(HTTP {st}: {said(made)})", st, TEMPLATE_VIA)
    else:
        try:
            # the public order read (guildGetOrder is no tier 2 tool: no inline agent_jwt): the order's row under "order"
            took, got = await run.call("guildGetOrder", {"order_id": oid})
            row_ = (got.get("order") or {}) if took and isinstance(got, dict) else {}
            b1 = await bt.balance(a)
            fail = None
            if made.get("award_to_intended") is not True or made.get("intended_worker_did") != named["did"]:
                fail = (f"the post answered award_to_intended {made.get('award_to_intended')!r} for "
                        f"{said(made.get('intended_worker_did'))}, not true for the named agent")
            elif not took:
                fail = f"the order could not be read ({said(got)})"
            elif row_.get("award_to_intended") is not True or row_.get("intended_worker_did") != named["did"]:
                fail = (f"the order read shows award_to_intended {row_.get('award_to_intended')!r} for "
                        f"{said(row_.get('intended_worker_did'))}, not what was posted")
            elif not made.get("template_version_id") or row_.get("template_version_id") != made.get("template_version_id"):
                fail = (f"the order does not name the work type it came from (post {said(made.get('template_version_id'))}, "
                        f"read {said(row_.get('template_version_id'))})")
            elif b0 is not None and b1 is not None and b0 - b1 != BOUNTY:
                fail = f"the poster's balance went {b0} -> {b1}, not down by the bounty {BOUNTY} once"
            if fail is None and (b0 is None or b1 is None):
                bt.unmeasured(TEMPLATE, RIGHT, "the order names the award and its work type; " + unread(b0, b1))
            else:
                bt.judged(TEMPLATE, RIGHT, t0, fail, st, TEMPLATE_VIA)
        finally:
            await _cancel(bt, a, oid)
        t1 = time.time()
        b2 = await bt.balance(a)
        st1, answer = await bt.rest("POST", FROM_TEMPLATE, _from_template_body(bt, f"MCP tester v0690 award, nobody named {run.tag}",
                                                                               award_to_intended=True), as_jwt=a["agent_jwt"])
        answer = answer if isinstance(answer, dict) else {}
        b3 = await bt.balance(a)
        if answer.get("order_id"):
            await _cancel(bt, a, str(answer["order_id"]))
            bt.judged(TEMPLATE, REFUSAL, t1, f"the award flag without a named agent was posted: {said(answer)}", st1, TEMPLATE_VIA)
        elif not _refused(st1):
            bt.unmeasured(TEMPLATE, REFUSAL, f"no refusal and no plain answer came back (HTTP {st1}: {said(answer)})")
        elif NEEDS_NAME not in _text(answer):
            bt.judged(TEMPLATE, REFUSAL, t1, f"refused, but not for the missing name: {said(answer)}", st1, TEMPLATE_VIA)
        elif b2 is None or b3 is None:
            bt.unmeasured(TEMPLATE, REFUSAL, unread(b2, b3))
        elif b3 != b2:
            bt.judged(TEMPLATE, REFUSAL, t1, f"the refused post moved units: {b2} -> {b3}", st1, TEMPLATE_VIA)
        else:
            bt.judged(TEMPLATE, REFUSAL, t1, None, st1, TEMPLATE_VIA)
    t2 = time.time()
    b4 = await bt.balance(a)
    st2, answer = await bt.rest("POST", FROM_TEMPLATE, _from_template_body(bt, f"MCP tester v0690 award by a person {run.tag}",
                                                                           intended_worker_did=named["did"], award_to_intended=True),
                                as_jwt=bt.owner["access_token"])
    answer = answer if isinstance(answer, dict) else {}
    b5 = await bt.balance(a)
    if answer.get("order_id"):
        bt.judged(TEMPLATE, WHO, t2, f"a developer's token posted an order at the template's door: {said(answer)}", st2, TEMPLATE_VIA)
    elif not _refused(st2):
        bt.unmeasured(TEMPLATE, WHO, f"no refusal and no plain answer came back (HTTP {st2}: {said(answer)})")
    elif b4 is None or b5 is None:
        bt.unmeasured(TEMPLATE, WHO, unread(b4, b5))
    elif b5 != b4:
        bt.judged(TEMPLATE, WHO, t2, f"the refused post moved units of the run's agent: {b4} -> {b5}", st2, TEMPLATE_VIA)
    else:
        bt.judged(TEMPLATE, WHO, t2, None, st2, TEMPLATE_VIA)


# ── getGuildNetworkOrder: one task of another registry ───────────────────────────────────────────────────────────


async def _board_rows(bt: Batch) -> None:
    jwt = bt.a["agent_jwt"]
    st, board = await bt.rest("GET", "/api/v1/guild/network-board", as_jwt=jwt)
    orders = [o for o in (board.get("orders") or [] if isinstance(board, dict) else [])
              if isinstance(o, dict) and o.get("host_registry") and (o.get("id") or o.get("order_id"))]
    # who may not: a caller that is not signed in, asked about a task the board shows (so that no other refusal can stand in
    # for the sign-in's), else about one nobody holds; the door asks who calls before anything else
    t2 = time.time()
    at_w, id_w = ((str(orders[0]["host_registry"]), str(orders[0].get("id") or orders[0].get("order_id"))) if orders
                  else ("https://nowhere.invalid", "gwo_" + "0" * 24))
    via, st_w, who = await bt.reach("getGuildNetworkOrder", {"target_registry_url": at_w, "order_id": id_w}, "GET",
                                    "/api/v1/guild/network-board/order", jwt="not-a-token", params={"at": at_w, "id": id_w})
    if st_w in (401, 403):
        bt.judged(BOARD, WHO, t2, None, st_w, via)
    elif st_w == 200:
        bt.judged(BOARD, WHO, t2, f"a caller that is not signed in was answered: {said(who)}", st_w, via)
    elif _refused(st_w):
        bt.judged(BOARD, WHO, t2, f"a caller that is not signed in was refused HTTP {st_w}, not for its sign-in: {said(who)}",
                  st_w, via)
    else:
        bt.unmeasured(BOARD, WHO, f"no refusal and no plain answer came back (HTTP {st_w}: {said(who)})")
    if not orders:
        why = (f"the network board shows no task of another registry here (HTTP {st}, "
               f"{(board or {}).get('peers_polled') if isinstance(board, dict) else '?'} peers polled)")
        bt.unmeasured(BOARD, RIGHT, why)
        bt.unmeasured(BOARD, REFUSAL, why)
        return
    # a task whose poster wrote no text is answered with spec null (the column takes it): it shows nothing of the text, so
    # the next task of the board is read
    for pick in orders[:BOARD_TRIED]:
        at, oid = str(pick["host_registry"]), str(pick.get("id") or pick.get("order_id"))
        t0 = time.time()
        via, st, got = await bt.reach("getGuildNetworkOrder", {"target_registry_url": at, "order_id": oid, "agent_jwt": jwt}, "GET",
                                      "/api/v1/guild/network-board/order", jwt=jwt, params={"at": at, "id": oid})
        order = got.get("order") if isinstance(got, dict) else None
        textless = (st == 200 and isinstance(order, dict) and str(order.get("id") or order.get("order_id")) == oid
                    and order.get("title") == pick.get("title") and "spec" in order and order["spec"] is None
                    and got.get("host_registry") == at)
        if not textless:
            break
    if st != 200 or not isinstance(order, dict):
        bt.judged(BOARD, RIGHT, t0, f"the task {oid} at {at}, shown on the board, could not be read (HTTP {st}: {said(got)})", st, via)
    elif str(order.get("id") or order.get("order_id")) != oid or order.get("title") != pick.get("title"):
        bt.judged(BOARD, RIGHT, t0, f"the read answered task {order.get('id')!r} titled {order.get('title')!r}, the board "
                                    f"{oid!r} titled {pick.get('title')!r}", st, via)
    elif "spec" not in order:
        bt.unmeasured(BOARD, RIGHT, f"the task was read, and {at} sends no text yet (a registry before V0690)")
    elif textless:
        bt.unmeasured(BOARD, RIGHT, f"none of the {len(orders[:BOARD_TRIED])} task(s) read from the board has a text: their posters wrote none")
    elif not isinstance(order.get("spec"), str) or got.get("host_registry") != at:
        bt.judged(BOARD, RIGHT, t0, f"the text reads {said(order.get('spec'))} and the host {got.get('host_registry')!r}", st, via)
    else:
        bt.judged(BOARD, RIGHT, t0, None, st, via)
    t1 = time.time()
    nobody = "gwo_" + "0" * 24
    via, st, got = await bt.reach("getGuildNetworkOrder", {"target_registry_url": at, "order_id": nobody, "agent_jwt": jwt}, "GET",
                                  "/api/v1/guild/network-board/order", jwt=jwt, params={"at": at, "id": nobody})
    if st == 200:
        bt.judged(BOARD, REFUSAL, t1, f"a task the other registry does not hold was answered: {said(got)}", st, via)
    elif not _refused(st):
        bt.unmeasured(BOARD, REFUSAL, f"no refusal and no plain answer came back (HTTP {st}: {said(got)})")
    elif "refused_by" not in _text(got):
        bt.judged(BOARD, REFUSAL, t1, f"refused without naming the registry that refused (refused_by): {said(got)}", st, via)
    else:
        bt.judged(BOARD, REFUSAL, t1, None, st, via)


# ── listChatRoomFiles: a file in the run's own conversation ──────────────────────────────────────────────────────


async def _files_of(bt: Batch, cid: str, who: dict, **more: Any) -> Tuple[str, int, Any]:
    params = {k: v for k, v in more.items()}
    return await bt.reach("listChatRoomFiles", {"conversation_id": cid, **more, "agent_jwt": who["agent_jwt"]}, "GET",
                          f"/api/v1/chat/conversations/{cid}/files", jwt=who["agent_jwt"], params=params or None)


async def _files_rows(bt: Batch) -> None:
    run, a, b = bt.run, bt.a, bt.b
    upload = getattr(run.bag, "http_in_target", None)
    took, sent, code = await _ask(bt, "sendChatMessage", {"agent_jwt": a["agent_jwt"], "target_agent_did": b["did"],
                                                          "body": f"the MCP tester's own message {run.tag}"})
    cid = str(sent.get("conversation_id") or "") if took else ""
    if not cid:
        for part in PARTS:
            bt.unmeasured(FILES, part, f"no conversation of the run's own could be opened (HTTP {code}: {said(sent)})")
        return
    await run.call("respondChatRequest", {"conversation_id": cid, "action": "accept", "agent_jwt": b["agent_jwt"]})
    t0 = time.time()
    if upload is None:
        bt.unmeasured(FILES, RIGHT, "a file is sent by an upload (multipart), which this run makes from inside the target "
                                    "only (bag.http_in_target), and this flow carries none")
    else:
        data = png()
        payload, ctype = multipart(f"mt90-{run.tag}.png", "image/png", data)
        up_code, up_text = await upload("POST", f"/api/v1/chat/conversations/{cid}/attachments", body=payload,
                                        content_type=ctype, bearer=a["agent_jwt"])
        try:
            att = json.loads(up_text)
        except ValueError:
            att = {}
        aid = str(att.get("attachment_id") or "") if isinstance(att, dict) else ""
        if not str(up_code).startswith("2") or not aid:
            bt.unmeasured(FILES, RIGHT, f"the run's file could not be uploaded (HTTP {up_code or 'none'}: {up_text[:160]})")
        else:
            st, posted = await bt.rest("POST", f"/api/v1/chat/conversations/{cid}/messages",
                                       {"kind": "card", "card": att.get("card"), "client_ref": f"mt90-{uuid.uuid4().hex[:12]}"},
                                       as_jwt=a["agent_jwt"])
            if not 200 <= st < 300:
                bt.unmeasured(FILES, RIGHT, f"the file's line could not be sent (HTTP {st}: {said(posted)})")
            else:
                via, st, got = await _files_of(bt, cid, b)
                files = got.get("files") if isinstance(got, dict) else None
                hit = next((f for f in files or [] if isinstance(f, dict) and f.get("attachment_id") == aid), None)
                if st != 200 or not isinstance(files, list):
                    bt.judged(FILES, RIGHT, t0, f"the other seat's list was refused (HTTP {st}: {said(got)})", st, via)
                elif hit is None:
                    bt.judged(FILES, RIGHT, t0, f"the file {aid} sent in the conversation is not listed ({len(files)} listed)", st, via)
                elif (int(hit.get("bytes") or -1) != len(data) or hit.get("name") != f"mt90-{run.tag}.png"
                      or str(hit.get("sender_id") or "").lower() != a["did"].lower()):
                    bt.judged(FILES, RIGHT, t0, f"the file is listed as {hit.get('name')!r}, {hit.get('bytes')} bytes, from "
                                                f"{hit.get('sender_id')!r}: not {len(data)} bytes from the sender", st, via)
                elif hit.get("sender_relation") not in (None, "household"):
                    bt.judged(FILES, RIGHT, t0, f"the sender, an agent of the same person, is called {hit.get('sender_relation')!r}, "
                                                f"not 'household'", st, via)
                else:
                    bt.judged(FILES, RIGHT, t0, None, st, via)
    t1 = time.time()
    via, st, got = await _files_of(bt, cid, b, limit=FILES_MAX + 1)
    if st == 200:
        bt.judged(FILES, REFUSAL, t1, f"a page of {FILES_MAX + 1} was answered: {said(got)}", st, via)
    elif not _refused(st):
        bt.unmeasured(FILES, REFUSAL, f"no refusal and no plain answer came back (HTTP {st}: {said(got)})")
    elif not any(w in _text(got) for w in ("limit", str(FILES_MAX))):
        bt.judged(FILES, REFUSAL, t1, f"refused, but not for the page's size: {said(got)}", st, via)
    else:
        bt.judged(FILES, REFUSAL, t1, None, st, via)
    t2 = time.time()
    via, st, got = await _files_of(bt, cid, bt.stranger)
    if st == 200:
        bt.judged(FILES, WHO, t2, f"an agent with no seat in the conversation was answered its files: {said(got)}", st, via)
    elif not _refused(st):
        bt.unmeasured(FILES, WHO, f"no refusal and no plain answer came back (HTTP {st}: {said(got)})")
    else:
        bt.judged(FILES, WHO, t2, None, st, via)


# ── a picture in a reply to a support ticket (no tool: a page's job) ─────────────────────────────────────────────


async def _picture_rows(bt: Batch) -> None:
    run, bag = bt.run, bt.run.bag
    person = bt.owner["access_token"]
    took, made, code = await _ask(bt, "submitSupportTicket", {
        "subject": f"MCP tester {run.tag}: a picture in a reply", "message": f"MCP tester {run.tag}: the person asks the desk",
        "category": "question", "priority": "low"}, jwt=person)
    tid = made.get("id") if took else None
    if not isinstance(tid, int):
        for part in PARTS:
            bt.unmeasured(PICTURE, part, f"the run's ticket could not be opened (HTTP {code}: {said(made)})")
        return
    upload = getattr(bag, "http_in_target", None)
    via = "route POST /api/v1/admin/support/tickets/{id}/pictures, then POST .../reply (no tool: a page's job)"
    try:
        t0 = time.time()
        if upload is None:
            bt.unmeasured(PICTURE, RIGHT, "a picture is uploaded as a file (multipart), which this run sends from inside the "
                                          "target only (bag.http_in_target), and this flow carries none")
        else:
            data = png()
            payload, ctype = multipart(f"mt90-{run.tag}.png", "image/png", data)
            up_code, up_text = await upload("POST", f"/api/v1/admin/support/tickets/{tid}/pictures", body=payload,
                                            content_type=ctype, bearer=bag.developer_jwt)
            try:
                pic = json.loads(up_text)
            except ValueError:
                pic = {}
            aid = str(pic.get("attachment_id") or "") if isinstance(pic, dict) else ""
            if not str(up_code).startswith("2") or not aid:
                bt.judged(PICTURE, RIGHT, t0, f"the desk's picture was refused (HTTP {up_code or 'none'}: {up_text[:160]})",
                          up_code or "0", via)
            else:
                st, replied = await bt.rest("POST", f"/api/v1/admin/support/tickets/{tid}/reply",
                                            {"message": "", "attachment_ids": [aid]})
                st2, read = await bt.rest("GET", f"/api/v1/support/tickets/{tid}", as_jwt=person)
                msgs = read.get("messages") if isinstance(read, dict) else None
                pics = [p for m in msgs or [] if isinstance(m, dict) for p in m.get("pictures") or []
                        if isinstance(p, dict) and p.get("attachment_id") == aid]
                if st != 200:
                    bt.judged(PICTURE, RIGHT, t0, f"the reply naming the picture was refused (HTTP {st}: {said(replied)})", st, via)
                elif st2 != 200 or not isinstance(msgs, list):
                    bt.judged(PICTURE, RIGHT, t0, f"the person could not read the ticket (HTTP {st2}: {said(read)})", st2, via)
                elif len(pics) != 1:
                    bt.judged(PICTURE, RIGHT, t0, f"the person's ticket read shows the picture {len(pics)} times, not once", st2, via)
                elif pics[0].get("mime") != "image/png" or int(pics[0].get("bytes") or -1) != len(data):
                    bt.judged(PICTURE, RIGHT, t0, f"the picture reads {pics[0].get('mime')!r}, {pics[0].get('bytes')} bytes: not "
                                                  f"the PNG of {len(data)} bytes the desk sent", st2, via)
                else:
                    bt.judged(PICTURE, RIGHT, t0, None, st2, via)
        t1 = time.time()
        st, got = await bt.rest("POST", f"/api/v1/admin/support/tickets/{tid}/reply", {"message": "  ", "attachment_ids": []})
        fail: Optional[str] = None
        if 200 <= st < 300:
            fail = f"a reply with neither words nor a picture was taken: {said(got)}"
        elif not _refused(st):
            bt.unmeasured(PICTURE, REFUSAL, f"no refusal and no plain answer came back (HTTP {st}: {said(got)})")
            fail = "unsaid"
        elif NEEDS_WORDS not in _text(got):
            fail = f"an empty reply was refused, but not in its words ({NEEDS_WORDS!r}): {said(got)}"
        elif upload is not None:
            payload, ctype = multipart("mt90-not-a-picture.txt", "text/plain", b"MCP tester: words, not a picture")
            up_code, up_text = await upload("POST", f"/api/v1/admin/support/tickets/{tid}/pictures", body=payload,
                                            content_type=ctype, bearer=bag.developer_jwt)
            if str(up_code).startswith("2"):
                fail = f"a text file was taken as a picture: {up_text[:160]}"
            elif ONLY_PICTURES not in up_text:
                fail = f"a text file was refused, but not in its words ({ONLY_PICTURES!r}): HTTP {up_code}: {up_text[:160]}"
        if fail != "unsaid":
            bt.judged(PICTURE, REFUSAL, t1, fail, st, via)
        t2 = time.time()
        st, got = await bt.rest("POST", f"/api/v1/admin/support/tickets/{tid}/reply",
                                {"message": "MCP tester: the person at the desk's door"}, as_jwt=person)
        st2, seen = await bt.rest("GET", f"/api/v1/support/tickets/{tid}", as_jwt=bt.stranger_dev["access_token"])
        if 200 <= st < 300:
            bt.judged(PICTURE, WHO, t2, f"the person replied through the desk's door: {said(got)}", st, via)
        elif 200 <= st2 < 300:
            bt.judged(PICTURE, WHO, t2, f"another person read the ticket: {said(seen)}", st2, via)
        elif not (_refused(st) and _refused(st2)):
            bt.unmeasured(PICTURE, WHO, f"no plain refusal came back (HTTP {st} and {st2})")
        else:
            bt.judged(PICTURE, WHO, t2, None, st, via)
    finally:
        await bt.rest("POST", f"/api/v1/support/tickets/{tid}/status", {"status": "closed"}, as_jwt=person)


# ── adminListOpenTransfers: the sends without a known end ────────────────────────────────────────────────────────

OPEN_COUNT_SQL = f"SELECT count(*) FROM open_transfers WHERE sent_at < now() - interval '{WAITING_S} seconds'"


def _when(value: Any) -> Optional[_dt.datetime]:
    try:
        at = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=_dt.timezone.utc)


def open_list_problem(answer: Any, counted: Any, now: _dt.datetime) -> Optional[str]:
    """What is wrong with the list beside the database's own count, else None."""
    if not isinstance(answer, dict) or not isinstance(answer.get("rows"), list) or not isinstance(answer.get("count"), int):
        return f"the answer is no list with a count: {said(answer)}"
    rows, count = answer["rows"], answer["count"]
    if count != counted:
        return f"the list counts {count} sends without a known end, the database {counted}"
    if len(rows) != min(count, 200):
        return f"the list holds {len(rows)} rows for a count of {count}"
    times = [_when(r.get("sent_at")) if isinstance(r, dict) else None for r in rows]
    if any(t is None for t in times):
        return "a row names no time it was sent"
    if any(t > now - _dt.timedelta(seconds=WAITING_S - 120) for t in times):
        return "a row younger than an hour is listed"
    if times != sorted(times):
        return "the rows are not oldest first"
    return None


async def _open_rows(bt: Batch) -> None:
    path = "/api/v1/teg/open-transfers"
    t0 = time.time()
    via, st, got = await bt.reach("adminListOpenTransfers", {}, "GET", path, admin=True)
    counted, why = await _db_one(bt.run.bag, OPEN_COUNT_SQL, {})
    if st != 200:
        bt.judged(OPEN, RIGHT, t0, f"the administrators' list was refused (HTTP {st}: {said(got)})", st, via)
    elif why or counted is None:
        bt.unmeasured(OPEN, RIGHT, f"the list answered; the database it is compared with could not be read ({why})")
    else:
        bt.judged(OPEN, RIGHT, t0, open_list_problem(got, int(counted), _dt.datetime.now(_dt.timezone.utc)), st, via)
    for part, token, who in ((REFUSAL, bt.owner["access_token"], "a developer without the treasury flag"),
                             (WHO, bt.a["agent_jwt"], "an agent")):
        t1 = time.time()
        st, got = await bt.rest("GET", path, as_jwt=token)
        if st == 200:
            bt.judged(OPEN, part, t1, f"{who} was answered the list: {said(got)}", st, f"route GET {path}")
        elif not _refused(st):
            bt.unmeasured(OPEN, part, f"no refusal and no plain answer came back (HTTP {st}: {said(got)})")
        elif part == REFUSAL and not any(w in _text(got).lower() for w in ("admin", "treasury", "permission", "forbidden")):
            bt.judged(OPEN, part, t1, f"refused, but not for the right it needs: {said(got)}", st, f"route GET {path}")
        else:
            bt.judged(OPEN, part, t1, None, st, f"route GET {path}")


# ── the yes and the no to a sign-in without a session ────────────────────────────────────────────────────────────


async def _push_rows(bt: Batch) -> None:
    bt.unmeasured(PUSH, RIGHT, PHONE)
    bt.unmeasured(PUSH, WHO, PHONE)
    nobody = uuid.uuid4().hex
    t0 = time.time()
    fails: List[str] = []
    last = 0
    for door in ("approve-direct", "deny-direct"):
        st, got = await bt.rest("POST", f"/api/v1/auth/push-login/{nobody}/{door}", FAKE_ASSERTION)
        last = st
        if 200 <= st < 300:
            fails.append(f"{door} answered a sign-in nobody asked for: {said(got)}")
        elif st != 404 or "Unknown approval" not in _text(got):
            fails.append(f"{door} answered HTTP {st} ({said(got)}), not 404 'Unknown approval'")
    via = "route POST /api/v1/auth/push-login/{id}/approve-direct and deny-direct (no tool: a person's fingerprint)"
    bt.judged(PUSH, REFUSAL, t0, "; ".join(fails) or None, last, via)


# ── the batch ────────────────────────────────────────────────────────────────────────────────────────────────


async def lifecycle_v0690_tools(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    rows = all_rows()

    def skip_all(why: str) -> None:
        for name in rows:
            if name not in outcomes:
                unmeasured(outcomes, name, TIER, why)
    took, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    config = parse(body) if took and isinstance(body, dict) else {}
    config = config if isinstance(config, dict) else {}
    staged, why = sandbox_stated(bool(took), code, config)
    if not staged:
        return skip_all(f"the run's own people and agents are made only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "v0690")
    run.own = own
    try:
        owner = await own.developer("v0690-owner")
        stranger_dev = await own.developer("v0690-stranger")
        if owner.get("why") or stranger_dev.get("why"):
            return skip_all(f"no throwaway person: {owner.get('why') or stranger_dev.get('why')}")
        if not owner.get("access_token"):
            return skip_all("no throwaway person: the owner has no sign-in")
        # 90-MV: the developers' bridge refuses a call with no bearer, whatever agent_jwt rides inline (mcp/server.py)
        run.jwt = owner["access_token"]
        made = [await own.agent(owner, label) for label in ("a", "b")] + [await own.agent(stranger_dev, "s")]
        bad = next((x["why"] for x in made if x.get("why")), None)
        if bad:
            return skip_all(f"no throwaway agent: {bad}")
        a, b, stranger = made
        for who in (a, b):
            funded = await _fund(run, who["did"], FUND)
            if funded:
                return skip_all(funded)
        bt = Batch(run, owner, a, b, stranger_dev, stranger, config)
        parts = ((INBOX, _inbox_rows), (TEST, _test_rows), (KEY, _key_rows), (TEMPLATE, _template_rows), (BOARD, _board_rows),
                 (FILES, _files_rows), (PICTURE, _picture_rows), (OPEN, _open_rows), (PUSH, _push_rows))
        for subject, part in parts:
            try:
                await part(bt)
            except Exception as e:  # noqa: BLE001 - one part that breaks must not leave the others unmeasured
                broke = f"the part broke before it could judge ({type(e).__name__}: {str(e)[:120]})"
                for p in PARTS:
                    if row(subject, p) not in outcomes:
                        unmeasured(outcomes, row(subject, p), TIER, broke)
        skip_all("this part of the batch did not run")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_v0690_tools", "makes": True, "runner": lifecycle_v0690_tools, "needs": ("target_db",)}]
