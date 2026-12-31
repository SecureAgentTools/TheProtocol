"""90-MT: the tools and routes V0690 adds or changes, three rows each, against one stand-in target. Honest, every row the
batch can measure is green, by the tool where the target serves it and by its route where it does not; each way of being
wrong turns its own row red, and nothing the run made is left standing."""
import ast
import asyncio
import json
import os
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_v0690_tools as v
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as writes
from tests.test_mcp_compared_89mt8 import inline_jwt_refused

D = Decimal
NEW_TOOLS = ("getGuildNetworkOrder", "listChatRoomFiles", "adminListOpenTransfers")
ALL_SERVED = frozenset(NEW_TOOLS + ("guildPostOrder:key",))
PEER = "https://peer.example.test"


NO_BEARER = "Authentication required. Use OAuth or pass Bearer token."
TESTS_OFF = "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)"   # services/work_types.SWITCHED_OFF


def http_error(code, text):
    return {"error": f"HTTP {code}: {text}"}, code


class World:
    """`lie` names the one thing done wrong; `served` the new tools (and the post's key) the target serves."""

    def __init__(self, lie="", served=ALL_SERVED, environment="sandbox", upload=True, board=True, peer_spec=True, textless=0,
                 template_open=True, acceptance="on", door_tests_off=False, balance_unread=False):
        self.lie, self.served, self.environment, self.upload = lie, set(served), environment, upload
        self.template_open = template_open
        # 90-MV: what the registry-config states for agreed tests (None: not stated), whether the door refuses them, and a
        # ledger whose balance read fails
        self.acceptance, self.door_tests_off, self.balance_unread = acceptance, door_tests_off, balance_unread
        self.bare_calls = []
        self.n = 0
        self.balances, self.ledger = {}, {}
        self.devs, self.agent_of, self.owner_of = {}, {}, {}
        self.contracts, self.orders, self.keys = {}, {}, {}
        self.conversations, self.attachments = {}, {}
        self.tickets, self.pictures = {}, {}
        self.board = [{"id": "gwo_" + "ab" * 12, "title": "A task of the peer", "host_registry": PEER}] if board else []
        self.peer_spec = peer_spec
        # the first `textless` tasks of the board are ones whose poster wrote no text: the peer answers them with spec null
        self.board = [{"id": "gwo_%024x" % n, "title": "A task without a text", "host_registry": PEER, "textless": True}
                      for n in range(1, textless + 1)] + self.board
        self.open_rows = [{"transfer_id": "t1", "sent_at": "2026-12-20T10:00:00+00:00", "amount": "1"},
                          {"transfer_id": "t2", "sent_at": "2026-12-21T10:00:00+00:00", "amount": "2"}]
        self.calls = []

    def next(self, kind):
        self.n += 1
        return f"{kind}{self.n:08d}"

    def move(self, did, amount, mark):
        self.balances[did] = self.balances.get(did, D(0)) + D(str(amount))
        self.ledger.setdefault(did, []).append({"amount": str(abs(D(str(amount)))), "attached_message": mark})

    # ── who calls ────────────────────────────────────────────────
    def principal(self, args, jwt):
        if args.get("agent_jwt"):
            return "agent", self.agent_of.get(args["agent_jwt"])
        if jwt == "admin":
            return "admin", None
        if jwt in self.devs:
            return "developer", jwt
        return "nobody", None

    # ── the bridges ──────────────────────────────────────────────
    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        self.calls.append(name)
        if name in NEW_TOOLS and name not in self.served:
            return False, {"error": f"Tool not found: '{tool}'. Use tools/list to see available tools."}, "404"
        if name == "guildPostOrder" and "idempotency_key" in args and "guildPostOrder:key" not in self.served:
            # a registry before V0690: its tool takes no key, and the dispatcher refuses one
            return False, {"error": "Invalid params: got an unexpected keyword argument 'idempotency_key'"}, "400"
        refused = inline_jwt_refused(tool, args)
        if refused:
            return False, {"error": refused}, "400"
        if not jwt:
            # 90-MV: the developers' bridge answers every tools/call without a bearer so (mcp/server.py), whatever rides inline
            self.bare_calls.append(name)
            return False, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": NO_BEARER}}, "401"
        answer, code = getattr(self, "t_" + name)(dict(args), jwt)
        return code == 200, answer, str(code)

    async def admin(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "adminRequest":
            token = args.get("developer_jwt") or jwt
            code, answer = self.route(args["method"], args["endpoint"], args.get("body"), args.get("params") or {}, token,
                                      args.get("headers") or {})
            return True, {"status_code": code, "response": answer}, str(code)
        if name in NEW_TOOLS and name not in self.served:
            return False, {"error": f"Tool not found: '{tool}'. Use tools/list to see available tools."}, "404"
        answer, code = getattr(self, "t_" + name)(dict(args), jwt)
        return code == 200, answer, str(code)

    async def db(self, sql, params, write=False):
        assert sql == v.OPEN_COUNT_SQL, sql
        return len(self.open_rows) + (1 if self.lie == "open_count_differs" else 0), None

    async def http(self, method, path, body=None, content_type="", bearer="", timeout=20, headers=None):
        """The in-target upload: one multipart file."""
        found = re.search(rb'filename="([^"]+)"\r\nContent-Type: ([^\r]+)\r\n\r\n(.*)\r\n--', body or b"", re.S)
        assert found and content_type.startswith("multipart/form-data; boundary="), (path, content_type)
        name, mime, data = found.group(1).decode(), found.group(2).decode(), found.group(3)
        m = re.fullmatch(r"/api/v1/chat/conversations/([^/]+)/attachments", path)
        if m:
            conv = self.conversations[m.group(1)]
            if self.agent_of.get(bearer) not in conv["seats"]:
                return "403", json.dumps({"detail": "not a participant in this conversation"})
            att = {"attachment_id": self.next("att_"), "filename": name, "mime": mime, "bytes": len(data)}
            self.attachments[att["attachment_id"]] = att
            return "201", json.dumps({**att, "card": {"type": "media", "data": dict(att)}})
        m = re.fullmatch(r"/api/v1/admin/support/tickets/(\d+)/pictures", path)
        assert m and bearer == "admin", path
        if not mime.startswith("image/") and self.lie != "picture_text_taken":
            return "400", json.dumps({"detail": v.ONLY_PICTURES + " (PNG, JPEG, WebP or GIF)"})
        pic = {"attachment_id": self.next("pic_"), "name": name, "mime": mime, "bytes": len(data), "ticket": int(m.group(1))}
        self.pictures[pic["attachment_id"]] = pic
        return "201", json.dumps({k: pic[k] for k in ("attachment_id", "name", "mime", "bytes")})

    # ── the routes ───────────────────────────────────────────────
    def route(self, method, endpoint, body, params, token, headers):
        kind, who = self.principal({}, token) if token not in self.agent_of else ("agent", self.agent_of[token])
        if endpoint == "/api/v1/teg/treasury/fund-agent":
            self.move(body["target_agent_did"], body["amount"], "admin_grant")
            return 200, {"transaction_id": self.next("tx")}
        if endpoint == "/api/v1/guild/orders":
            if kind != "agent":
                return 401, {"detail": "an agent's token"}
            return self.keyed_post(who, body, headers.get("Idempotency-Key"))
        if endpoint == v.FROM_TEMPLATE:
            return self.from_template(kind, who, body or {})
        if endpoint == "/api/v1/guild/network-board":
            return 200, {"orders": list(self.board), "total": len(self.board), "peers_polled": 1, "silent": []}
        if endpoint == "/api/v1/guild/network-board/order":
            return self.board_order(kind, params.get("at"), params.get("id"))
        m = re.fullmatch(r"/api/v1/chat/conversations/([^/]+)/messages", endpoint)
        if m:
            conv = self.conversations[m.group(1)]
            if who not in conv["seats"] or (body or {}).get("kind") != "card":
                return 403, {"detail": "not a participant in this conversation"}
            conv["lines"].append({"sender": who, "card": body["card"]})
            return 201, {"seq": len(conv["lines"])}
        m = re.fullmatch(r"/api/v1/chat/conversations/([^/]+)/files", endpoint)
        if m:
            return self.files(m.group(1), who if kind == "agent" else None, params)
        m = re.fullmatch(r"/api/v1/admin/support/tickets/(\d+)/reply", endpoint)
        if m:
            if kind != "admin" and self.lie != "picture_person_at_desk":
                return 403, {"detail": "Not enough permissions: admin_support"}
            return self.desk_reply(int(m.group(1)), body or {})
        m = re.fullmatch(r"/api/v1/support/tickets/(\d+)", endpoint)
        if m:
            t = self.tickets[int(m.group(1))]
            if t["person"] != token and self.lie != "picture_stranger_reads":
                return 404, {"detail": "Ticket not found"}
            return 200, {"id": int(m.group(1)), "status": t["status"], "messages": t["messages"]}
        m = re.fullmatch(r"/api/v1/support/tickets/(\d+)/status", endpoint)
        if m:
            self.tickets[int(m.group(1))]["status"] = body["status"]
            return 200, {}
        if endpoint == "/api/v1/teg/open-transfers":
            if kind == "admin" or (kind == "developer" and self.lie == "open_developer_reads") or (
                    kind == "agent" and self.lie == "open_agent_reads"):
                return 200, self.open_list()
            return (403, {"detail": "Not enough permissions: admin_treasury"}) if kind == "developer" else (
                401, {"detail": "Could not validate credentials"})
        m = re.fullmatch(r"/api/v1/auth/push-login/([0-9a-f]+)/(approve|deny)-direct", endpoint)
        if m:
            if self.lie == "push_unknown_approved":
                return 200, {"ok": True, "status": "approved"}
            return 404, {"detail": "Unknown approval"}
        raise AssertionError((method, endpoint))

    # ── the tools ────────────────────────────────────────────────
    def t_getPublicRegistryConfig(self, args, jwt):
        stated = {} if self.acceptance is None else {"guild_acceptance_mode": self.acceptance}
        return {"environment": self.environment, "env_label": self.environment, **stated}, 200

    def t_getMyBalance(self, args, jwt):
        if self.balance_unread:
            return http_error(503, "the ledger did not answer")
        # 90-MV: the tool's own fields (mcp/tools_agent.py get_my_balance), not the batch's idea of them
        held = str(self.balances.get(self.agent_of[args["agent_jwt"]], D(0)))
        return {"agent_did": self.agent_of[args["agent_jwt"]], "liquid_balance": held, "staked_balance": "0", "total_balance": held}, 200

    def t_createContract(self, args, jwt):
        cid = self.next("ctr_")
        self.contracts[cid] = {"client": self.agent_of[args["agent_jwt"]], "provider": args["provider_did"], "status": "offered"}
        return {"id": cid, "status": "offered"}, 200

    def t_cancelContract(self, args, jwt):
        c = self.contracts[args["contract_id"]]
        assert c["client"] == self.agent_of[args["agent_jwt"]]
        c["status"] = "cancelled"
        return {"status": "cancelled"}, 200

    def t_getChatInbox(self, args, jwt):
        kind, who = self.principal(args, jwt)
        if len(args.get("room") or "") > v.ROOM_MAX and self.lie != "inbox_takes_long_room":
            return http_error(422, "query.room: String should have at most 36 characters")
        if kind == "developer":
            if self.lie == "inbox_dev_gets_items":
                section = {"items": [], "count": 0, "complete": True}
            else:
                section = {"applies": False, "reason": v.AGENTS_ONLY + ": a developer reads its agents' work on the console's pages"}
            return {"for": {"ptype": "developer"}, "contracts": section}, 200
        items = []
        for cid, c in self.contracts.items():
            live = c["status"] == "offered" or (self.lie == "inbox_keeps_withdrawn" and c["status"] == "cancelled")
            mine = c["provider"] == who or (self.lie == "inbox_shows_strangers" and who not in (c["client"],))
            if live and mine and self.lie != "inbox_misses_the_offer":
                items.append({"id": cid, "status": "offered", "waits": "review" if self.lie == "inbox_wrong_wait" else "answer"})
        return {"for": {"ptype": "agent"}, "contracts": {"items": items, "count": len(items), "complete": True}}, 200

    def _post(self, poster, args, oid=None, door="tool"):
        test = args.get("test")
        lie = self.lie if door == "tool" else ""      # the guildPostOrder test lies belong to that tool's door
        if test is not None and (self.acceptance == "off" or self.door_tests_off):
            return http_error(403, TESTS_OFF)
        if test is not None and (test.get("kind") not in ("hash_match", "schema", "attested", "ci")) and lie != "test_any_kind":
            if lie == "test_refusal_moves":
                self.move(poster, -D(args["bounty"]), "lost")
            return http_error(422, "test: kind: one of schema, hash_match, ci, attested, tolerance, witnessed")
        oid = oid or "gwo_" + f"{self.n + 1:024x}"
        self.n += 1
        bounty = D(args["bounty"])
        self.move(poster, -bounty, f"ref:guildref:{oid}:hold")
        if lie == "test_charges_twice" and test is not None:
            self.move(poster, -bounty, "fee")
        shown = None if (test is None or lie == "test_not_recorded") else {"kind": test["kind"], "agreement_digest": "d"}
        self.orders[oid] = {"poster": poster, "bounty": bounty, "status": "open", "test": shown}
        return {"order_id": oid, "status": "open", **({"test": shown} if shown else {})}, 200

    def t_guildPostOrder(self, args, jwt):
        kind, who = self.principal(args, jwt)
        if kind != "agent":
            if self.lie == "test_developer_posts":
                return self._post(next(iter(self.agent_of.values())), args)
            return http_error(401, "Agent authentication required")
        key = args.pop("idempotency_key", None)       # 90-GW: the tool sends it as the route's Idempotency-Key
        if key:
            code, answer = self.keyed_post(who, args, key)
            return (answer, 200) if code == 200 else http_error(code, answer.get("detail"))
        return self._post(who, args)

    def keyed_post(self, who, body, key):
        body = {k: v_ for k, v_ in body.items() if k != "agent_jwt"}
        if not key:
            answer, code = self._post(who, body)
            return code, answer
        holder = who if self.lie != "key_shared_across_agents" else "anyone"
        had = self.keys.get((holder, key))
        if had and (had["body"] == body or self.lie == "key_other_body_posts") and self.lie != "key_ignored":
            if had["body"] != body:
                answer, code = self._post(who, body)
                return code, answer
            if self.lie == "key_two_holds":
                self.ledger[who].append({"amount": body["bounty"], "attached_message": f"ref:guildref:{had['oid']}:hold"})
            if self.lie == "key_charges_twice":
                self.move(who, -D(body["bounty"]), "again")
            return 200, {"order_id": had["oid"], "status": "open"}
        if had:
            if self.lie == "key_ignored":
                answer, code = self._post(who, body)
                return code, answer
            return 409, {"detail": "this Idempotency-Key was used with another request"}
        answer, code = self._post(who, body)
        if code == 200:
            self.keys[(holder, key)] = {"body": body, "oid": answer["order_id"]}
        return code, answer

    def from_template(self, kind, who, body):
        """90-GP: the template's door with a starter work type, whose test is the work type's (kind schema)."""
        if kind != "agent":
            if self.lie != "template_developer_posts":
                return 401, {"detail": "Could not validate credentials"}
            who = next(iter(self.agent_of.values()))
        assert body["work_type"] == v.WORK_TYPE and body["terms"] == v.WORK_TYPE_TERMS and body["test"] == v.WORK_TYPE_TEST, body
        if not self.template_open:
            return 409, {"detail": "work_type_not_open: kind: schema is not open on this registry"}
        if body.get("award_to_intended") and not body.get("intended_worker_did") and self.lie != "template_flag_without_name_posts":
            if self.lie == "template_refusal_moves":
                self.move(who, -D(str(body["bounty"])), "lost")
            if self.lie == "template_wrong_refusal":
                return 422, {"detail": "bounty: this work type suggests no bounty: name one"}
            return 422, {"detail": v.NEEDS_NAME + ": the agent whose bid is the award"}
        answer, code = self._post(who, {"bounty": str(body["bounty"]), "test": {"kind": "schema", **body["test"]}}, door="template")
        if code != 200:
            return code, answer
        o = self.orders[answer["order_id"]]
        o["intended"] = body.get("intended_worker_did")
        o["award"] = bool(body.get("award_to_intended")) and self.lie != "template_flag_not_kept"
        o["version"] = None if self.lie == "template_no_version" else "ctv_" + answer["order_id"][-8:]
        if self.lie == "template_holds_twice":
            self.move(who, -D(str(body["bounty"])), "again")
        said_flag = bool(body.get("award_to_intended")) and self.lie != "template_answer_drops_flag"
        return 200, {**answer, "intended_worker_did": o["intended"], "award_to_intended": said_flag,
                     **({"template_version_id": o["version"]} if o["version"] else {})}

    def t_guildGetOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        return {"order": {"id": args["order_id"], "status": o["status"], "acceptance_kind": (o["test"] or {}).get("kind"),
                          "intended_worker_did": o.get("intended"), "award_to_intended": bool(o.get("award")),
                          "template_version_id": o.get("version")}, "bids": [], "events": []}, 200

    def t_guildCancelOrder(self, args, jwt):
        o = self.orders[args["order_id"]]
        assert o["poster"] == self.agent_of[args["agent_jwt"]]
        if o["status"] == "open":
            o["status"] = "cancelled"
            self.move(o["poster"], o["bounty"], f"ref:guildref:{args['order_id']}:refund")
        return {"status": "cancelled"}, 200

    def t_getMyTegTransactions(self, args, jwt):
        return {"transactions": list(self.ledger.get(self.agent_of[args["agent_jwt"]], []))}, 200

    def board_order(self, kind, at, oid):
        if kind == "nobody" and self.lie != "board_anonymous_reads":
            return 401, {"detail": "Not authenticated"}
        hit = next((o for o in self.board if o["host_registry"] == at and o["id"] == oid), None)
        if hit is None:
            if self.lie == "board_refusal_unnamed":
                return 404, {"detail": "Order not found"}
            return 404, {"detail": "Order not found", "refused_by": {"registry": at, "name": "Peer"}}
        order = {"id": hit["id"], "title": hit["title"] + (" (changed)" if self.lie == "board_read_wrong_title" else "")}
        if self.peer_spec:
            order["spec"] = None if hit.get("textless") else "the text of the peer's task"
        return 200, {"order": order, "host_registry": at, "host_name": "Peer"}

    def t_getGuildNetworkOrder(self, args, jwt):
        # as tools_guild.guild_network_order: the host is target_registry_url, and a call without it is answered in words
        if not (str(args.get("target_registry_url") or "").strip() and str(args.get("order_id") or "").strip()):
            return {"error": "target_registry_url and order_id are required"}, 200
        kind, _ = self.principal(args, jwt)
        code, answer = self.board_order(kind, args.get("target_registry_url"), args.get("order_id"))
        return (answer, 200) if code == 200 else http_error(code, json.dumps(answer))

    def t_sendChatMessage(self, args, jwt):
        sender = self.agent_of[args["agent_jwt"]]
        cid = self.next("conv_")
        self.conversations[cid] = {"seats": {sender, args["target_agent_did"]}, "lines": [{"sender": sender, "body": args["body"]}]}
        return {"conversation_id": cid, "message_id": self.next("msg_")}, 200

    def t_respondChatRequest(self, args, jwt):
        return {"error": "this conversation is no request"}, 409

    def files(self, cid, who, params):
        conv = self.conversations[cid]
        if int(params.get("limit") or 40) > v.FILES_MAX and self.lie != "files_big_page":
            return 422, {"detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 100"}]}
        if who not in conv["seats"] and self.lie != "files_stranger_reads":
            return 403, {"detail": "not a participant in this conversation"}
        out = []
        for line in conv["lines"]:
            card = line.get("card")
            if card and card.get("type") == "media" and self.lie != "files_missing":
                d = card["data"]
                out.append({"attachment_id": d["attachment_id"], "name": d["filename"],
                            "bytes": d["bytes"] + (1 if self.lie == "files_wrong_size" else 0), "sender_ptype": "agent",
                            "sender_id": line["sender"],
                            "sender_relation": "stranger" if self.lie == "files_wrong_relation" else "household"})
        return 200, {"conversation_id": cid, "files": out[::-1], "next_before": None}

    def t_listChatRoomFiles(self, args, jwt):
        kind, who = self.principal(args, jwt)
        code, answer = self.files(args["conversation_id"], who, {k: args[k] for k in ("limit",) if k in args})
        return (answer, 200) if code == 200 else http_error(code, json.dumps(answer))

    def t_submitSupportTicket(self, args, jwt):
        assert jwt in self.devs
        tid = len(self.tickets) + 1
        self.tickets[tid] = {"person": jwt, "status": "open", "messages": [{"id": 1, "message": args["message"], "pictures": []}]}
        return {"id": tid, "status": "open"}, 200

    def desk_reply(self, tid, body):
        if not str(body.get("message") or "").strip() and not body.get("attachment_ids") and self.lie != "picture_empty_reply_taken":
            return 422, {"detail": [{"msg": "Value error, " + v.NEEDS_WORDS}]}
        t = self.tickets[tid]
        pics = [{k: self.pictures[a][k] for k in ("attachment_id", "name", "mime", "bytes")} for a in body.get("attachment_ids") or []]
        if self.lie == "picture_not_on_ticket":
            pics = []
        t["messages"].append({"id": len(t["messages"]) + 1, "message": body.get("message") or "Picture", "pictures": pics})
        if self.lie == "picture_twice" and pics:
            t["messages"].append({"id": len(t["messages"]) + 1, "message": "again", "pictures": pics})
        return 200, {"id": tid, "status": "in_progress"}

    def open_list(self):
        rows = list(self.open_rows)
        if self.lie == "open_young_row":
            rows.append({"transfer_id": "t3", "sent_at": "2099-01-01T00:00:00+00:00", "amount": "1"})
        if self.lie == "open_newest_first":
            rows = rows[::-1]
        count = len(rows) - (1 if self.lie == "open_young_row" else 0) + (0 if self.lie != "open_young_row" else 1)
        return {"count": count, "rows": rows}

    def t_adminListOpenTransfers(self, args, jwt):
        assert jwt == "admin"
        return self.open_list(), 200

    # ── what is left after the run ───────────────────────────────
    def standing(self):
        return ([o for o, x in self.orders.items() if x["status"] == "open"]
                + [c for c, x in self.contracts.items() if x["status"] == "offered"]
                + [t for t, x in self.tickets.items() if x["status"] != "closed"])


def stand_in(world):
    class Own:
        def __init__(self, rpc, parse, bag, what):
            pass

        async def developer(self, role, verify=True):
            token = f"dev-{len(world.devs) + 1}"
            world.devs[token] = {"developer_id": len(world.devs) + 1, "access_token": token, "email": f"{token}@x.test",
                                 "password": "pw"}
            return dict(world.devs[token])

        async def agent(self, dev, label):
            did, jwt = world.next("did:x:agent"), world.next("agent-jwt")
            world.agent_of[jwt], world.owner_of[did] = did, dev["access_token"]
            return {"did": did, "agent_jwt": jwt, "owner_jwt": dev["access_token"], "developer_id": dev["developer_id"]}

        async def close(self):
            pass

    return Own


def run(world, monkeypatch):
    Own = stand_in(world)
    for target in (v, writes):
        monkeypatch.setattr(target, "Throwaways", Own)
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=world.admin, target_db=world.db,
                          **({"http_in_target": world.http} if world.upload else {}))
    outcomes = {}
    asyncio.run(v.LIFECYCLES[0]["runner"](world.rpc, lambda body: body, bag, outcomes))
    return outcomes


def red(outcomes):
    return {n for n, r in outcomes.items() if "BUG-FIND" in str(r.get("fail_reason"))}


def green(outcomes):
    return {n for n, r in outcomes.items() if r.get("healthy") and not r.get("skip_reason")}


def unmeasured_rows(outcomes):
    return {n: r.get("skip_reason") for n, r in outcomes.items() if r.get("skip_reason")}


PHONE_ROWS = {v.row(v.PUSH, v.RIGHT), v.row(v.PUSH, v.WHO)}
MEASURED = set(v.all_rows()) - PHONE_ROWS


@pytest.mark.parametrize("served", [ALL_SERVED, frozenset()], ids=["tools", "routes"])
def test_honest_every_row_is_green_by_the_tool_or_its_route(monkeypatch, served):
    world = World(served=served)
    outcomes = run(world, monkeypatch)
    assert set(outcomes) == set(v.all_rows())
    assert red(outcomes) == set(), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    assert green(outcomes) == MEASURED, unmeasured_rows(outcomes)
    assert set(unmeasured_rows(outcomes)) == PHONE_ROWS
    for name in PHONE_ROWS:
        assert "fingerprint" in outcomes[name]["skip_reason"]
    vias = {n: (outcomes[n].get("args_used") or {}).get("via", "") for n in outcomes}
    for subject in (v.BOARD, v.FILES, v.OPEN):
        how = vias[v.row(subject, v.RIGHT)]
        assert how.startswith("tool") if served else how.startswith("route"), (subject, how)
    key_how = vias[v.row(v.KEY, v.RIGHT)]
    assert key_how == "tool" if served else key_how == v.KEY_VIA, key_how
    for part in v.PARTS:
        assert vias[v.row(v.TEMPLATE, part)] == v.TEMPLATE_VIA
    assert world.standing() == []


LIES = {
    "inbox_misses_the_offer": v.row(v.INBOX, v.RIGHT), "inbox_wrong_wait": v.row(v.INBOX, v.RIGHT),
    "inbox_keeps_withdrawn": v.row(v.INBOX, v.RIGHT), "inbox_takes_long_room": v.row(v.INBOX, v.REFUSAL),
    "inbox_shows_strangers": v.row(v.INBOX, v.WHO), "inbox_dev_gets_items": v.row(v.INBOX, v.WHO),
    "test_not_recorded": v.row(v.TEST, v.RIGHT), "test_charges_twice": v.row(v.TEST, v.RIGHT),
    "test_any_kind": v.row(v.TEST, v.REFUSAL), "test_refusal_moves": v.row(v.TEST, v.REFUSAL),
    "test_developer_posts": v.row(v.TEST, v.WHO),
    # a target that ignores the key posts again whatever is sent under it: both rows that ask about the key are red
    "key_ignored": (v.row(v.KEY, v.RIGHT), v.row(v.KEY, v.REFUSAL)), "key_two_holds": v.row(v.KEY, v.RIGHT), "key_charges_twice": v.row(v.KEY, v.RIGHT),
    "key_other_body_posts": v.row(v.KEY, v.REFUSAL), "key_shared_across_agents": v.row(v.KEY, v.WHO),
    "board_read_wrong_title": v.row(v.BOARD, v.RIGHT), "board_refusal_unnamed": v.row(v.BOARD, v.REFUSAL),
    "board_anonymous_reads": v.row(v.BOARD, v.WHO),
    "files_missing": v.row(v.FILES, v.RIGHT), "files_wrong_size": v.row(v.FILES, v.RIGHT),
    "files_wrong_relation": v.row(v.FILES, v.RIGHT), "files_big_page": v.row(v.FILES, v.REFUSAL),
    "files_stranger_reads": v.row(v.FILES, v.WHO),
    "picture_not_on_ticket": v.row(v.PICTURE, v.RIGHT), "picture_twice": v.row(v.PICTURE, v.RIGHT),
    "picture_empty_reply_taken": v.row(v.PICTURE, v.REFUSAL), "picture_text_taken": v.row(v.PICTURE, v.REFUSAL),
    "picture_person_at_desk": v.row(v.PICTURE, v.WHO), "picture_stranger_reads": v.row(v.PICTURE, v.WHO),
    "open_count_differs": v.row(v.OPEN, v.RIGHT), "open_young_row": v.row(v.OPEN, v.RIGHT),
    "open_newest_first": v.row(v.OPEN, v.RIGHT), "open_developer_reads": v.row(v.OPEN, v.REFUSAL),
    "open_agent_reads": v.row(v.OPEN, v.WHO),
    "push_unknown_approved": v.row(v.PUSH, v.REFUSAL),
    "template_answer_drops_flag": v.row(v.TEMPLATE, v.RIGHT), "template_flag_not_kept": v.row(v.TEMPLATE, v.RIGHT),
    "template_no_version": v.row(v.TEMPLATE, v.RIGHT), "template_holds_twice": v.row(v.TEMPLATE, v.RIGHT),
    "template_flag_without_name_posts": v.row(v.TEMPLATE, v.REFUSAL), "template_wrong_refusal": v.row(v.TEMPLATE, v.REFUSAL),
    "template_refusal_moves": v.row(v.TEMPLATE, v.REFUSAL), "template_developer_posts": v.row(v.TEMPLATE, v.WHO),
}


def rows_of(lie):
    named = LIES[lie]
    return set(named) if isinstance(named, tuple) else {named}


def test_every_measured_row_has_a_lie_of_its_own():
    assert set().union(*(rows_of(lie) for lie in LIES)) == MEASURED
    alone = {LIES[lie] for lie in LIES if not isinstance(LIES[lie], tuple)}
    assert alone == MEASURED, "every row is also red ALONE under some lie"


@pytest.mark.parametrize("served", [ALL_SERVED, frozenset()], ids=["tools", "routes"])
@pytest.mark.parametrize("lie", sorted(LIES))
def test_each_way_of_being_wrong_turns_its_own_row_red(monkeypatch, lie, served):
    world = World(lie=lie, served=served)
    outcomes = run(world, monkeypatch)
    assert red(outcomes) == rows_of(lie), {n: outcomes[n].get("fail_reason") for n in red(outcomes)}
    for name in rows_of(lie):
        assert name in outcomes[name]["fail_reason"]


def test_a_work_type_that_does_not_post_here_leaves_two_template_rows_not_measured_and_still_asks_who(monkeypatch):
    world = World(template_open=False)
    outcomes = run(world, monkeypatch)
    skipped = unmeasured_rows(outcomes)
    for part in (v.RIGHT, v.REFUSAL):
        assert "switched off here" in skipped[v.row(v.TEMPLATE, part)] and "work_type_not_open" in skipped[v.row(v.TEMPLATE, part)]
    assert v.row(v.TEMPLATE, v.WHO) in green(outcomes)
    assert red(outcomes) == set() and world.standing() == []


def test_the_named_award_names_another_persons_agent_and_nobody_bids(monkeypatch):
    world = World()
    run(world, monkeypatch)
    named = [o for o in world.orders.values() if o.get("award")]
    assert len(named) == 1 and named[0]["status"] == "cancelled"
    # the named agent is of another person than the poster: an agent of the poster's own person may not bid at all (V0664)
    assert world.owner_of[named[0]["intended"]] != world.owner_of[named[0]["poster"]]
    assert "guildBid" not in " ".join(world.calls)


def test_a_registry_that_sends_no_text_yet_leaves_the_read_not_measured(monkeypatch):
    outcomes = run(World(peer_spec=False), monkeypatch)
    assert "sends no text yet" in outcomes[v.row(v.BOARD, v.RIGHT)]["skip_reason"]
    assert red(outcomes) == set()


def test_a_first_task_without_a_text_does_not_turn_the_read_red_the_next_one_is_judged(monkeypatch):
    outcomes = run(World(textless=2), monkeypatch)
    assert v.row(v.BOARD, v.RIGHT) in green(outcomes)
    assert red(outcomes) == set()


def test_a_board_on_which_no_task_has_a_text_leaves_the_read_not_measured(monkeypatch):
    outcomes = run(World(textless=1, board=False), monkeypatch)
    assert "has a text" in outcomes[v.row(v.BOARD, v.RIGHT)]["skip_reason"]
    assert v.row(v.BOARD, v.REFUSAL) in green(outcomes)
    assert red(outcomes) == set()


def test_an_empty_board_leaves_the_two_board_rows_not_measured_and_still_asks_the_door(monkeypatch):
    outcomes = run(World(board=False), monkeypatch)
    for part in (v.RIGHT, v.REFUSAL):
        assert "no task of another registry" in outcomes[v.row(v.BOARD, part)]["skip_reason"]
    assert v.row(v.BOARD, v.WHO) in green(outcomes)


def test_without_an_upload_the_two_file_rows_say_so_and_the_refusals_still_run(monkeypatch):
    outcomes = run(World(upload=False), monkeypatch)
    for subject in (v.FILES, v.PICTURE):
        assert "http_in_target" in outcomes[v.row(subject, v.RIGHT)]["skip_reason"]
        assert {v.row(subject, v.REFUSAL), v.row(subject, v.WHO)} <= green(outcomes)
    assert red(outcomes) == set()


def test_off_a_sandbox_nothing_is_made_and_every_row_says_why(monkeypatch):
    world = World(environment="production")
    outcomes = run(world, monkeypatch)
    assert set(outcomes) == set(v.all_rows()) and green(outcomes) == set() and red(outcomes) == set()
    assert world.devs == {} and world.orders == {}


def test_the_png_is_one_a_registry_takes_for_one():
    data = v.png()
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and b"IHDR" in data and data.endswith(b"IEND\xaeB`\x82")



# ── 90-MV: the live run of V0690's pair ──────────────────────────────────────────────────────────────────────────────
def test_the_stand_in_refuses_a_call_without_a_bearer_as_the_bridge_does():
    world = World()
    ok, body, code = asyncio.run(world.rpc("theprotocol_getMyBalance", {"agent_jwt": "x"}, jwt=""))
    assert (ok, code, body["error"]["message"]) == (False, "401", NO_BEARER)


@pytest.mark.parametrize("served", [ALL_SERVED, frozenset()], ids=["tools", "routes"])
def test_every_call_of_the_batch_carries_a_bearer(monkeypatch, served):
    world = World(served=served)
    run(world, monkeypatch)
    assert world.bare_calls == []


BALANCE_ROWS = {v.row(s, p) for s in (v.TEST, v.KEY, v.TEMPLATE) for p in v.PARTS}


def test_a_balance_that_cannot_be_read_is_not_measured_never_moved(monkeypatch):
    world = World(balance_unread=True)
    outcomes = run(world, monkeypatch)
    assert red(outcomes) == set(), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    skipped = unmeasured_rows(outcomes)
    for name in BALANCE_ROWS:
        assert name in skipped and "could not be read" in skipped[name], (name, outcomes[name])
    assert world.standing() == []


TEST_ROWS = {v.row(s, p) for s in (v.TEST, v.TEMPLATE) for p in (v.RIGHT, v.REFUSAL)}


@pytest.mark.parametrize("acceptance, words", [("off", "reads off"), (None, "states no guild_acceptance_mode")], ids=["off", "unstated"])
def test_agreed_tests_that_are_off_or_unstated_leave_the_test_rows_not_measured_and_post_nothing(monkeypatch, acceptance, words):
    world = World(acceptance=acceptance)
    outcomes = run(world, monkeypatch)
    assert red(outcomes) == set(), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    skipped = unmeasured_rows(outcomes)
    for name in TEST_ROWS:
        assert words in skipped.get(name, ""), (name, outcomes[name])
    assert {v.row(v.TEST, v.WHO), v.row(v.TEMPLATE, v.WHO)} <= green(outcomes), "who may not is asked whatever the switch"
    assert world.standing() == []


def test_a_door_that_refuses_agreed_tests_in_its_own_words_leaves_them_not_measured(monkeypatch):
    world = World(door_tests_off=True)
    outcomes = run(world, monkeypatch)
    assert red(outcomes) == set(), {n: outcomes[n]["fail_reason"] for n in red(outcomes)}
    skipped = unmeasured_rows(outcomes)
    for name in TEST_ROWS:
        assert "switched off" in skipped.get(name, ""), (name, outcomes[name])


# ── 90-MV: the balance as getMyBalance sends it ──────────────────────────────────────────────────────────────────────
def returned_keys(path_in_package: str, func: str) -> set:
    """The string keys of every dict the server's own function returns, read from its source (nothing of it imported)."""
    import agentvault_registry
    src = os.path.join(os.path.dirname(agentvault_registry.__file__), path_in_package)
    tree = ast.parse(open(src, encoding="utf-8").read())
    fn = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func)
    keys = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            keys |= {k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return keys


def test_the_balance_is_read_from_a_field_the_tool_sends():
    keys = returned_keys("mcp/tools_agent.py", "get_my_balance")
    assert {"liquid_balance", "staked_balance"} <= keys, sorted(keys)      # the probe finds what the tool must send
    assert v.BALANCE_FIELD in keys, (v.BALANCE_FIELD, sorted(keys))


def test_the_stand_in_answers_the_balance_with_the_tools_own_fields():
    world = World()
    world.agent_of["jwt-x"] = "did:theprotocol:sandbox-a.theprotocol.cloud:x"
    answer, code = world.t_getMyBalance({"agent_jwt": "jwt-x"}, "bearer")
    assert code == 200 and set(answer) <= returned_keys("mcp/tools_agent.py", "get_my_balance"), sorted(answer)
    assert v.BALANCE_FIELD in answer

