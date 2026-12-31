"""§MCPTEST30 (V0652, tester batch 4, Guild order gwo_39e726e914785352bfdc9557, agentvault2-d3, 2026-11-01): the ten chat
tools V0652 adds, earned on an organization room of the run's own (session-release's ask in the sessions' room, seq 429;
(w)'s acceptance: each tool's earned path on the pairs, as earned_ad_chat_approvals did for (l)).

Only where the target is torn down after its run (MCP_TESTER_EPHEMERAL_TARGET: the nightly and proof pairs): the run
makes an organization and opens its room, which stays after the organization is deleted. Elsewhere every row below is
NOT MEASURED with the reason; the sweep's contracts (mcp_contracts.py) still pin each tool's refusal of a room that is not
the caller's.

The room: D, a throwaway developer, owns an organization; its agent A is assigned; M, a second throwaway developer, joins
as a plain member (invited by D, accepted by M); S, a third, is a stranger to it. The room opens for D, A and M.
  (w) the phone set
    getChatUnreadCount        D's count, read before A writes one line in the room; after it, the count is higher
    markChatRead              D marks the room read to A's line: D's count falls back
    getChatAttachment         D shares a text file in the room (the upload route, multipart, from inside the target);
                              A reads it back, the same text; S is refused ("not a participant in this conversation")
    listChatApprovals         A asks an approval in the room: D's list names it with can_decide true; M's names it with
                              can_decide false (any member reads, only deciders decide)
    listWaitingChatApprovals  D's waiting list names it; M's (a member, not a decider) does not; A's token is refused
    enum: listChatApprovals   (V0653, batch 4's finding) its status filter in the room, which holds the request above
                              pending and a second one decided at once (denied): pending names the pending one alone,
                              decided the decided one alone, all both, no status the pending one (the documented
                              default); a value the tool advertises and this check does not know is red. Recorded under
                              the sweep's own row name and marked measured_in, which the sweep's enum probe keeps (it asks
                              with no room of the caller's, so its own row read NOT MEASURED)
  (aa) the progress card
    postChatProgress          A posts a progress card (running, two steps)
    updateChatProgress        A moves its steps on: changed, and getChatCardHistory holds the revision
    getChatCardHistory        (that read-back)
                              refused: D updating A's card ("only whoever posted this card updates it"); after A closes
                              it (passed), any update ("this card is closed")
  (ac) the room's status board
    getChatBoard              D reads it: can_edit true; M's read: can_edit false
    updateChatBoard           D writes it against the revision read: the next read shows the text at the next revision
                              refused: a write against the replaced revision ("the board changed since you read it"),
                              the board still D's text; M, whom the owner did not name ("keeps its status board")
  (V0653's (w), V0654 (at) item 16, Guild order gwo_a4be529fdaa3e5f38143606e: in the pair proof since V0653)
    how each line was sent    D makes a developer key of its own; D signed in, the key and A each post one line in the
                              room; read back (readThread), each says how it was sent: session, api_key, agent
                              refused: the key deciding A's request ("an API key cannot decide it", 403, whatever the
                              key's scopes); read back, the request is still pending. The key is revoked after the run
                              and never written into a row.
The approvals are denied (deny never asks a phone); the organization is deleted after; the developers and the agent are
removed (Throwaways). Nothing moves money."""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import EPHEMERAL_ENV, ephemeral_target
from agentvault_registry.api_tests.contracts.enum_filter import PREFIX as ENUM_PREFIX
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, ensure_asked, lc, not_reached, refusal_row, refusal_step, said, step, unmeasured,
)

UNREAD = "theprotocol_getChatUnreadCount"
MARK = "theprotocol_markChatRead"
ATTACH = "theprotocol_getChatAttachment"
LISTA = "theprotocol_listChatApprovals"
WAITING = "theprotocol_listWaitingChatApprovals"
POSTP = "theprotocol_postChatProgress"
UPDP = "theprotocol_updateChatProgress"
HIST = "theprotocol_getChatCardHistory"
BOARD = "theprotocol_getChatBoard"
WBOARD = "theprotocol_updateChatBoard"
TIERS = {UNREAD: "2", MARK: "2", ATTACH: "2", LISTA: "2", WAITING: "3", POSTP: "2", UPDP: "2", HIST: "2", BOARD: "2",
         WBOARD: "2"}
# V0653: the sweep's enum row for listChatApprovals, measured in the run's own room (the module docstring)
ENUM_ROW = ENUM_PREFIX + "listChatApprovals"
STATUS_WANT = ("pending", "decided", "all")          # the vocabulary this check knows: pending is the default
MEMBER_LIST_ROW = "chat: a member who is not a decider reads a room's requests, can_decide false"
MEMBER_WAIT_ROW = "chat: a member who is not a decider waits on none of a room's requests"
MEMBER_BOARD_ROW = "chat: a member the owner did not name reads the board, can_edit false"
# V0654 (at), item 16: V0653's (w), how each line was sent, and a developer key that never decides
DECIDE = "theprotocol_decideChatApproval"
SENT_WITH_ROW = "chat: each line says how it was sent: signed in (session), a developer key (api_key), an agent (agent)"
KEY_UNDECIDED_ROW = "chat: a request a developer key tried to decide stays pending"
KEY_DECIDE_WHAT = "with a developer key"
SENT_WITH_WANT = {"session": "session", "api_key": "api_key", "agent": "agent"}
# the row's evidence names each line by how it was sent, in words the run record keeps: a key holding "session" or
# "api_key" is redacted by the audit sanitizer (result_excerpt), which hid the very values the row reads
LINES = {"session": "signed in", "api_key": "with a developer key", "agent": "as the agent"}
SENT_WITH_READ = {LINES[k]: v for k, v in SENT_WITH_WANT.items()}
ROWS = {MEMBER_LIST_ROW: "3", MEMBER_WAIT_ROW: "3", MEMBER_BOARD_ROW: "3", SENT_WITH_ROW: "3", KEY_UNDECIDED_ROW: "3"}
NOT_EPHEMERAL = (f"the run opens an organization room of its own only where its target is torn down after the run "
                 f"({EPHEMERAL_ENV}=true: the nightly and proof pairs); a room stays after its organization is deleted")
FILE_TEXT = "The MCP tester's shared file.\nSecond line: read back word for word.\n"
# 91-MT group 2: who may not, in the run's own room. The stranger S (or its agent) is outside it; the plain member M is in it
# where only the owner, a named approver, the room's keepers or a card's author may. Each refusal is held to who asks and
# the door's words, and the room is read right after through another door.
SEND = "theprotocol_sendChatMessage"
REQUEST = "theprotocol_requestChatApproval"
OUTSIDE = "by a person outside the room"
OUTSIDE_AGENT = "by an agent outside the room"
MEMBER = "by a plain member of the room"
NOT_IN_ORG = "you are not an active member of this organization"          # services/chat_service.resolve_membership
NOT_DECIDER = "only the organization's owner or a named approver decides approval requests"     # routers/chat
NOT_AUTHOR = "only whoever posted this card updates it"                    # services/chat_service.update_card
NOT_KEEPER = "the room's owner, or a member the owner named, keeps its status board"   # services/chat_board.set_board
WHO_ROWS = ((MARK, OUTSIDE), (SEND, OUTSIDE), (REQUEST, OUTSIDE_AGENT), (DECIDE, OUTSIDE), (DECIDE, MEMBER),
            (POSTP, OUTSIDE), (UPDP, OUTSIDE), (UPDP, MEMBER), (WBOARD, OUTSIDE), (WBOARD, MEMBER))


def _owe_who(outcomes: Dict[str, dict], why: str) -> None:
    """91-MT group 2: every who-may row of the room stands in the run, NOT MEASURED with the reason where it was not asked."""
    for tool, what in WHO_ROWS:
        ensure_asked(outcomes, (tool,), what, why=why, tier=TIERS.get(tool, "2"))


async def _no_seat(bag: Any, parse: Any, r: Dict[str, Any], *, developer_id: Any = None,
                   did: str = "") -> Optional[bool]:
    """The room's member sheet (GET /chat/conversations/{id}/members, read by its owner) holds no seat of this one; None
    when the sheet could not be read."""
    st, sheet = await _rest(bag, parse, "GET", f"/api/v1/chat/conversations/{r['conv']}/members", r["djwt"])
    members = sheet.get("members") if isinstance(sheet.get("members"), list) else None
    if not (200 <= st < 300) or members is None:
        return None
    return not any(isinstance(m, dict) and ((developer_id is not None and str(m.get("developer_id")) == str(developer_id))
                                            or (did and str(m.get("agent_did") or "") == did)) for m in members)


async def _no_line(rpc: Any, parse: Any, r: Dict[str, Any], ref: str) -> Optional[bool]:
    """The thread, read by the room's owner, holds no line under this client_ref; None when it could not be read."""
    ok, thread, _c = await _call(rpc, parse, "theprotocol_readThread", {"conversation_id": r["conv"], "limit": 50},
                                 r["djwt"])
    msgs = thread.get("messages") if ok and isinstance(thread.get("messages"), list) else None
    return None if msgs is None else all(not isinstance(m, dict) or m.get("client_ref") != ref for m in msgs)


async def _status_of(rpc: Any, parse: Any, r: Dict[str, Any], aid: str) -> str:
    """The request's status as its owner reads it; '' when it cannot be read."""
    ok, status, _c = await _call(rpc, parse, "theprotocol_getChatApprovalStatus", {"approval_id": aid}, r["djwt"])
    a = status.get("approval") if isinstance(status.get("approval"), dict) else status
    return str((a or {}).get("status") or "") if ok else ""


async def _status_is(rpc: Any, parse: Any, r: Dict[str, Any], aid: str, want: str) -> Optional[bool]:
    st = await _status_of(rpc, parse, r, aid)
    return None if not st or not want else st == want


async def _requests(rpc: Any, parse: Any, r: Dict[str, Any]) -> Optional[int]:
    """How many requests the room holds, every status, as its owner reads them."""
    ok, got, _c = await _call(rpc, parse, LISTA, {"conversation_id": r["conv"], "status": "all"}, r["djwt"])
    items = got.get("items") if ok and isinstance(got.get("items"), list) else None
    return None if items is None else len(items)


def _nm(outcomes: Dict[str, dict], why: str, tools: Optional[List[str]] = None) -> None:
    for tool in (tools if tools is not None else list(TIERS) + list(ROWS)):
        unmeasured(outcomes, tool, TIERS.get(tool) or ROWS.get(tool, "3"), why)


def _bug(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    lc()._bugfind(outcomes, tool, TIERS[tool], f"{tool.replace('theprotocol_', '')}: {why}")


def _row(outcomes: Dict[str, dict], name: str, ok: bool, code: Any, t0: float, fail: Optional[str],
         data: Dict[str, Any]) -> None:
    outcomes[name] = lc()._make_outcome(name, ROWS[name], ok, str(code), int((time.time() - t0) * 1000),
                                        None if ok else fail, data, expect_status="success")


async def _call(rpc: Any, parse: Any, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[bool, Dict[str, Any], str]:
    """A setup or read-back call, recorded nowhere."""
    ok, body, code = await rpc(tool, args, jwt=jwt, timeout=60)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok), inner if isinstance(inner, dict) else {}, str(code)


async def _rest(bag: Any, parse: Any, method: str, endpoint: str, as_jwt: str,
                body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    """One REST call sent with `as_jwt`, through the admin bridge's adminRequest; (0, {}) when it cannot be made."""
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return 0, {}
    try:
        _ok, raw, code = await rpc_admin("theprotocol_adminRequest", {"method": method, "endpoint": endpoint,
                                                                      "body": body or {}, "developer_jwt": as_jwt},
                                         jwt=bag.developer_jwt, timeout=60)
    except Exception:                                                  # noqa: BLE001
        return 0, {}
    got = parse(raw) if isinstance(raw, dict) else {}
    got = got if isinstance(got, dict) else {}
    try:
        st = int(got.get("status_code"))
    except (TypeError, ValueError):
        st = int(code) if str(code).isdigit() else 0
    inner = got.get("response") if "response" in got else got
    return st, inner if isinstance(inner, dict) else {}


def multipart(field: str, filename: str, mime: str, data: bytes) -> Tuple[bytes, str]:
    """One file as a multipart/form-data body, and its content type. Pure."""
    boundary = "mcptester" + secrets.token_hex(12)
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode()
    return head + data + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def count_of(answer: Dict[str, Any]) -> Optional[int]:
    """getChatUnreadCount's message count, or None when the answer carries none. Pure."""
    for k in ("messages", "unread", "count"):
        v = answer.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def names_request(answer: Dict[str, Any], aid: str) -> bool:
    items = answer.get("items") if isinstance(answer.get("items"), list) else []
    return any(isinstance(i, dict) and str(i.get("id")) == aid for i in items)


def message_of(answer: Dict[str, Any]) -> Dict[str, Any]:
    m = answer.get("message") if isinstance(answer.get("message"), dict) else answer
    return m if isinstance(m, dict) else {}


MOVED_ON = [{"path": "step step 1", "from": "running", "to": "done"}, {"path": "step step 2", "from": "pending", "to": "running"}]


def _moved_on(hist: Dict[str, Any], did: str) -> Optional[str]:
    """What the card's history gets wrong about the one update that moved its steps on, or None."""
    ups = hist.get("updates") if isinstance(hist.get("updates"), list) else []
    if len(ups) != 1:
        return f"the card's history holds {len(ups)} updates, not the one made"
    u = ups[0] if isinstance(ups[0], dict) else {}
    by = u.get("by") if isinstance(u.get("by"), dict) else {}
    if by.get("ptype") != "agent" or by.get("id") != did:
        return f"the update reads as made by {by.get('ptype')!r} {by.get('id')!r}, not the run's agent"
    got = sorted((c for c in u.get("changes") or [] if isinstance(c, dict)), key=lambda c: str(c.get("path")))
    if got != MOVED_ON:
        return f"the update's changes read {got!r}, not {MOVED_ON!r}"
    return None


def steps_of(*states: str) -> List[Dict[str, str]]:
    return [{"label": f"step {i + 1}", "state": s} for i, s in enumerate(states)]


async def _room(rpc: Any, parse: Any, bag: Any, t: Throwaways, tag: str, outcomes: Dict[str, dict]
                ) -> Optional[Dict[str, Any]]:
    """D, its agent A, the member M and the stranger S, D's organization with A assigned and M joined, its room open for
    D, A and M. None, with every row NOT MEASURED and the reason, when a step of it fails."""
    d = await t.developer("chat-tools-owner")
    if d.get("why"):
        return _nm(outcomes, f"no developer of the run's own: {d.get('why')}")
    a = await t.agent(d)
    if a.get("why"):
        return _nm(outcomes, f"no agent of the run's own: {a.get('why')}")
    m = await t.developer("chat-tools-member")
    s = await t.developer("chat-tools-stranger")
    if m.get("why") or s.get("why"):
        return _nm(outcomes, f"no second and third developer of the run's own: {m.get('why') or s.get('why')}")
    djwt, ajwt, mjwt, sjwt = d["access_token"], a["agent_jwt"], m["access_token"], s["access_token"]
    ok, org, code = await _call(rpc, parse, "theprotocol_createOrganization", {
        "name": f"mcp-fixture-chat-tools-{tag}", "description": "The MCP tester's organization: deleted after its run."}, djwt)
    oid = str(org.get("id")) if ok and org.get("id") else None
    if not oid:
        return _nm(outcomes, f"no organization of the run's own could be made (HTTP {code}: {said(org)})")
    room = {"djwt": djwt, "ajwt": ajwt, "mjwt": mjwt, "sjwt": sjwt, "did": a["did"], "oid": oid, "s": s, "m": m}
    sa = await t.agent(s)                       # 91-MT group 2: an agent outside the room, S's own
    room["sa"] = {"access_token": sa["agent_jwt"], "did": sa.get("did")} if sa.get("agent_jwt") else {
        "why": sa.get("why") or "no agent was made"}
    ok, _x, code = await _call(rpc, parse, "theprotocol_assignAgentToOrg", {"org_id": oid, "agent_did": a["did"]}, djwt)
    if not ok:
        _nm(outcomes, f"the run's agent could not join its organization (HTTP {code})")
        return {**room, "conv": None}
    ok, inv, code = await _call(rpc, parse, "theprotocol_inviteOrganizationMember",
                                {"org_id": oid, "email": m["email"], "role": "member"}, djwt)
    token = str(inv.get("token") or "") if ok else ""
    ok2, _y, code2 = (await _call(rpc, parse, "theprotocol_acceptOrgInvitation", {"token": token}, mjwt)
                      if token else (False, {}, code))
    if not ok2:
        _nm(outcomes, f"the run's member could not join its organization (invite HTTP {code}, accept HTTP {code2})")
        return {**room, "conv": None}
    st, opened = await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", djwt)
    conv = str(opened.get("conversation_id") or "")
    st_a, _o = await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", ajwt)
    st_m, _o = await _rest(bag, parse, "POST", f"/api/v1/chat/org-rooms/{oid}/open", mjwt)
    if not conv or not (200 <= st_a < 300) or not (200 <= st_m < 300):
        _nm(outcomes, f"the organization room did not open for all three (HTTP {st}, {st_a} and {st_m})")
        return {**room, "conv": None}
    return {**room, "conv": conv}


async def _phone_set(rpc: Any, parse: Any, bag: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """(w): the unread count and the read mark, a shared file, a room's requests and the requests waiting on me."""
    conv, djwt, ajwt, mjwt, sjwt = r["conv"], r["djwt"], r["ajwt"], r["mjwt"], r["sjwt"]
    # the unread count follows the room; the read mark brings it back
    ok, before = await step(rpc, parse, UNREAD, "2", {}, djwt, outcomes)
    n0 = count_of(before) if ok else None
    okm, sent, code = await _call(rpc, parse, "theprotocol_sendChatMessage", {
        "agent_jwt": ajwt, "conversation_id": conv, "body": f"MCP tester, a line to read {tag}",
        "client_ref": f"mcp-fixture-unread-{tag}"}, ajwt)
    seq = message_of(sent).get("seq") if okm else None
    if not okm or not isinstance(seq, int):
        unmeasured(outcomes, MARK, "2", f"the run's agent could not write the line to mark read (HTTP {code}: "
                                        f"{said(sent)})")
    else:
        _ok, mid, _c = await _call(rpc, parse, UNREAD, {}, djwt)
        n1 = count_of(mid)
        if ok and n0 is not None and (n1 is None or n1 <= n0):
            _bug(outcomes, UNREAD, f"the count did not grow after a new line in a room of the caller's ({n0} -> {n1})")
        mark_judged = await _phone_who(rpc, parse, bag, r, tag, outcomes, seq)
        okr = False
        if not mark_judged:
            not_reached(outcomes, MARK, OUTSIDE)
        else:
            okr, _m = await step(rpc, parse, MARK, "2", {"conversation_id": conv, "seq": seq}, djwt, outcomes)
        if okr:
            _ok, after, _c = await _call(rpc, parse, UNREAD, {}, djwt)
            n2 = count_of(after)
            if n1 is None or n2 is None or n2 >= n1:
                _bug(outcomes, MARK, f"after the room was marked read to seq {seq} the unread count did not fall "
                                     f"({n1} -> {n2})")
    # a shared file
    http_in = getattr(bag, "http_in_target", None)
    if http_in is None:
        unmeasured(outcomes, ATTACH, "2", "this flow carries no transport into the target (bag.http_in_target): the "
                                          "file is shared through the multipart upload route, which no MCP tool wraps")
    else:
        body, ctype = multipart("file", f"mcp-tester-{tag}.txt", "text/plain", FILE_TEXT.encode())
        hcode, htext = await http_in("POST", f"/api/v1/chat/conversations/{conv}/attachments", body=body,
                                     content_type=ctype, bearer=djwt)
        try:
            up = json.loads(htext or "{}")
        except ValueError:
            up = {}
        att = str(up.get("attachment_id") or "") if isinstance(up, dict) else ""
        if not att:
            unmeasured(outcomes, ATTACH, "2", f"the run's file could not be shared in its room (HTTP {hcode or 'none'})")
        else:
            okf, got = await step(rpc, parse, ATTACH, "2", {"attachment_id": att}, ajwt, outcomes)
            if okf and got.get("text") != FILE_TEXT:
                _bug(outcomes, ATTACH, f"a member read the shared text file back as {str(got.get('text'))[:80]!r}, not "
                                       f"the text shared")
            await refusal_step(rpc, parse, ATTACH, "2", {"attachment_id": att}, sjwt, outcomes,
                               "a file in a room the caller is not in", codes=(403,),
                               text="not a participant in this conversation")
    # a room's requests, and the requests waiting on me
    ok, asked, code = await _call(rpc, parse, "theprotocol_requestChatApproval", {
        "agent_jwt": ajwt, "conversation_id": conv, "title": f"MCP tester request {tag}",
        "client_ref": f"mcp-fixture-tools-{tag}", "reason": "The MCP tester asks, to read the lists.",
        "expires_in_seconds": 600}, ajwt)
    a1 = asked.get("approval") if isinstance(asked.get("approval"), dict) else asked
    aid = str((a1 or {}).get("id") or "") if ok else ""
    if not aid:
        return _nm(outcomes, f"no approval request of the run's own to list (requestChatApproval HTTP {code}: "
                             f"{said(asked)})", [LISTA, WAITING, MEMBER_LIST_ROW, MEMBER_WAIT_ROW])
    r["aid"] = aid
    await _requests_who(rpc, parse, r, tag, outcomes)
    okl, mine = await step(rpc, parse, LISTA, "2", {"conversation_id": conv, "status": "pending"}, djwt, outcomes)
    if okl and not (names_request(mine, aid) and mine.get("can_decide") is True):
        _bug(outcomes, LISTA, f"the owner's list of the room's requests names {aid}: {names_request(mine, aid)}, "
                              f"can_decide: {mine.get('can_decide')!r} (want both true)")
    t0 = time.time()
    okm, theirs, code = await _call(rpc, parse, LISTA, {"conversation_id": conv, "status": "pending"}, mjwt)
    ok_m = okm and names_request(theirs, aid) and theirs.get("can_decide") is False
    _row(outcomes, MEMBER_LIST_ROW, ok_m, code, t0,
         f"a member's list of the room's requests (HTTP {code}) names {aid}: {names_request(theirs, aid)}, can_decide: "
         f"{theirs.get('can_decide')!r} (want named, false)", {"named": names_request(theirs, aid)})
    okw, waiting = await step(rpc, parse, WAITING, "3", {}, djwt, outcomes)
    if okw and not names_request(waiting, aid):
        _bug(outcomes, WAITING, f"the owner's waiting list does not name the room's pending request {aid}")
    t0 = time.time()
    okm, theirs, code = await _call(rpc, parse, WAITING, {}, mjwt)
    ok_w = okm and not names_request(theirs, aid)
    _row(outcomes, MEMBER_WAIT_ROW, ok_w, code, t0,
         f"a member who is not a decider (HTTP {code}) " + ("waits on the room's request" if okm else "was refused: "
                                                            + said(theirs)), {"named": names_request(theirs, aid)})
    await refusal_step(rpc, parse, WAITING, "3", {}, ajwt, outcomes, "an agent's own token",
                       text=("agents never decide approvals", "requires developer authentication"))
    await _enum_in_room(rpc, parse, r, tag, outcomes)


async def _phone_who(rpc: Any, parse: Any, bag: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict],
                     seq: int) -> bool:
    """91-MT group 2: S, outside the room, marks it read to the agent's line and writes a line in it: refused with the
    room's words; the member sheet holds no seat of S, and the thread no line of it. Returns whether the owner's own mark
    is still judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    s, conv = r["s"], r["conv"]

    async def unseated() -> Optional[bool]:
        return await _no_seat(bag, parse, r, developer_id=s.get("developer_id"))
    judged = await by_another(rpc, parse, outcomes, MARK, {"conversation_id": conv, "seq": seq}, s, MAY_NOT, NOT_IN_ORG,
                              unseated, tier="2", what=OUTSIDE)
    ref = f"mcp-fixture-outside-line-{tag}"

    async def no_line() -> Optional[bool]:
        return await _no_line(rpc, parse, r, ref)
    await by_another(rpc, parse, outcomes, SEND, {"conversation_id": conv, "body": "The MCP tester, from outside the room.",
                                                  "client_ref": ref}, s, MAY_NOT, NOT_IN_ORG, no_line, tier="2",
                     what=OUTSIDE)
    return judged


async def _requests_who(rpc: Any, parse: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """91-MT group 2: an agent outside the room (S's) asks an approval in it: refused, and the room holds as many requests as
    before; S and the plain member M decide the agent's pending request: refused (only the owner or a named approver
    decides), and it reads pending."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    conv, aid, sa = r["conv"], str(r.get("aid") or ""), r.get("sa") or {}
    before = await _requests(rpc, parse, r)

    async def as_many() -> Optional[bool]:
        now = await _requests(rpc, parse, r)
        return None if before is None or now is None else now == before
    await by_another(rpc, parse, outcomes, REQUEST, {
        "agent_jwt": sa.get("access_token") or "", "conversation_id": conv, "title": f"MCP tester: not mine to ask {tag}",
        "client_ref": f"mcp-fixture-outside-ask-{tag}", "reason": "The MCP tester asks from outside the room, to be refused.",
        "expires_in_seconds": 600}, sa, MAY_NOT, NOT_IN_ORG, as_many, tier="2", what=OUTSIDE_AGENT)

    for other, what in ((r["s"], OUTSIDE), (r["m"], MEMBER)):
        # each read against the state right before its own call, so one door that let the wrong one through turns only its
        # own row red
        was = await _status_of(rpc, parse, r, aid)      # '' (unread) leaves the row unmeasured

        async def as_it_was(was: str = was) -> Optional[bool]:
            return await _status_is(rpc, parse, r, aid, was)
        await by_another(rpc, parse, outcomes, DECIDE, {"conversation_id": conv, "decision": "approve", "approval_ids": [aid],
                                                        "note": "the MCP tester: not this person's to decide"},
                         other, MAY_NOT, NOT_DECIDER, as_it_was, tier="3", what=what)


def _status_vocabulary() -> List[str]:
    """listChatApprovals' advertised status values, from the tool's own schema (STATUS_WANT when it cannot be read)."""
    try:
        from agentvault_registry.mcp import server as S
        t = next((x for x in S.ALL_TOOL_SCHEMAS if (x or {}).get("name") == LISTA), None)
        props = ((t or {}).get("inputSchema") or {}).get("properties") or {}
        return [str(v) for v in (props.get("status") or {}).get("enum") or []] or list(STATUS_WANT)
    except Exception:                                                  # noqa: BLE001 - the schema unreadable here
        return list(STATUS_WANT)


async def _enum_in_room(rpc: Any, parse: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """listChatApprovals' status filter in the run's own room: r["aid"] pending, a second request decided at once (deny
    never asks a phone). pending names the pending one alone, decided the decided one alone, all both, and no status the
    pending one (the documented default). Written under the sweep's own row name, marked measured_in."""
    conv, djwt, ajwt, aid = r["conv"], r["djwt"], r["ajwt"], str(r.get("aid") or "")
    if not aid:
        return                       # the list rows said why: the sweep's own row stands
    t0 = time.time()

    def row(ok: bool, why: Optional[str], seen: Dict[str, Any], skip: Optional[str] = None) -> None:
        out = lc()._make_outcome(ENUM_ROW, "enum", ok, "0", int((time.time() - t0) * 1000), None if ok else why, {},
                                 expect_status="any", skip_reason=skip)
        out["result_excerpt"] = seen
        out["measured_in"] = "earn_chat_tools_v0652: an organization room of the run's own"
        outcomes[ENUM_ROW] = out

    vocab = _status_vocabulary()
    ok, asked, code = await _call(rpc, parse, "theprotocol_requestChatApproval", {
        "agent_jwt": ajwt, "conversation_id": conv, "title": f"MCP tester request {tag} (decided at once)",
        "client_ref": f"mcp-fixture-enum-{tag}", "reason": "The MCP tester asks, to read the status filter.",
        "expires_in_seconds": 600}, ajwt)
    a1 = asked.get("approval") if isinstance(asked.get("approval"), dict) else asked
    a2 = str((a1 or {}).get("id") or "") if ok else ""
    if not a2:
        return row(False, None, {}, skip=f"NOT MEASURED: no second request of the run's own (requestChatApproval HTTP "
                                         f"{code}: {said(asked)})")
    okd, decided, coded = await _call(rpc, parse, "theprotocol_decideChatApproval", {
        "conversation_id": conv, "decision": "deny", "approval_ids": [a2],
        "note": "the MCP tester's own request, decided at once to read the status filter"}, djwt)
    if not okd:
        return row(False, None, {}, skip=f"NOT MEASURED: the second request could not be decided (HTTP {coded}: "
                                         f"{said(decided)})")
    want = {"pending": [aid], "decided": [a2], "all": sorted([aid, a2]), "(none)": [aid]}
    seen: Dict[str, Any] = {"pending request": aid, "decided request": a2}
    bad: List[str] = []
    for v in ("pending", "decided", "all", None):
        key = v or "(none)"
        okv, ans, codev = await _call(rpc, parse, LISTA, {"conversation_id": conv, **({"status": v} if v else {})}, djwt)
        if not okv:
            seen[key] = f"HTTP {codev}"
            bad.append(f"{key}: refused (HTTP {codev}: {said(ans)})")
            continue
        items = ans.get("items") if isinstance(ans.get("items"), list) else []
        ids = sorted({str(i.get("id")) for i in items if isinstance(i, dict)} & {aid, a2})
        seen[key] = ids
        if ids != sorted(want[key]):
            bad.append(f"{key}: {ids or 'none'} (want {sorted(want[key])})")
    unknown = sorted(set(vocab) - set(STATUS_WANT))
    if unknown:
        bad.append(f"the tool advertises {', '.join(unknown)}, which this check does not know: add its expectation")
    row(not bad, ("BUG-FIND: enum: listChatApprovals' status filter does not name the room's requests as its vocabulary "
                  "says: " + "; ".join(bad)) if bad else None, seen)


async def _progress(rpc: Any, parse: Any, bag: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """(aa): a progress card posted, read in its table, posted again under its client_ref, refused to a developer
    outside the room; moved on, its history read, refused to a non-author and once closed."""
    conv, djwt, ajwt = r["conv"], r["djwt"], r["ajwt"]
    title = f"MCP tester progress {tag}"
    post = {"agent_jwt": ajwt, "conversation_id": conv, "title": title, "state": "running",
            "steps": steps_of("running", "pending"), "client_ref": f"mcp-fixture-progress-{tag}"}
    okp, posted = await step(rpc, parse, POSTP, "2", post, ajwt, outcomes)
    mid = str(message_of(posted).get("id") or "") if okp else ""
    if not mid:
        return _nm(outcomes, f"no progress card of the run's own (postChatProgress: {said(posted)})", [UPDP, HIST])
    # 89-MT13: the card in its table: in this room, a progress card with the title asked, from the run's agent
    await lc()._read_back(
        bag, outcomes, POSTP, "SELECT json_build_object('room', conversation_id::text, 'kind', kind, 'type', card->>'type', "
        "'title', card->'data'->>'title', 'ptype', sender_ptype, 'sender', sender_id)::text FROM chat_messages WHERE id = :id",
        {"id": mid}, {"room": conv, "kind": "card", "type": "progress", "title": title, "ptype": "agent",
                      "sender": r["did"]}, "card")
    # the same client_ref a second time names the same card
    oka, again, codea = await _call(rpc, parse, POSTP, post, ajwt)
    if not oka:
        _bug(outcomes, POSTP, f"the same client_ref a second time was refused (HTTP {codea})")
    elif str(message_of(again).get("id") or "") != mid:
        _bug(outcomes, POSTP, "the same client_ref a second time named another card")
    await _post_who(rpc, parse, r, post, tag, outcomes)
    base = {"agent_jwt": ajwt, "conversation_id": conv, "message_id": mid, "title": title}
    oku, upd = await step(rpc, parse, UPDP, "2", {**base, "state": "running", "steps": steps_of("done", "running")},
                          ajwt, outcomes)
    if oku and upd.get("changed") is not True:
        _bug(outcomes, UPDP, f"moving a step on answered changed: {upd.get('changed')!r}")
    okh, hist = await step(rpc, parse, HIST, "2", {"conversation_id": conv, "message_id": mid}, djwt, outcomes)
    updates = hist.get("updates") if isinstance(hist.get("updates"), list) else []
    if okh and oku and (len(updates) < 1 or int(hist.get("card_rev") or 0) < 1):
        _bug(outcomes, HIST, f"after one update the card's history holds {len(updates)} update(s) at revision "
                             f"{hist.get('card_rev')!r}")
    if oku:
        # 90-MX: the update is what the card's history keeps: one update, by the run's agent, moving step 1 to done and step 2
        # to running (services/chat_live_cards.card_changes names a progress step by its label)
        await step(rpc, parse, HIST, "2", {"conversation_id": conv, "message_id": mid}, djwt, outcomes,
                   verify_against=UPDP, verify_against_check=lambda h: _moved_on(h, r["did"]))
    await _progress_who(rpc, parse, r, base, outcomes)
    await refusal_step(rpc, parse, UPDP, "2", {**base, "agent_jwt": "", "state": "running",
                                                "steps": steps_of("done", "done")}, djwt,
                       outcomes, "a card someone else posted", codes=(403,),
                       text="only whoever posted this card updates it")
    okc, _c, code = await _call(rpc, parse, UPDP, {**base, "state": "passed", "steps": steps_of("done", "done")}, ajwt)
    if not okc:
        unmeasured(outcomes, f"refusal: {UPDP.replace('theprotocol_', '')} a closed card", "2",
                   f"the run's card could not be closed with its verdict (HTTP {code})")
    else:
        await refusal_step(rpc, parse, UPDP, "2", {**base, "state": "running", "steps": steps_of("done", "running")},
                           ajwt, outcomes, "a closed card", codes=(409,), text="this card is closed")


async def _post_who(rpc: Any, parse: Any, r: Dict[str, Any], post: Dict[str, Any], tag: str,
                    outcomes: Dict[str, dict]) -> None:
    """91-MT group 2: S, outside the room, posts a progress card in it: refused with the room's words, and the thread holds
    no line under its client_ref."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    ref = f"mcp-fixture-progress-out-{tag}"

    async def no_card() -> Optional[bool]:
        return await _no_line(rpc, parse, r, ref)
    await by_another(rpc, parse, outcomes, POSTP, {**post, "agent_jwt": "", "client_ref": ref}, r["s"], MAY_NOT, NOT_IN_ORG,
                     no_card, tier="2", what=OUTSIDE)


async def _progress_who(rpc: Any, parse: Any, r: Dict[str, Any], base: Dict[str, Any], outcomes: Dict[str, dict]) -> None:
    """91-MT group 2: S, outside the room, and the plain member M update the agent's card: refused (the room's words, then
    the card's: only its author updates it), and the card's history reads the revision and the updates it had."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    ask = {"conversation_id": r["conv"], "message_id": base["message_id"]}

    async def card() -> Optional[Tuple[int, int]]:
        ok, hist, _c = await _call(rpc, parse, HIST, ask, r["djwt"])
        updates = hist.get("updates") if ok and isinstance(hist.get("updates"), list) else None
        return None if updates is None else (int(hist.get("card_rev") or 0), len(updates))
    for other, what, words in ((r["s"], OUTSIDE, NOT_IN_ORG), (r["m"], MEMBER, NOT_AUTHOR)):
        before = await card()                   # each against the card right before its own call

        async def as_it_was(before: Optional[Tuple[int, int]] = before) -> Optional[bool]:
            now = await card()
            return None if before is None or now is None else now == before
        await by_another(rpc, parse, outcomes, UPDP, {**base, "agent_jwt": "", "state": "running",
                                                      "steps": steps_of("done", "done")},
                         other, MAY_NOT, words, as_it_was, tier="2", what=what)


async def _board(rpc: Any, parse: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """(ac): the board read, written against its revision, refused stale; then (91-MT group 2) a person outside the room and
    a member the owner did not name write it: refused, and it reads as before."""
    conv, djwt, mjwt = r["conv"], r["djwt"], r["mjwt"]
    okb, board = await step(rpc, parse, BOARD, "2", {"conversation_id": conv}, djwt, outcomes)
    rev0 = board.get("rev") if okb else None
    if okb and board.get("can_edit") is not True:
        _bug(outcomes, BOARD, f"the room's owner reads can_edit {board.get('can_edit')!r}")
    t0 = time.time()
    okm, theirs, code = await _call(rpc, parse, BOARD, {"conversation_id": conv}, mjwt)
    _row(outcomes, MEMBER_BOARD_ROW, okm and theirs.get("can_edit") is False, code, t0,
         f"a member the owner did not name (HTTP {code}) reads can_edit {theirs.get('can_edit')!r}",
         {"can_edit": theirs.get("can_edit")})
    if not isinstance(rev0, int):
        return _nm(outcomes, f"the board answered no revision to write against ({said(board)})", [WBOARD])
    text = f"MCP tester board {tag}: one line the next read must show"
    okw, wrote = await step(rpc, parse, WBOARD, "2", {"conversation_id": conv, "text": text, "base_rev": rev0}, djwt,
                            outcomes)
    if okw:
        _ok, now, _c = await _call(rpc, parse, BOARD, {"conversation_id": conv}, djwt)
        if now.get("text") != text or now.get("rev") != rev0 + 1:
            _bug(outcomes, WBOARD, f"after the write the board reads revision {now.get('rev')!r} with "
                                   f"{str(now.get('text'))[:60]!r}, not revision {rev0 + 1} with the text written")
    await refusal_step(rpc, parse, WBOARD, "2", {"conversation_id": conv, "text": "a stale write", "base_rev": rev0},
                       djwt, outcomes, "a write against a revision already replaced", codes=(409,),
                       text="the board changed since you read it")
    if okw:
        _ok, now, _c = await _call(rpc, parse, BOARD, {"conversation_id": conv}, djwt)
        if now.get("text") != text:
            _bug(outcomes, WBOARD, f"a stale write was refused but the board now reads {str(now.get('text'))[:60]!r}")
    # 91-MT group 2: S, outside the room, and the plain member M, whom the owner did not name, write the board: refused (the
    # room's words, then the board's), and the owner reads its text at its revision
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)

    async def board_now() -> Optional[Tuple[Any, Any]]:
        okn, now, _c = await _call(rpc, parse, BOARD, {"conversation_id": conv}, djwt)
        return (now.get("text"), now.get("rev")) if okn and "rev" in now else None
    for other, what, words in ((r["s"], OUTSIDE, NOT_IN_ORG), (r["m"], MEMBER, NOT_KEEPER)):
        held = await board_now()                # each against the board right before its own call

        async def kept(held: Optional[Tuple[Any, Any]] = held) -> Optional[bool]:
            now = await board_now()
            return None if held is None or now is None else now == held
        await by_another(rpc, parse, outcomes, WBOARD, {"conversation_id": conv, "text": "not mine to write",
                                                        "base_rev": held[1] if held else rev0},
                         other, MAY_NOT, words, kept, tier="2", what=what)


async def _sent_with(rpc: Any, parse: Any, bag: Any, r: Dict[str, Any], tag: str, outcomes: Dict[str, dict]) -> None:
    """V0653's (w) (V0654 (at), item 16): D makes a developer key of its own; D signed in, the key and A each post one
    line in the room; read back, each says how it was sent. Then A asks an approval and the key tries to decide it:
    403 with the rule's sentence, and the request stays pending. The key is never written into a row, nor said: a
    refused creation names only its HTTP status."""
    conv, djwt, ajwt = r["conv"], r["djwt"], r["ajwt"]
    keyed = [SENT_WITH_ROW, KEY_UNDECIDED_ROW, refusal_row(DECIDE, KEY_DECIDE_WHAT)]
    okk, made, code = await _call(rpc, parse, "theprotocol_createApiKey", {"key_name": f"mcp-fixture-sentwith-{tag}"}, djwt)
    info = made.get("api_key_info") if isinstance(made.get("api_key_info"), dict) else {}
    if info.get("id") is not None:
        r["key_id"] = info.get("id")                                   # revoked after the run (the lifecycle's finally)
    key = str(made.get("plain_api_key") or "") if okk else ""
    if not key:
        return _nm(outcomes, f"no developer key of the run's own (createApiKey HTTP {code})", keyed)
    refs = {k: f"mcp-fixture-sentwith-{k}-{tag}" for k in SENT_WITH_WANT}
    t0 = time.time()
    refused: Dict[str, str] = {}
    for kind, bearer, extra in (("session", djwt, {}), ("api_key", key, {}), ("agent", ajwt, {"agent_jwt": ajwt})):
        ok, ans, c = await _call(rpc, parse, "theprotocol_sendChatMessage", {
            **extra, "conversation_id": conv, "body": f"MCP tester: a line sent as {kind} ({tag})",
            "client_ref": refs[kind]}, bearer)
        if not ok:
            refused[LINES[kind]] = f"HTTP {c}: {said(ans)}"
    okr, thread, c = await _call(rpc, parse, "theprotocol_readThread", {"conversation_id": conv, "limit": 50}, djwt)
    msgs = thread.get("messages") if isinstance(thread.get("messages"), list) else []
    seen = {m.get("client_ref"): m.get("sent_with", "(no sent_with)") for m in msgs if isinstance(m, dict)}
    got = {LINES[k]: seen.get(refs[k], "(no such line)") for k in SENT_WITH_WANT}
    _row(outcomes, SENT_WITH_ROW, not refused and okr and got == SENT_WITH_READ, c, t0,
         f"how each line was sent, read back: {got} (want {SENT_WITH_READ})"
         + (f"; refused: {refused}" if refused else "") + ("" if okr else f"; readThread HTTP {c}: {said(thread)}"),
         {"sent_with": got})
    ok, asked, c = await _call(rpc, parse, "theprotocol_requestChatApproval", {
        "agent_jwt": ajwt, "conversation_id": conv, "title": f"MCP tester: a developer key must not decide this ({tag})",
        "client_ref": f"mcp-fixture-keydecide-{tag}", "reason": "The MCP tester asks, for a developer key to be refused.",
        "expires_in_seconds": 600}, ajwt)
    a1 = asked.get("approval") if isinstance(asked.get("approval"), dict) else asked
    aid = str((a1 or {}).get("id") or "") if ok else ""
    if not aid:
        return _nm(outcomes, f"no approval request of the run's own for the key to try (requestChatApproval HTTP {c}: "
                             f"{said(asked)})", keyed[1:])
    r["key_aid"] = aid
    await refusal_step(rpc, parse, DECIDE, "3", {"conversation_id": conv, "decision": "approve", "approval_ids": [aid],
                                                 "note": "the MCP tester's developer key must not decide this"},
                       key, outcomes, KEY_DECIDE_WHAT, codes=(403,), text="an API key cannot decide it")
    t0 = time.time()
    oks, status, c = await _call(rpc, parse, "theprotocol_getChatApprovalStatus", {"approval_id": aid}, djwt)
    a2 = status.get("approval") if isinstance(status.get("approval"), dict) else status
    st = str((a2 or {}).get("status") or "") if oks else ""
    _row(outcomes, KEY_UNDECIDED_ROW, st == "pending", c, t0,
         f"after a developer key tried to approve it the request reads {st or 'nothing'} (HTTP {c}; want pending)",
         {"status": st})


async def lifecycle_earn_chat_tools(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The ten V0652 chat tools in an organization room of the run's own (the module docstring)."""
    if not ephemeral_target():
        _owe_who(outcomes, NOT_EPHEMERAL)
        return _nm(outcomes, NOT_EPHEMERAL)
    if getattr(bag, "rpc_admin", None) is None:
        why = "this flow carries no admin bridge (bag.rpc_admin): the organization room opens through a route no MCP tool wraps"
        _owe_who(outcomes, why)
        return _nm(outcomes, why)
    tag = f"{int(time.time())}-{secrets.token_hex(2)}"
    t = Throwaways(rpc, parse, bag, "chat-tools")
    r: Optional[Dict[str, Any]] = None
    try:
        r = await _room(rpc, parse, bag, t, tag, outcomes)
        if not r or not r.get("conv"):
            return None
        for part in (_phone_set(rpc, parse, bag, r, tag, outcomes), _progress(rpc, parse, bag, r, tag, outcomes),
                     _board(rpc, parse, r, tag, outcomes), _sent_with(rpc, parse, bag, r, tag, outcomes)):
            try:
                await part
            except Exception as e:                                     # noqa: BLE001 - one part's crash, named
                lc()._bugfind(outcomes, f"chat: the V0652 tools' lifecycle part {getattr(part, '__name__', '?')}", "2",
                              f"{type(e).__name__}: {str(e)[:200]}")
    finally:
        for k in ("aid", "key_aid"):
            if r and r.get(k):
                await _call(rpc, parse, "theprotocol_decideChatApproval",
                            {"conversation_id": r["conv"], "decision": "deny", "approval_ids": [r[k]],
                             "note": "the MCP tester's own request, closed after its run"}, r["djwt"])
        if r and r.get("key_id") is not None:
            await _call(rpc, parse, "theprotocol_revokeApiKey", {"key_id": r["key_id"]}, r["djwt"])
        if r and r.get("oid"):
            await _call(rpc, parse, "theprotocol_deleteOrganization", {"org_id": r["oid"]}, r["djwt"])
        _owe_who(outcomes, "the room's flow ended before it asked (an earlier step failed: its row says which)")
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_chat_tools_v0652", "makes": True, "runner": lifecycle_earn_chat_tools, "needs": ("target_db",)},
]
