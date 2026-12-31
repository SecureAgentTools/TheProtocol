"""§MCPTEST30 (V0652, tester batch 4, agentvault2-d3, Guild order gwo_39e726e914785352bfdc9557): earn_chat_tools_v0652,
the ten chat tools V0652 adds ((w) the phone set, (aa) the progress card, (ac) the room's status board), earned on an
organization room of the run's own, only where the target is torn down after its run (MCP_TESTER_EPHEMERAL_TARGET).

Offline: a scripted world answers as the V0652 routes do (an organization, an invited member, its room opened by the
owner, the agent and the member, unread counts per principal, a read mark, a shared file served to participants only,
approval requests listed per room and waiting per decider, a progress card its author keeps current until its verdict
closes it, a board written against its revision by the owner or a named member). Each defect a rule guards is planted
once and must turn its own row red. RED on V0651 (the module and its rows do not exist).
"""
from __future__ import annotations

import asyncio
import itertools
import json
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.contracts import earned_admin_dev
from agentvault_registry.api_tests.contracts import earned_ad_chat_tools as C

DEV, MEMBER, STRANGER, AGENT = "dev-jwt", "member-jwt", "stranger-jwt", "agent-jwt"
STRANGER_AGENT, STRANGER_DID = "stranger-agent-jwt", "did:theprotocol:sandbox-a:outside-agent"   # 91-MT group 2
KEY = "avreg_" + "offline-test-key-of-the-run"     # V0654 (at) item 16: D's developer key (a fake, never a real one)
SENT_WITH = {DEV: "session", KEY: "api_key", AGENT: "agent"}
DID = "did:theprotocol:sandbox-a:tools-agent"
ROOM = "conv-org-room-7"


def _body(obj: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}],
                                                   "structuredContent": obj}}


def _parse(b: Dict[str, Any]) -> Any:
    try:
        return json.loads(b["result"]["content"][0]["text"])
    except Exception:                                                  # noqa: BLE001
        return {}


def _no(status: str, error: str):
    return False, _body({"error": error}), status


class _World:
    def __init__(self, **defects: bool):
        self.d = defects
        self.calls: List[Tuple[str, Dict[str, Any], str]] = []
        self.opened: List[str] = []
        self.org_deleted = False
        self.unread = {DEV: 0, MEMBER: 0}
        self.seq = itertools.count(1)
        self.files: Dict[str, str] = {}
        self.approvals: Dict[str, str] = {}
        self.card: Optional[Dict[str, Any]] = None
        self.board = {"text": "", "rev": 0}
        self.member_joined = False
        self.lines: Dict[str, str] = {}            # V0654 (at) item 16: client_ref -> how the line was sent
        self.key_made = self.key_revoked = False
        self.stranger_seated = False               # 91-MT group 2: whether a stranger's call seated it

    def gate(self, kind: str, who: str, tool: str, words: str, do) -> Optional[Tuple[bool, Dict[str, Any], str]]:
        """91-MT group 2: the door for one who may not ("outside" or "member"): its refusal with the route's words, or None
        where a planted lie lets the call through (after doing it). `<kind>_<who>_<lie>` names one way of being wrong."""
        lie = f"{kind}_{who}_"
        if self.d.get(lie + "lets_through"):
            do()
            return None
        if self.d.get(lie + "refused_but_done"):
            do()
        if self.d.get(lie + "other_words"):
            return _no("403", f"{tool} returned HTTP 403: this registry is busy, try again later")
        return _no("403", f"{tool} returned HTTP 403: {words}")

    def seat_stranger(self) -> None:
        self.stranger_seated = True

    def who(self, args: Dict[str, Any], jwt: str) -> str:
        return args.get("agent_jwt") or jwt

    async def target_db(self, sql: str, params: Dict[str, Any], write: bool = False):
        """89-MT13: the card's own row, as chat_messages holds it."""
        assert "FROM chat_messages" in sql and not write
        c = self.card
        if not c or params.get("id") != c["id"]:
            return None, None
        title = "another title" if self.d.get("card_retitled") else c["title"]
        return json.dumps({"room": ROOM, "kind": "card", "type": "progress", "title": title, "ptype": "agent",
                           "sender": DID}), None

    async def public(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, dict(args), jwt))
        me = self.who(args, jwt)
        if tool == "theprotocol_createOrganization":
            return True, _body({"id": "org-7", "name": args["name"]}), "200"
        if tool == "theprotocol_assignAgentToOrg":
            assert args == {"org_id": "org-7", "agent_did": DID} and jwt == DEV
            return True, _body({"ok": True}), "200"
        if tool == "theprotocol_inviteOrganizationMember":
            assert jwt == DEV and args["role"] == "member"
            return True, _body({"token": "inv-token-1", "expires_at": "2026-11-08T00:00:00Z"}), "200"
        if tool == "theprotocol_acceptOrgInvitation":
            assert jwt == MEMBER and args == {"token": "inv-token-1"}
            self.member_joined = True
            return True, _body({"ok": True}), "200"
        if tool == "theprotocol_deleteOrganization":
            self.org_deleted = True
            return True, _body({"deleted": True}), "200"
        if tool == "theprotocol_sendChatMessage" and me == STRANGER:
            def said_it():
                self.lines[args["client_ref"]] = "session"
            return self.gate("send", "outside", tool, C.NOT_IN_ORG, said_it) or (
                True, _body({"message": {"id": "m-outside", "seq": next(self.seq)}}), "201")
        if tool == "theprotocol_sendChatMessage":
            assert me in (AGENT, DEV, KEY) and args["conversation_id"] == ROOM and "kind" not in args
            if me == KEY and not self.key_made:
                return _no("401", "sendChatMessage returned HTTP 401: Could not validate credentials")
            how = SENT_WITH[me]
            if self.d.get("key_line_as_session") and me == KEY:
                how = "session"
            self.lines[args.get("client_ref") or f"line-{len(self.lines)}"] = how
            if not self.d.get("unread_stuck"):
                self.unread[DEV] += 1
                self.unread[MEMBER] += 1
            return True, _body({"message": {"id": "m-line", "seq": next(self.seq)}, "my_state": "active"}), "201"
        if tool == C.UNREAD:
            return True, _body({"messages": self.unread.get(me, 0), "threads": 1}), "200"
        if tool == C.MARK and me == STRANGER:
            return self.gate("mark", "outside", tool, C.NOT_IN_ORG, self.seat_stranger) or (
                True, _body({"conversation_id": ROOM, "read_seq": args["seq"]}), "200")
        if tool == C.MARK:
            assert me == DEV and args["conversation_id"] == ROOM
            if not self.d.get("mark_ignored"):
                self.unread[DEV] = 0
            return True, _body({"conversation_id": ROOM, "read_seq": args["seq"]}), "200"
        if tool == C.ATTACH:
            text = self.files.get(args["attachment_id"])
            if text is None:
                return _no("404", "getChatAttachment returned HTTP 404: no such attachment")
            if me == STRANGER and not self.d.get("file_leaks"):
                return _no("403", "getChatAttachment returned HTTP 403: not a participant in this conversation")
            if self.d.get("file_mangled"):
                text = text.upper()
            return True, _body({"attachment_id": args["attachment_id"], "name": "f.txt", "bytes": len(text),
                                "text": text, "truncated": False}), "200"
        if tool == "theprotocol_requestChatApproval" and me == STRANGER_AGENT:
            def asked():
                self.approvals[f"apr_out_{len(self.approvals) + 1}"] = "pending"
            return self.gate("request", "outside", tool, C.NOT_IN_ORG, asked) or (
                True, _body({"approval": {"id": "apr_out", "status": "pending"}}), "201")
        if tool == "theprotocol_requestChatApproval":
            assert me == AGENT
            aid = f"apr_{len(self.approvals) + 1}"
            self.approvals[aid] = "pending"
            return True, _body({"approval": {"id": aid, "status": "pending"}, "duplicate": False}), "201"
        if tool == C.LISTA:
            # the route's vocabulary: pending (the default), decided (anything not pending), all
            st = args.get("status") or ("all" if self.d.get("default_all") else "pending")
            if self.d.get("status_dropped"):
                st = "all"
            items = [{"id": a, "status": s} for a, s in self.approvals.items()
                     if st == "all" or (s == "pending") == (st == "pending")]
            can = me == DEV or (me == MEMBER and bool(self.d.get("member_decides")))
            return True, _body({"conversation_id": ROOM, "items": items, "can_decide": can}), "200"
        if tool == C.WAITING:
            if me == AGENT and not self.d.get("agent_waits"):
                return False, _body({"error": "This tool requires developer authentication."}), "401"
            mine = me == DEV or (me == MEMBER and self.d.get("member_waits"))
            items = [{"id": a} for a, s in self.approvals.items() if s == "pending"] if mine else []
            return True, _body({"items": items, "count": len(items)}), "200"
        if tool == "theprotocol_decideChatApproval":
            if jwt == KEY:                         # V0653 (w): a key never decides, whatever its scopes
                if self.d.get("key_refused_other_words"):        # 91-MT group 6: refused, but not for the key
                    return _no("403", "decideChatApproval returned HTTP 403: only the person the approval is addressed "
                                      "to decides it")
                if self.d.get("key_refused_but_decided"):        # 91-MT group 6: the door's words, and decided anyway
                    for a in args["approval_ids"]:
                        self.approvals[a] = "approved"
                if not self.d.get("key_decides"):
                    return _no("403", "decideChatApproval returned HTTP 403: an approval is decided in the console or in "
                                      "Pocket, signed in; an API key cannot decide it")
                for a in args["approval_ids"]:
                    self.approvals[a] = "approved"
                return True, _body({"decided": args["approval_ids"]}), "200"
            if jwt in (STRANGER, MEMBER):           # 91-MT group 2: only the owner or a named approver decides
                def decided():
                    for a in args["approval_ids"]:
                        self.approvals[a] = "approved"
                return self.gate("decide", "outside" if jwt == STRANGER else "member", tool, C.NOT_DECIDER, decided) or (
                    True, _body({"decided": args["approval_ids"]}), "200")
            assert jwt == DEV and args["decision"] == "deny"
            for a in args["approval_ids"]:
                self.approvals[a] = "denied"
            return True, _body({"decided": args["approval_ids"]}), "200"
        if tool == "theprotocol_createApiKey":
            assert jwt == DEV and args["key_name"].startswith("mcp-fixture-sentwith-")
            self.key_made = True
            return True, _body({"plain_api_key": KEY, "api_key_info": {"id": 41, "key_name": args["key_name"]}}), "200"
        if tool == "theprotocol_revokeApiKey":
            assert jwt == DEV and args == {"key_id": 41}
            self.key_revoked = True
            return True, _body({"revoked": True}), "200"
        if tool == "theprotocol_readThread":
            assert jwt == DEV and args["conversation_id"] == ROOM
            msgs = [{"client_ref": ref, **({} if self.d.get("sent_with_missing") else {"sent_with": how})}
                    for ref, how in self.lines.items()]
            return True, _body({"conversation_id": ROOM, "messages": msgs}), "200"
        if tool == "theprotocol_getChatApprovalStatus":
            assert jwt == DEV
            return True, _body({"approval": {"id": args["approval_id"],
                                             "status": self.approvals.get(args["approval_id"])}}), "200"
        if tool == C.POSTP:
            # 89-MT13: a developer outside the room is refused; the same client_ref names the card it made
            if me == STRANGER:                      # 91-MT group 2: the room's words; stranger_posts lets it through
                def posted():
                    self.lines[args["client_ref"]] = "session"
                if self.d.get("stranger_posts"):
                    self.d["post_outside_lets_through"] = True
                return self.gate("post", "outside", tool, C.NOT_IN_ORG, posted) or (
                    True, _body({"message": {"id": "m-card-out", "seq": next(self.seq)}}), "201")
            assert me == AGENT and args["state"] == "running" and len(args["steps"]) == 2
            if self.card and self.card.get("ref") == args.get("client_ref"):
                again = "m-card-2" if self.d.get("ref_ignored") else self.card["id"]
                return True, _body({"message": {"id": again, "seq": next(self.seq)}, "my_state": "active"}), "201"
            self.card = {"id": "m-card", "author": me, "state": "running", "rev": 0, "updates": [],
                         "ref": args.get("client_ref"), "title": args["title"], "steps": list(args["steps"])}
            return True, _body({"message": {"id": "m-card", "seq": next(self.seq)}, "my_state": "active"}), "201"
        if tool == C.UPDP:
            c = self.card
            assert c and args["message_id"] == c["id"]
            if me in (STRANGER, MEMBER):            # 91-MT group 2: the room's words, then the card's
                def moved():
                    c["rev"] += 1
                    c["updates"].append({"rev": c["rev"], "by": {"ptype": "developer", "id": "9"}, "changes": []})
                return self.gate("update", "outside" if me == STRANGER else "member", tool,
                                 C.NOT_IN_ORG if me == STRANGER else C.NOT_AUTHOR, moved) or (
                    True, _body({"message": {"id": c["id"]}, "changed": True}), "200")
            if me != c["author"] and not self.d.get("anyone_updates"):
                return _no("403", "updateChatProgress returned HTTP 403: only whoever posted this card updates it")
            if c["state"] in ("passed", "failed", "cancelled") and not self.d.get("closed_updates"):
                return _no("409", f"updateChatProgress returned HTTP 409: this card is closed ({c['state']}): post a "
                                  f"new card")
            # services/chat_live_cards.card_changes: a progress step by its label (90-MX reads these back)
            before = {x["label"]: x["state"] for x in c.get("steps") or []}
            changes = [{"path": f"step {x['label']}", "from": before.get(x["label"]), "to": x["state"]}
                       for x in args.get("steps") or [] if before.get(x["label"]) != x["state"]]
            if self.d.get("history_partial"):
                changes = changes[:1]
            c["state"], c["steps"] = args["state"], list(args.get("steps") or [])
            c["rev"] += 1
            if not self.d.get("history_lost"):
                by = {"ptype": "agent", "id": DID} if me == AGENT and not self.d.get("history_other_author") else \
                    {"ptype": "developer", "id": "5"}
                c["updates"].append({"rev": c["rev"], "by": by, "changes": changes})
            return True, _body({"message": {"id": c["id"]}, "changed": True}), "200"
        if tool == C.HIST:
            c = self.card or {}
            return True, _body({"message_id": c.get("id"), "card_rev": 0 if self.d.get("history_lost") else c["rev"],
                                "updates": c.get("updates", [])}), "200"
        if tool == C.BOARD:
            can = me == DEV or (me == MEMBER and bool(self.d.get("member_edits")))
            return True, _body({**self.board, "can_edit": can, "conversation_id": ROOM}), "200"
        if tool == C.WBOARD and (me == STRANGER or (me == MEMBER and not self.d.get("member_edits"))):
            def wrote():                            # 91-MT group 2: the room's words, then the board's
                self.board = {"text": args["text"], "rev": self.board["rev"] + 1}
            return self.gate("board", "outside" if me == STRANGER else "member", tool,
                             C.NOT_IN_ORG if me == STRANGER else C.NOT_KEEPER, wrote) or (
                True, _body({"board": self.board, "changed": True}), "200")
        if tool == C.WBOARD:
            if me != DEV and not self.d.get("member_edits"):
                return _no("403", "updateChatBoard returned HTTP 403: the room's owner, or a member the owner named, "
                                  "keeps its status board")
            if args["base_rev"] != self.board["rev"] and not self.d.get("stale_wins"):
                return _no("409", f"updateChatBoard returned HTTP 409: the board changed since you read it (now "
                                  f"revision {self.board['rev']}): read it again")
            self.board = {"text": args["text"], "rev": self.board["rev"] + 1}
            return True, _body({"board": self.board, "changed": True}), "200"
        raise AssertionError(tool)

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        if args.get("method") == "GET" and args.get("endpoint") == f"/api/v1/chat/conversations/{ROOM}/members":
            assert args["developer_jwt"] == DEV       # 91-MT group 2: the room's member sheet, read by its owner
            if self.d.get("sheet_down"):
                return True, _body({"status_code": 503, "ok": False, "response": {"detail": "try again"}}), "200"
            members = [{"ptype": "developer", "developer_id": 1}, {"ptype": "agent", "agent_did": DID},
                       {"ptype": "developer", "developer_id": 2}]
            if self.stranger_seated:
                members.append({"ptype": "developer", "developer_id": 3})
            return True, _body({"status_code": 200, "ok": True, "response": {"members": members}}), "200"
        assert tool == "theprotocol_adminRequest" and args["method"] == "POST"
        assert args["endpoint"] == "/api/v1/chat/org-rooms/org-7/open"
        self.opened.append(args["developer_jwt"])
        return True, _body({"status_code": 201, "ok": True, "response": {"conversation_id": ROOM}}), "200"

    async def http_in(self, method: str, path: str, *, body: bytes = b"", content_type: str = "", bearer: str = "",
                      **_kw: Any):
        assert method == "POST" and path == f"/api/v1/chat/conversations/{ROOM}/attachments" and bearer == DEV
        assert content_type.startswith("multipart/form-data; boundary=")
        boundary = content_type.split("boundary=", 1)[1]
        part = body.split(f"--{boundary}".encode())[1]
        assert b'name="file"' in part and b"Content-Type: text/plain" in part
        text = part.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0].decode()
        self.files["att_1"] = text
        return "201", json.dumps({"attachment_id": "att_1", "filename": "f.txt", "mime": "text/plain"})


class _Throwaways:
    closed = 0
    made: List[str] = []

    def __init__(self, rpc, parse, bag, tag):
        pass

    async def developer(self, role: str, verify: bool = True) -> Dict[str, Any]:
        type(self).made.append(role)
        token = {"chat-tools-owner": DEV, "chat-tools-member": MEMBER, "chat-tools-stranger": STRANGER}[role]
        return {"developer_id": len(type(self).made), "access_token": token, "email": f"{role}@probe.invalid"}

    async def agent(self, dev: Dict[str, Any], label: str = "") -> Dict[str, Any]:
        if dev.get("access_token") == STRANGER:      # 91-MT group 2: an agent outside the room
            return {"did": STRANGER_DID, "agent_jwt": STRANGER_AGENT, "owner_jwt": STRANGER}
        return {"did": DID, "agent_jwt": AGENT, "owner_jwt": DEV}

    async def close(self) -> None:
        type(self).closed += 1


def _run(w: _World, monkeypatch, *, transport: bool = True, vocabulary: Optional[List[str]] = None) -> Dict[str, dict]:
    from agentvault_registry.api_tests.contracts.mcp_contracts import McpFixtureBag
    monkeypatch.setattr(C, "Throwaways", _Throwaways)
    if vocabulary is None:
        vocabulary = list(C.STATUS_WANT)
    monkeypatch.setattr(C, "_status_vocabulary", lambda: list(vocabulary))
    _Throwaways.made = []
    bag = McpFixtureBag(sentinel_did="did:theprotocol:offline-sentinel", sentinel_jwt="sentinel-jwt",
                        developer_jwt="runner-dev-jwt", developer_id="1")
    bag.rpc_admin = w.admin                # type: ignore[attr-defined]
    bag.target_db = w.target_db            # type: ignore[attr-defined]
    if transport:
        bag.http_in_target = w.http_in     # type: ignore[attr-defined]
    out: Dict[str, dict] = {}
    asyncio.run(C.lifecycle_earn_chat_tools(w.public, _parse, bag, out))
    return out


def _ok(row: Optional[dict]) -> bool:
    return bool(row) and bool(row.get("healthy")) and not row.get("skip_reason") and not row.get("fail_reason")


REFUSALS = ("refusal: getChatAttachment a file in a room the caller is not in",
            "refusal: listWaitingChatApprovals an agent's own token",
            "refusal: updateChatProgress a card someone else posted",
            "refusal: updateChatProgress a closed card",
            "refusal: updateChatBoard a write against a revision already replaced",
            "refusal: updateChatBoard by a plain member of the room",
            "refusal: decideChatApproval with a developer key")


def test_it_is_registered():
    assert "earn_chat_tools_v0652" in [lc["name"] for lc in earned_admin_dev.LIFECYCLES]


def test_a_standing_frame_asks_nothing_and_says_why(monkeypatch):
    monkeypatch.delenv(C.EPHEMERAL_ENV, raising=False)
    w = _World()
    out = _run(w, monkeypatch)
    who = [f"refusal: {t.removeprefix('theprotocol_')} {what}" for t, what in C.WHO_ROWS]     # 91-MT group 2
    assert w.calls == [] and sorted(out) == sorted(list(C.TIERS) + list(C.ROWS) + who)
    assert all(C.EPHEMERAL_ENV in str(r.get("skip_reason")) for r in out.values())


def test_a_pair_earns_all_ten_holds_every_rule_and_leaves_nothing(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    _Throwaways.closed = 0
    w = _World()
    out = _run(w, monkeypatch)
    for tool in C.TIERS:
        assert _ok(out.get(tool)), (tool, out.get(tool))
    for row in C.ROWS:
        assert _ok(out.get(row)), (row, out.get(row))
    for name in REFUSALS:
        assert out.get(name) and out[name]["healthy"], (name, out.get(name))
    assert w.opened == [DEV, AGENT, MEMBER] and w.member_joined
    assert w.board["rev"] == 1 and w.board["text"].startswith("MCP tester board ")
    assert w.card["state"] == "passed" and list(w.approvals.values()) == ["denied", "denied", "denied"]
    assert w.key_made and w.key_revoked, "the run's key is revoked after the run"
    # the run record keeps what was read: no value redacted (a key named "session" or "api_key" would be)
    assert out[C.SENT_WITH_ROW]["result_excerpt"] == {"sent_with": {"signed in": "session", "with a developer key":
                                                                    "api_key", "as the agent": "agent"}}
    assert KEY not in json.dumps(out, default=str), "the run's key is never written into a row"
    enum = out.get(C.ENUM_ROW)
    assert _ok(enum) and enum["measured_in"] and enum["result_excerpt"]["decided"] == ["apr_2"], enum
    assert w.org_deleted and _Throwaways.closed == 1
    assert _Throwaways.made == ["chat-tools-owner", "chat-tools-member", "chat-tools-stranger"]


@pytest.mark.parametrize("defect,row,needle", [
    ("unread_stuck", C.UNREAD, "the count did not grow"),
    ("mark_ignored", C.MARK, "did not fall"),
    ("file_mangled", C.ATTACH, "not the text shared"),
    ("history_lost", C.HIST, "holds 0 update(s)"),
    ("history_lost", C.UPDP, "holds 0 updates, not the one made"),                 # 90-MX: the update's own row reads it back
    ("history_partial", C.UPDP, "the update's changes read"),
    ("history_other_author", C.UPDP, "not the run's agent"),
    ("stale_wins", "refusal: updateChatBoard a write against a revision already replaced", "expected 4xx, got 200"),
    ("member_edits", "refusal: updateChatBoard by a plain member of the room", "expected 4xx, got 200"),
    ("member_edits", C.MEMBER_BOARD_ROW, "reads can_edit True"),
    ("member_decides", C.MEMBER_LIST_ROW, "can_decide: True"),
    ("member_waits", C.MEMBER_WAIT_ROW, "waits on the room's request"),
    ("anyone_updates", "refusal: updateChatProgress a card someone else posted", "expected 4xx, got 200"),
    ("closed_updates", "refusal: updateChatProgress a closed card", "expected 4xx, got 200"),
    ("file_leaks", "refusal: getChatAttachment a file in a room the caller is not in", "expected 4xx, got 200"),
    ("status_dropped", C.ENUM_ROW, "decided: ['apr_1', 'apr_2'] (want ['apr_2'])"),
    ("default_all", C.ENUM_ROW, "(none): ['apr_1', 'apr_2'] (want ['apr_1'])"),
    # V0654 (at), item 16: V0653's (w)
    ("sent_with_missing", C.SENT_WITH_ROW, "'signed in': '(no sent_with)'"),
    ("key_line_as_session", C.SENT_WITH_ROW, "'with a developer key': 'session'"),
    ("key_decides", "refusal: decideChatApproval with a developer key", "expected 4xx, got 200"),
    ("key_decides", C.KEY_UNDECIDED_ROW, "reads approved"),
    # 91-MT group 6: the same person's key, refused for another reason, and refused but decided all the same
    ("key_refused_other_words", "refusal: decideChatApproval with a developer key", "an API key cannot decide it"),
    ("key_refused_but_decided", C.KEY_UNDECIDED_ROW, "reads approved"),
])
def test_each_defect_is_red_on_its_own_row(monkeypatch, defect, row, needle):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    out = _run(_World(**{defect: True}), monkeypatch)
    r = out[row]
    assert not r["healthy"] and needle in str(r.get("fail_reason")), (defect, r)


def test_a_status_the_check_does_not_know_is_red(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    r = _run(_World(), monkeypatch, vocabulary=["pending", "decided", "expired", "all"])[C.ENUM_ROW]
    assert not r["healthy"] and "advertises expired, which this check does not know" in r["fail_reason"], r


def test_the_enum_row_is_left_to_the_sweep_where_the_room_has_no_request(monkeypatch):
    # no request of the run's own (the list rows say why): the sweep's own enum row is not overwritten
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    w = _World()
    real = w.public

    async def no_request(tool, args, jwt="", timeout=20):
        if tool == "theprotocol_requestChatApproval":
            return False, _body({"error": "requestChatApproval returned HTTP 503: try again"}), "503"
        return await real(tool, args, jwt=jwt, timeout=timeout)
    w.public = no_request                                              # type: ignore[assignment]
    out = _run(w, monkeypatch)
    assert C.ENUM_ROW not in out and out[C.LISTA]["skip_reason"], out.get(C.LISTA)


def test_an_agent_reading_the_waiting_list_is_red(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    r = _run(_World(agent_waits=True), monkeypatch)["refusal: listWaitingChatApprovals an agent's own token"]
    assert not r["healthy"], r


def test_without_a_transport_into_the_target_the_file_is_not_measured_and_says_so(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    out = _run(_World(), monkeypatch, transport=False)
    assert not _ok(out[C.ATTACH]) and "bag.http_in_target" in str(out[C.ATTACH].get("skip_reason"))
    for tool in (C.UNREAD, C.MARK, C.LISTA, C.WAITING, C.POSTP, C.UPDP, C.HIST, C.BOARD, C.WBOARD):
        assert _ok(out.get(tool)), (tool, out.get(tool))


def test_a_key_the_registry_never_made_leaves_the_rows_not_measured_and_says_why(monkeypatch):
    # V0654 (at), item 16: createApiKey refused (a target before V0653's keyed writes would be red at the key's line)
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    w = _World()
    real = w.public

    async def no_key(tool, args, jwt="", timeout=20):
        if tool == "theprotocol_createApiKey":
            return False, _body({"error": "createApiKey returned HTTP 503: try again"}), "503"
        return await real(tool, args, jwt=jwt, timeout=timeout)
    w.public = no_key                                                  # type: ignore[assignment]
    out = _run(w, monkeypatch)
    for row in (C.SENT_WITH_ROW, C.KEY_UNDECIDED_ROW, "refusal: decideChatApproval with a developer key"):
        assert not _ok(out.get(row)) and "no developer key of the run's own (createApiKey HTTP 503)" in str(
            out[row].get("skip_reason")), (row, out.get(row))
    assert not w.key_revoked


def test_the_multipart_body_carries_one_file_whole():
    body, ctype = C.multipart("file", "a.txt", "text/plain", b"line one\nline two\n")
    boundary = ctype.split("boundary=", 1)[1]
    assert body.startswith(f"--{boundary}\r\n".encode()) and body.endswith(f"\r\n--{boundary}--\r\n".encode())
    assert b"\r\n\r\nline one\nline two\n\r\n" in body


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


@pytest.mark.parametrize("defect, said", [
    ("card_retitled", "does not hold what was asked in title"),
    ("ref_ignored", "the same client_ref a second time named another card"),
])
def test_the_progress_card_is_read_in_its_table_and_its_client_ref_holds(monkeypatch, defect, said):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    out = _run(_World(), monkeypatch)
    assert _ok(out[C.POSTP]) and _ok(out["refusal: postChatProgress by a person outside the room"])
    row = _run(_World(**{defect: True}), monkeypatch)[C.POSTP]
    assert not row["healthy"] and said in row["fail_reason"], (said, row)


def test_a_stranger_who_may_post_in_the_room_is_a_fault(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    row = _run(_World(stranger_posts=True), monkeypatch)["refusal: postChatProgress by a person outside the room"]
    assert not row["healthy"], row



# ── 91-MT group 2: who may not, in the run's own room ────────────────────────────────────────────────────────────────

WHO = {f"refusal: {t.removeprefix('theprotocol_')} {what}": (t, what) for t, what in C.WHO_ROWS}
KIND = {C.MARK: "mark", C.SEND: "send", C.REQUEST: "request", C.DECIDE: "decide", C.POSTP: "post", C.UPDP: "update",
        C.WBOARD: "board"}
WHO_LIES = [(f"{KIND[t]}_{'member' if what == C.MEMBER else 'outside'}_{lie}", f"refusal: {t.removeprefix('theprotocol_')} {what}",
             said) for t, what in C.WHO_ROWS
            for lie, said in (("lets_through", "expected 4xx, got 20"), ("other_words", "does not say"),
                              ("refused_but_done", "BUG-FIND"))]


def test_91mt_honest_every_one_who_may_not_is_refused_and_the_room_reads_as_before(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    w = _World()
    out = _run(w, monkeypatch)
    for name in WHO:
        assert _ok(out.get(name)), (name, out.get(name))
    assert not w.stranger_seated and w.board["rev"] == 1 and w.card["rev"] == 2
    assert all(v == "denied" for v in w.approvals.values()) and len(w.approvals) == 3
    asked = [(t, j) for t, _a, j in w.calls if t in KIND and j in (STRANGER, MEMBER, STRANGER_AGENT)]
    assert len(asked) == len(C.WHO_ROWS), asked


@pytest.mark.parametrize("lie, row, said", WHO_LIES)
def test_91mt_each_way_of_being_wrong_turns_its_own_who_row_red(lie, row, said, monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    out = _run(_World(**{lie: True}), monkeypatch)
    r = out[row]
    assert not r["healthy"] and said in str(r.get("fail_reason")), (lie, r)
    others = [n for n in WHO if n != row and not _ok(out.get(n))]
    assert others == [], (lie, others)


def test_91mt_a_stranger_let_through_leaves_the_owners_mark_not_reached(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    out = _run(_World(mark_outside_lets_through=True), monkeypatch)
    assert "not reached" in str(out[C.MARK].get("skip_reason")), out[C.MARK]


def test_91mt_a_member_sheet_that_cannot_be_read_leaves_the_mark_row_not_measured(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    r = _run(_World(sheet_down=True), monkeypatch)["refusal: markChatRead by a person outside the room"]
    assert "could not be read right after" in str(r.get("skip_reason")), r


def test_91mt_without_an_agent_outside_the_room_its_request_row_is_not_measured(monkeypatch):
    monkeypatch.setenv(C.EPHEMERAL_ENV, "true")
    real = _Throwaways.agent

    async def none_for_the_stranger(self, dev, label=""):
        if dev.get("access_token") == STRANGER:
            return {"why": "createAgent answered HTTP 503"}
        return await real(self, dev, label)
    monkeypatch.setattr(_Throwaways, "agent", none_for_the_stranger)
    out = _run(_World(), monkeypatch)
    r = out["refusal: requestChatApproval by an agent outside the room"]
    assert "createAgent answered HTTP 503" in str(r.get("skip_reason")), r
