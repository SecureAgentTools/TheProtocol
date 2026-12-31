"""90-MV point 1: the room-door flows of the federation suite (test_room_doors_v0690_federation) against a stand-in of two
registries that keeps rooms, requests, notices, links, the listing and a line's changes as V0690's code does (v0690/code
c535da8f5, 44d0c6fb7). The doors the room tools open go through the tools' own functions (mcp/tools_agent, 90-RT), whose
client is pointed at the stand-in, and their answers come back as the MCP server renders them. Honest, every leg of the three
flows holds; each way of being wrong turns its own leg red; the rooms the flows open are archived; no door a room tool has is
asked of the route directly."""
import asyncio
import json
import re
import secrets
import uuid
from urllib.parse import unquote_plus

import httpx
import pytest

from agentvault_registry.mcp import audit, audit_words, auth_bridge, server
from agentvault_registry.mcp import tools_agent as ta
from agentvault_registry.services import chat_service as cs

from agentvault_registry.api_tests.federation_suite.tests import test_chat_g1_federation as g1
from agentvault_registry.api_tests.federation_suite.tests import test_room_doors_v0690_federation as doors

A, B = g1._A, g1._B
ORIGIN = {A: "https://sbx-a.example", B: "https://sbx-b.example"}


def no(code, detail):
    return code, {"detail": detail}


# 90-MV: the two chat lists read by the flows take the bound of the product's own routes (routers/chat.py, Query(le=...)); a read
# over it is FastAPI's 422, so a flow asking more than the route gives reads nothing here, as the pair of V0690 met it
BOUNDS = ((re.compile(r"/api/v1/chat/conversations"), cs.LIST_MAX),
          (re.compile(r"/api/v1/chat/conversations/[0-9a-f-]{36}/messages"), cs.PAGE_MAX))


def over_the_bound(method, path):
    base, _, query = path.partition("?")
    asked = re.search(r"(?:^|&)limit=(\d+)", query)
    bound = next((b for rx, b in BOUNDS if rx.fullmatch(base)), None)
    if method != "GET" or bound is None or not asked or int(asked.group(1)) <= bound:
        return None
    return 422, {"detail": [{"type": "less_than_equal", "loc": ["query", "limit"], "msg": f"Input should be less than or equal to {bound}"}]}


class World:
    def __init__(self, lie=""):
        self.lie = lie
        self.n = 0
        self.people = {}          # label -> person
        self.rooms = {}           # conv -> room (hosted on A)
        self.copies = {}          # copy id on B -> {"room", "person", "declined"}
        self.agents = {}          # did -> owner label
        self.hooks = {}           # hook id -> {"label", "deliveries"}
        self.links = {}           # secret -> {"room", "id", "used", "withdrawn", "maker"}
        self.orgs = {}            # org id -> {"owner": label, "open": bool, "admins": set of labels}
        self.invitations = {}     # token -> (org id, email, role)
        self.issued_tokens = []
        self.once = set()         # a lie that fires once, at its own leg, and leaves the world as the code keeps it
        self.tools = []           # the room tools the flows called, in order
        self.direct = []          # (method, path) the flows asked of the route itself
        self.archiving = False
        self.masked = None        # the person whose next room read the lie "owner_back_as_member" answers wrongly
        self.far_copies = {}      # 90-MV point 4: copy id on B -> {"room", "person"}, made when a far person presses a link
        self.record = []          # the tools' record: {"frame", "actor_id", "tool", "details"} (mcp/audit, 90-ER's word rule)
        self.keys = {}            # 91-MT group 6: key id -> {"label", "revoked"}

    def next(self):
        self.n += 1
        return self.n

    # ── people ──────────────────────────────────────────────────────
    def person(self, frame):
        pid = self.next()
        label = f"{frame}~p{pid}"
        self.people[label] = {"id": pid, "frame": frame, "key": f"dev:{pid}", "policy": "open", "blocks": set(), "bell": [],
                              "email": f"p{pid}@fedsuite-probe.dev"}
        return label

    def by_key(self, key):
        return next((l for l, p in self.people.items() if p["frame"] == A and p["key"] == key), None)

    def far_by_key(self, key):
        m = re.fullmatch(r"(dev:\d+)@(.+)", key)
        if not m or m.group(2) != ORIGIN[B]:
            return None
        return next((l for l, p in self.people.items() if p["frame"] == B and p["key"] == m.group(1)), None)

    def tell(self, label, title):
        self.people[label]["bell"].append({"type_key": "chat.request", "title": title})

    # ── the doors ───────────────────────────────────────────────────
    # 91-MT group 6: what a developer key may not do, by door, as the chat router's get_current_actor_for_read keeps it
    KEY_DOORS = (("act", "POST", re.compile(r"/api/v1/chat/rooms/[0-9a-f-]{36}/act")),
                 ("link", "POST", re.compile(r"/api/v1/chat/rooms/[0-9a-f-]{36}/links")),
                 ("link", "DELETE", re.compile(r"/api/v1/chat/rooms/[0-9a-f-]{36}/links/\w+")),
                 ("edit", "PUT", re.compile(r"/api/v1/chat/conversations/[0-9a-f-]{36}/messages/\w+(/.*)?")),
                 ("edit", "DELETE", re.compile(r"/api/v1/chat/conversations/[0-9a-f-]{36}/messages/\w+(/.*)?")))

    async def with_own_key(self, rig, label, method, path, body):
        """A person's call with its own developer key: a read as the person; a signed-in-only door refused with the router's
        401, unless the lie for that door (key_<door>_<lets_through|other_words|refused_but_done>) says otherwise."""
        door = next((d for d, m, rx in self.KEY_DOORS if m == method and rx.fullmatch(path.split("?")[0])), None)
        if door is None:
            return await self.api(rig, label, method, path, body)
        kind = self.lie[len(f"key_{door}_"):] if self.lie.startswith(f"key_{door}_") else ""
        if kind == "lets_through":
            return await self.api(rig, label, method, path, body)
        if kind == "other_words":
            return no(403, "only the room's owner does that")
        if kind == "refused_but_done":
            await self.api(rig, label, method, path, body)
        return no(401, "Could not validate credentials")

    async def api(self, rig, label, method, path, body=None):
        over = over_the_bound(method, path)
        if over:
            return over
        if label.endswith("#key"):
            return await self.with_own_key(rig, label[:-len("#key")], method, path, body or {})
        who = self.people[label]
        body = body or {}
        if who["frame"] == B:
            return self.at_b(label, who, method, path, body)
        me = who["key"]
        if method == "POST" and path == "/api/v1/chat/rooms":
            conv = str(uuid.uuid4())
            self.rooms[conv] = {"title": body["title"], "rule": body["join_rule"], "seats": {me: {"role": "owner", "state": "active"}},
                                "listed": False, "lines": [], "offer": None, "archived": False, "unread": {}, "org": None,
                                "owner_label": label}
            return 201, {"conversation_id": conv, "address": f"room:{conv}@{ORIGIN[A]}"}
        m_org = re.fullmatch(r"/api/v1/organizations/([0-9a-f-]{36})(/invite)?", path)
        if m_org:
            o = self.orgs.get(m_org.group(1))
            if not o or not o["open"]:
                return no(404, "Organization not found")
            if method == "GET":
                return 200, {"id": m_org.group(1), "name": o["name"]}
            if o["owner"] != label:
                return no(403, "Only the owner can delete the organization")
            if m_org.group(2):
                token = secrets.token_urlsafe(16)
                self.invitations[token] = (m_org.group(1), body["email"], body["role"])
                self.issued_tokens.append(token)
                return 200, {"id": self.next(), "token": token, "mail_sent": False}
            if self.lie == "org_delete_refused":
                return no(409, {"message": "Organization cannot be deleted yet: resolve these first"})
            if self.lie != "org_delete_leaves_it_readable":
                o["open"] = False
            return 200, {"message": "Organization deleted successfully"}
        m_acc = re.fullmatch(r"/api/v1/organizations/invitations/([^/]+)/accept", path)
        if m_acc:
            oid, email, role = self.invitations.pop(m_acc.group(1), (None, None, None))
            if oid is None or email != who["email"]:
                return no(400, "Invalid or expired invitation")
            if role in ("owner", "admin") and self.lie != "org_admin_not_kept":
                self.orgs[oid]["admins"].add(label)
            return 200, {"message": "Invitation accepted successfully", "organization_id": oid, "role": role}
        if path == "/api/v1/chat/contact-policy/me":
            who["policy"] = body["policy"]
            return 200, {"policy": body["policy"]}
        if path == "/api/v1/chat/blocks":
            who["blocks"].add(f"dev:{body['developer_id']}")
            return 201, {"ok": True}
        if path.startswith("/api/v1/notifications/feed"):
            return 200, {"available": True, "entries": list(who["bell"])}
        if path.startswith("/api/v1/chat/conversations?state="):
            state = re.search(r"state=(\w+)", path).group(1)
            items = []
            for conv, r in self.rooms.items():
                s = r["seats"].get(me)
                if state == "requests" and s and s["state"] == "pending" and s["role"] == "invited" and not s.get("veiled"):
                    items.append({"id": conv, "title": r["title"], "invitation": True})
                if state == "active" and s and s["state"] == "active":
                    items.append({"id": conv, "title": r["title"], "unread": r["unread"].get(me, 0)})
            return 200, {"conversations": items}
        if path.startswith("/api/v1/chat/listed-rooms"):
            q = path.split("q=", 1)[1]
            rows = []
            for conv, r in self.rooms.items():
                if q in r["title"] and (r["listed"] or self.lie == "unlisted_shown"):
                    row = {"conversation_id": conv, "address": f"room:{conv}@{ORIGIN[A]}", "title": r["title"], "topic": None,
                           "owner": "o", "members": 1, "join_rule": r["rule"]}
                    if self.lie == "listing_shows_line" and r["lines"]:
                        row["last_line"] = r["lines"][-1]["body"]
                    rows.append(row)
            return 200, {"rooms": rows}
        if path == "/api/v1/chat/room-links/join":
            return self.press(me, body)
        if path == "/api/v1/chat/rooms/join":                   # a room hosted here, by its address: the local join
            conv, origin = body["address"].split(":", 1)[1].split("@", 1)
            if origin != ORIGIN[A] or conv not in self.rooms:
                return no(404, "no such room")
            st, ans = self.join(self.rooms[conv], me, self.rooms[conv]["seats"].get(me))
            return st, {**ans, "local": True}
        m_erase = re.fullmatch(r"/api/v1/chat/conversations/([0-9a-f-]{36})/messages/(\w+)/(erase|history)", path)
        if m_erase:
            return self.erase(me, label, body, *m_erase.groups()[:2]) if m_erase.group(3) == "erase" else \
                self.history(*m_erase.groups()[:2])
        m_search = re.fullmatch(r"/api/v1/chat/conversations/([0-9a-f-]{36})/search\?(.*)", path)
        if m_search:
            return self.search(self.rooms[m_search.group(1)]["lines"], m_search.group(2), host=True)
        m_org = re.fullmatch(r"/api/v1/chat/org-rooms(?:/([0-9a-f-]{36})/open)?", path)
        if m_org:
            return self.org_room(label, me, m_org.group(1))
        m_line = re.fullmatch(r"/api/v1/chat/conversations/([0-9a-f-]{36})/messages/(\w+)(?:/(reactions|pin))?(?:/(\w+))?", path)
        if m_line and method in ("PUT", "DELETE"):
            return self.change(me, method, body, *m_line.groups())
        m = re.fullmatch(r"/api/v1/chat/(rooms|conversations)/([0-9a-f-]{36})(?:/(\w+))?(?:/(\w+))?(?:\?.*)?", path)
        assert m, path
        kind, conv, verb, extra = m.groups()
        r = self.rooms[conv]
        seat = r["seats"].get(me)
        if kind == "rooms" and verb is None:
            operator = bool(seat) and seat["role"] in ("owner", "moderator") and seat["state"] == "active"
            shown = lambda s: ("pending" if self.lie == "declined_shows_pending" and s["state"] == "left" and s["role"] == "invited"
                               else s["state"])
            members = [{"key": k, "role": s["role"], "state": shown(s), "remote": "@" in k} for k, s in r["seats"].items()
                       if shown(s) != "left" and (shown(s) == "active" or operator)]
            role = seat and seat["role"]
            if self.masked == me:
                role, self.masked = "member", None
            return 200, {"my_role": role, "my_state": seat and seat["state"], "members": members,
                         "archived": r["archived"]}
        if verb == "act":
            return self.act(r, conv, me, seat, body)
        if verb == "join":
            return self.join(r, me, seat)
        if verb == "links" and method == "POST":
            def made():
                sec = secrets.token_urlsafe(24)
                self.links[sec] = {"room": conv, "id": f"l{self.next()}", "used": False, "withdrawn": False}
                return 201, {"link_id": self.links[sec]["id"], "secret": sec, "host_registry": ORIGIN[A]}
            if not self.operates(seat):                 # 91-MT group 2: the room's inviters only
                return self.who_gate("link", self.who_of(seat), doors.NOT_INVITER, made)
            return made()
        if verb == "links" and method == "GET":
            if not seat or seat["role"] not in ("owner", "moderator"):
                return no(403, "only the room's operators see its links")
            return 200, {"links": [{"link_id": v["id"], "mine": True} for v in self.links.values()
                                   if v["room"] == conv and not v["used"] and not v["withdrawn"]]}
        if verb == "links" and method == "DELETE":
            link = next(v for v in self.links.values() if v["id"] == extra)

            def taken_back():
                link["withdrawn"] = True
                return 200, {"ok": True}
            if not self.operates(seat):                 # 91-MT group 2: the room's inviters only
                return self.who_gate("back", self.who_of(seat), doors.NOT_INVITER, taken_back)
            return taken_back()
        if verb == "decline":
            seat.update(state="left")
            return 200, {"conversation_id": conv, "my_state": "left"}
        if verb == "accept":                            # V0691: the accept writes the room's line and seats a member
            role = seat["role"] if seat["role"] != "invited" or self.lie == "accept_keeps_role_invited" else "member"
            return self.arrive(r, me, "active", role=role, line=self.lie != "accept_writes_no_line")
        if verb == "leave":
            seat["state"] = "left"
            return 200, {"ok": True}
        if verb == "messages" and method == "POST":
            line = {"id": f"m{self.next()}", "kind": body.get("kind") or "text", "body": body.get("body"), "by": me,
                    "edited_at": None, "deleted": False, "reactions": {}, "seq": len(r["lines"]) + 1, "sender_id": me,
                    "reply_to": body.get("reply_to"), "card": body.get("card"), "before": []}
            line["copy"] = {"body": line["body"], "erased": None}       # what the other registry's copy holds of it
            r["lines"].append(line)
            r["preview"] = line["body"] or ""
            for k in r["seats"]:
                if k != me:
                    r["unread"][k] = r["unread"].get(k, 0) + 1
            return 201, {"message": self.shown(line), "my_state": "active"}
        if verb == "messages":
            return 200, {"messages": [self.shown(x) for x in r["lines"]]}
        if verb == "pins":
            pins = r.setdefault("pins", [])
            return 200, {"conversation_id": conv, "pins": [{"message": self.shown(x)} for x in r["lines"] if x.get("id") in pins
                                                          and (not x.get("deleted") or x.get("erased"))]}
        raise AssertionError((method, path))

    def shown(self, line):
        """A line as the thread shows it: a tombstone keeps no body; reactions as [{key, count}]."""
        out = {k: v for k, v in line.items() if k not in ("by", "reactions", "before", "shadow", "copy", "copies")}
        if line.get("deleted") and self.lie != "take_back_keeps_body":
            out["body"] = None
        if line.get("erased") is None:
            out.pop("erased", None)
        if self.lie == "answer_loses_its_reply" and line.get("reply_to") and any(
                x.get("erased") for r in self.rooms.values() for x in r["lines"] if x.get("id") == line["reply_to"]):
            out["reply_to"] = None
        out["reactions"] = [{"key": w, "count": len(who)} for w, who in (line.get("reactions") or {}).items() if who]
        return out

    def change(self, me, method, body, conv, mid, sub, word):
        """chat_service.edit_message, delete_message, add_reaction, remove_reaction, pin_message, unpin_message."""
        r = self.rooms[conv]
        line = next((x for x in r["lines"] if x.get("id") == mid), None)
        seat = r["seats"].get(me)
        if not seat or seat["state"] != "active":
            return no(409, "you have left this conversation")
        if line is None:
            return no(404, "no such message in this thread")
        if sub == "reactions":
            who = line["reactions"].setdefault(word, [])
            if method == "PUT":
                if me not in who or self.lie == "reaction_twice":
                    who.append(me)
                return 200, {"message_id": mid, "reactions": self.shown(line)["reactions"], "added": True}
            if me in who and self.lie != "reaction_stays":
                who.remove(me)
            return 200, {"message_id": mid, "reactions": self.shown(line)["reactions"], "removed": True}
        if sub == "pin":
            if seat["role"] not in ("owner", "moderator") and self.lie != "member_pins":
                return no(403, doors.ROOM_PINS)
            pins = r.setdefault("pins", [])
            if method == "PUT" and mid not in pins:
                pins.append(mid)
            if method == "DELETE" and mid in pins and self.lie != "unpin_stays":
                pins.remove(mid)
            return 200, {"message_id": mid, "pinned": method == "PUT", "count": len(pins)}
        mine = line["by"] == me
        if line["deleted"]:
            return no(409 if mine else 403, doors.TAKEN_BACK)
        lied = (self.lie == "other_edits" and method == "PUT") or (self.lie == "other_takes_back" and method == "DELETE")
        if not mine and not lied:
            if self.lie == "other_refused_for_state" and method == "PUT":      # 90-MZ: refused, but not for who asked
                return no(409, doors.NOT_WRITER)
            if self.lie == "other_refused_other_words" and method == "PUT":
                return no(403, "message rate limit reached, slow down")
            return no(403, doors.NOT_WRITER)
        if method == "PUT":
            line.setdefault("before", []).append(line["body"])
            line["body"] = body["body"]
            if line.get("copy"):
                line["copy"]["body"] = body["body"]
            line["edited_at"] = None if self.lie == "edit_unmarked" else "2026-12-27T19:00:00+00:00"
            return 200, {"message": self.shown(line), "changed": True}
        line["deleted"] = True
        return 200, {"message": self.shown(line)}

    # ── 90-ER: a line erased for good (services/chat_erase), and the reads around it (90-MY) ─────────────
    def erase(self, me, label, body, conv, mid):
        """chat_erase.erase_message on the host: capacity first, then the line's own rules; the words, the earlier texts,
        the pin and a last preview go; a mark stays; the copy is told."""
        r = self.rooms[conv]
        line = next((x for x in r["lines"] if x.get("id") == mid), None)
        seat = r["seats"].get(me)
        if body.get("reason") not in ("personal_data", "secret", "insult", "mistake", "other"):
            return no(422, "reason is one of: personal_data, secret, insult, mistake, other")
        owner = bool(seat) and seat["state"] == "active" and seat["role"] == "owner"
        as_ = "author" if line is not None and line.get("by") == me else "owner" if line is not None and owner else None
        if as_ is None:
            if line is None or not seat:
                return no(404, "no such message in this thread")
            if self.lie == "member_erase_answered_yes":
                return 200, {"message": self.shown(line), "copies": []}
            return no(403, doors.NOT_YOURS)
        if line.get("erased"):
            if self.lie == "second_erase_answered_yes":
                return 200, {"message": self.shown(line), "copies": []}
            if self.lie == "erase_twice_moves_mark":
                line["erased"] = {**line["erased"], "reason": body["reason"]}
            return no(409, doors.ERASED_ALREADY)
        if line.get("kind") == "card" and (line.get("card") or {}).get("type") != "media" and self.lie != "card_erased":
            return no(409, doors.OTHER_CARD)
        was = line.get("body")
        line["erased"] = {"by": "owner" if self.lie == "mark_names_the_owner" else as_,
                          "at": f"2026-12-28T00:00:{self.next() % 60:02d}+00:00", "reason": body["reason"]}
        line.update(body=None, card=None, deleted=True)
        if self.lie == "search_finds_erased":
            line["shadow"] = was
        if self.lie != "history_keeps_older":
            line["before"] = []
        if self.lie != "pin_survives_erase" and mid in r.get("pins", []):
            r["pins"].remove(mid)
        if r["lines"][-1] is line and self.lie != "preview_keeps_words":
            r["preview"] = ""
        far = any(k.endswith(f"@{ORIGIN[B]}") for k in r["seats"])
        if far and self.lie != "copy_never_told":
            line["copy"] = {"body": line["copy"]["body"] if self.lie == "copy_keeps_words" else None, "erased": dict(line["erased"])}
            line["copies"] = "waiting" if self.lie == "host_reads_copy_waiting" else "erased"
        return 200, {"message": self.shown(line), "copies": [{"registry": ORIGIN[B], "state": "waiting"}] if far else []}

    def history(self, conv, mid):
        """chat_service.message_history: the earlier texts, and for an erased line its mark with where each copy stands."""
        line = next(x for x in self.rooms[conv]["lines"] if x.get("id") == mid)
        out = {"message_id": mid, "changes": [{"body_before": b} for b in line.get("before") or []]}
        if line.get("erased"):
            far = any(k.endswith(f"@{ORIGIN[B]}") for k in self.rooms[conv]["seats"])
            out["erased"] = {**line["erased"], "copies": [{"registry": ORIGIN[B], "state": line.get("copies") or "waiting"}]
                             if far else []}
        return 200, out

    def search(self, lines, query, host):
        """chat_service.search_messages: text lines that hold q, newest first, never a line taken back."""
        q = dict(x.split("=", 1) for x in query.split("&") if "=" in x).get("q", "").lower()
        text = (lambda x: x.get("body") or x.get("shadow") or "") if host else (lambda x: (x.get("copy") or {}).get("body") or "")
        gone = (lambda x: x.get("deleted") and not x.get("shadow")) if host else (lambda x: (x.get("copy") or {}).get("body") is None)
        found = [x for x in lines if x.get("kind") == "text" and q in text(x).lower() and not gone(x)]
        return 200, {"results": [{**self.shown(x), "id": x["id"] if host else f"c{x['id']}"} for x in reversed(found)]}

    def copy_read(self, cp, kind, query):
        """The far person's copy on B: each line of the host since its first seat, as the copy holds it (host_seq is the
        host's seq; 90-KL: reply_to is the copy's own id of the answered line, none for a line it does not hold)."""
        lines = [x for x in self.rooms[cp["room"]]["lines"] if x.get("id") and x.get("seq", 0) > cp.get("from_seq", 0)]
        if kind == "search":
            return self.search(lines, query, host=False)
        held = {x["id"]: x for x in lines}
        shown = []
        for x in lines:
            c = x.get("copy") or {}
            shown.append({"id": f"c{x['id']}", "host_seq": x.get("seq"), "kind": x.get("kind"), "body": c.get("body"),
                          "reply_to": self.copy_reply(x.get("reply_to"), held),
                          "deleted": bool(c.get("erased")), **({"erased": c["erased"]} if c.get("erased") else {})})
        return 200, {"messages": shown}

    def copy_reply(self, to, held):
        """90-KL: the copy finds the answered line by the host's number; one it does not hold gives no quote."""
        if not to or self.lie == "copy_reply_unquoted":
            return None
        if self.lie == "copy_reply_names_host_id":
            return to
        if to in held:
            far = "@" in str(held[to].get("by"))
            if (self.lie == "far_line_reply_unquoted" and far) or (self.lie == "home_line_reply_unquoted" and not far):
                return None
            return f"c{to}"
        return f"c{to}" if self.lie == "copy_quotes_unheld_line" else None

    def relay(self, cp, copy, far_key, body):
        """90-KL: a line the far person writes in its copy is relayed to the host, which numbers it (routers/chat.py)."""
        r = self.rooms[cp["room"]]
        seq = len(r["lines"]) + 1
        if self.lie != "far_line_not_relayed":
            line = {"id": f"m{self.next()}", "kind": "text", "body": body.get("body"), "by": far_key, "edited_at": None,
                    "deleted": False, "reactions": {}, "seq": seq, "sender_id": far_key, "reply_to": None, "card": None,
                    "before": []}
            line["copy"] = {"body": line["body"], "erased": None}
            r["lines"].append(line)
        receipt = {"relayed": True, "host_registry": ORIGIN[A], "conversation_id": copy, "host_seq": seq,
                   "duplicate": False, "client_ref": body.get("client_ref")}
        return 201, {"message": receipt, "my_state": "active"}      # post_message wraps what it sent, a relay's receipt too

    def org_room(self, label, me, org_id):
        """chat_service.open_org_room (its owner turns its chat on) and list_org_rooms (each room's last preview)."""
        if org_id is None:
            rows = [{"org_id": oid, "org_name": o["name"], "conversation_id": o["room"],
                     "last_preview": self.rooms[o["room"]].get("preview", "")}
                    for oid, o in self.orgs.items() if o["open"] and o.get("room") and o["owner"] == label]
            return 200, {"rooms": rows, "enableable": []}
        o = self.orgs.get(org_id)
        if not o or not o["open"] or o["owner"] != label:
            return no(403, "you are not an active member of this organization")
        conv = str(uuid.uuid4())
        self.rooms[conv] = {"title": o["name"], "rule": "org", "kind": "org", "seats": {me: {"role": "owner", "state": "active"}},
                            "listed": False, "lines": [], "offer": None, "archived": False, "unread": {}, "org": org_id,
                            "owner_label": label}
        o["room"] = conv
        return 201, {"conversation_id": conv, "kind": "org", "created": True}

    def owner_away(self, r):
        return any(s["role"] == "owner" and s["state"] == "left" for s in r["seats"].values())

    def arrive(self, r, key, state, role="member", line=True):
        far = "@" in key                                # a person of the other registry (its key names its home)
        if self.lie == "owner_away_blocks_joins" and self.owner_away(r) and far:
            return no(409, "you have left this conversation")
        r["seats"][key] = {"role": role, "state": state}
        if line and not (self.lie == "away_arrival_unwritten" and self.owner_away(r) and far):
            r["lines"].append({"kind": "system", "body": "room.join"})
        if self.lie == "join_marks_read":
            for k, s in r["seats"].items():
                if s["role"] == "owner":
                    r["unread"][k] = 0
        return 200, {"state": state}

    def who_gate(self, kind, who, words, do):
        """91-MT group 2: the door for one who may not (`who`: outside or member): the route's refusal, or `do()`'s answer
        where a planted lie `who_<kind>_<who>_<way>` lets the call through; refused_but_done does it and refuses."""
        lie = f"who_{kind}_{who}_"
        if self.lie == lie + "lets_through":
            return do()
        if self.lie == lie + "refused_but_done":
            do()
        if self.lie == lie + "other_words":
            return no(403, "this registry is busy, try again later")
        return no(403, words)

    @staticmethod
    def operates(seat):
        return bool(seat) and seat["role"] in ("owner", "moderator") and seat["state"] == "active"

    @staticmethod
    def who_of(seat):
        return "member" if seat and seat["state"] == "active" else "outside"

    def join(self, r, me, seat):
        if r["rule"] == "invited" and not seat:      # 91-MT group 2: by invitation only
            return self.who_gate("join", "outside", doors.BY_INVITATION, lambda: self.arrive(r, me, "active"))
        if r["rule"] == "request" and not seat:
            r["seats"][me] = {"role": "member", "state": "pending"}
            r["lines"].append({"kind": "system", "body": "room.ask"})
            return 200, {"state": "pending"}
        if seat and seat["role"] == "owner" and seat["state"] == "left":
            seat.update(state="active", role="owner")
            if self.lie == "owner_back_as_member":
                self.masked = me
            return 200, {"state": "active"}
        return self.arrive(r, me, "active")

    def press(self, me, body, far=None):
        link = self.links.get(body["secret"])
        if not link or link["withdrawn"] and self.lie != "withdrawn_link_works":
            return no(404, doors.DEAD_LINK)
        if link["used"] and self.lie != "used_link_seats_again":
            return no(409, "this link was used") if self.lie == "used_link_says_so" else no(404, doors.DEAD_LINK)
        r = self.rooms[link["room"]]
        link["used"] = True
        key = far or me
        if self.lie == "first_press_waits" and "press" not in self.once:
            self.once.add("press")
            r["seats"][key] = {"role": "member", "state": "pending"}
            return 200, {"state": "pending"}
        seat = r["seats"].get(key)
        if seat and seat["role"] == "owner":
            seat.update(state="active", role="member" if self.lie == "owner_back_by_link_as_member" else "owner")
            return 200, {"state": "active"}
        return self.arrive(r, key, "active")

    def act(self, r, conv, me, seat, body):
        action, target = body.get("action"), body.get("member")
        if action == "listed" and not self.operates(seat):      # 91-MT group 2: an operator's act

            def listed():
                r["listed"] = body["value"] == "on"
                return 200, {"ok": True}
            return self.who_gate("act", self.who_of(seat), doors.NOT_OPERATOR, listed)
        if action == "invite":
            return self.invite(r, conv, me, target)
        if action == "moderator":
            t = r["seats"].get(target)
            if t["state"] != "active" and self.lie != "waiting_made_moderator":
                return no(409, doors.NOT_IN_ROOM)
            t["role"] = "moderator"
            return 200, {"ok": True}
        if action == "unmoderator":
            t = r["seats"][target]
            if t["role"] != "moderator" and self.lie != "plain_unmoderated":
                return no(409, doors.NOT_MODERATOR)
            t["role"] = "member"
            return 200, {"ok": True}
        if action == "set_org":
            o = self.orgs.get(body.get("value"))
            if not o or not o["open"] or o["owner"] != r["owner_label"]:
                return no(403, "you can name only your own organization")
            r["org"] = body["value"]
            return 200, {"ok": True}
        if action == "offer_owner":
            o = self.orgs.get(r["org"]) if r["org"] else None
            if o and self.by_key(target) != o["owner"] and self.by_key(target) not in o["admins"]:
                if self.lie == "org_offer_tells":
                    self.tell(self.by_key(target), f"o offers you the room {r['title']}")
                if self.lie == "org_refused_in_other_words":
                    return no(409, "this room is not offered to anybody")
                if self.lie != "org_room_offered":
                    return no(409, doors.ORG_ROOM)
            r["offer"] = target
            first = "offer" not in self.once         # the hand-over lies fire at the first offer, the hand-over legs' own
            self.once.add("offer")
            if not (self.lie == "offer_not_told" and first):
                self.tell(self.by_key(target), f"o offers you the room {r['title']}")
            if self.lie == "offer_hands_at_once" and first:
                seat["role"], r["seats"][target]["role"] = "member", "owner"
            return 200, {"ok": True}
        if action == "take_offer":
            old = next(k for k, s in r["seats"].items() if s["role"] == "owner")
            r["seats"][old]["role"], seat["role"] = "member", "owner"
            return 200, {"ok": True}
        if action == "accept":
            r["seats"][target]["state"] = "active"
            return 200, {"ok": True}
        if action == "listed":
            r["listed"] = body["value"] == "on"
            return 200, {"ok": True}
        if action == "topic":
            if self.lie == "declined_copy_returns":
                for c in self.copies.values():
                    c["declined"] = False
            return 200, {"ok": True}
        if action == "archive":
            r["archived"] = True
            return 200, {"ok": True}
        raise AssertionError(action)

    def invite(self, r, conv, me, target):
        answer = {"ok": True, "target_state": "pending", "member": target}
        far = self.far_by_key(target)
        if far:
            had = r["seats"].get(target)
            if had and had["state"] == "pending":
                if self.lie == "far_second_invite_taken":
                    return 200, answer                    # taken, though the host was never told of the decline
                return no(409, doors.ALREADY_PENDING)
            r["seats"][target] = {"role": "invited", "state": "pending"}
            cid = str(uuid.uuid4())
            self.copies[cid] = {"room": conv, "person": far, "declined": False}
            if self.lie != "far_not_told":
                self.tell(far, f"o invites you to the room {r['title']}")
            return 200, answer
        if target.startswith("agt:"):
            r["seats"][target] = {"role": "invited", "state": "pending"}
            owner = self.agents[target[4:]]
            for h in self.hooks.values():
                if h["label"] == owner:
                    for _ in range(2 if self.lie == "agent_told_twice" else 1):
                        h["deliveries"].append({"id": str(uuid.uuid4()), "event_type": doors.AGENT_TOLD,
                                                "payload": {"conversation_id": conv, "recipient_agent_did": target[4:]}})
            return 200, answer
        label = self.by_key(target)
        who = self.people[label]
        had = r["seats"].get(target)
        if had and had["role"] == "owner" and had["state"] == "left":
            return (200, answer) if self.lie == "owner_reinvited" else no(409, doors.OWNS_THE_ROOM)
        if had and had["state"] == "pending":
            return no(409, doors.ALREADY_PENDING)
        knows = self.lie == "declined_counts_as_contact" and had is not None
        for other_conv, other in self.rooms.items():      # contact_policy: a room both were seated in, never an "anyone" room
            if other_conv == conv or (other["rule"] == "anyone" and self.lie != "anyone_room_counts"):
                continue
            a, b = other["seats"].get(me), other["seats"].get(target)
            if a and b and a["state"] == "active" and b["state"] == "active" and self.lie != "shared_room_ignored":
                knows = True
        stranger_lie = (self.lie == "stranger_passes_contacts_only" and who["policy"] == "contacts" and had is None
                        and "stranger" not in self.once)
        if stranger_lie:
            self.once.add("stranger")
        if who["policy"] == "contacts" and not knows and not stranger_lie:
            return no(403, doors.CONTACTS_ONLY)
        veiled = me in who["blocks"]
        seated = self.lie == "invite_seats_active" and "invite" not in self.once
        self.once.add("invite")
        r["seats"][target] = {"role": "invited", "state": "active" if seated else "pending",
                              "veiled": veiled and self.lie != "blocker_sees_it"}
        if veiled and self.lie == "veil_shows":
            answer = {**answer, "veiled": True}
        if (not veiled or self.lie == "blocker_told") and not (had and self.lie == "not_told_again"):
            twice = self.lie == "told_twice" and "told" not in self.once     # the first invitation only
            self.once.add("told")
            for _ in range(2 if twice else 1):
                self.tell(label, f"o invites you to the room {r['title']}")
        return 200, answer

    def at_b(self, label, who, method, path, body):
        if path.startswith("/api/v1/notifications/feed"):
            return 200, {"available": True, "entries": list(who["bell"])}
        if path.startswith("/api/v1/chat/conversations?state=requests"):
            items = [{"id": cid, "title": self.rooms[c["room"]]["title"], "invitation": True}
                     for cid, c in self.copies.items() if c["person"] == label and not c["declined"]]
            return 200, {"conversations": items}
        m = re.fullmatch(r"/api/v1/chat/conversations/([0-9a-f-]{36})/decline", path)
        if m:
            self.copies[m.group(1)]["declined"] = True
            return 200, {"my_state": "left"}
        far_key = f"{who['key']}@{ORIGIN[B]}"
        if path == "/api/v1/chat/room-links/join":
            if self.lie == "far_link_refused":
                return no(404, doors.DEAD_LINK)
            room_of = (self.links.get(body["secret"]) or {}).get("room")
            st, ans = self.press(None, body, far=far_key)
            if st == 200 and room_of:
                copy = str(uuid.uuid4())                # 90-KL: a copy holds only what came after its first seat
                self.far_copies[copy] = {"room": room_of, "person": label, "from_seq": len(self.rooms[room_of]["lines"])}
                ans = {**ans, "conversation_id": copy}
            return st, ans
        m_copy = re.fullmatch(r"/api/v1/chat/conversations/([0-9a-f-]{36})/(messages|search)(?:\?(.*))?", path)
        if m_copy and m_copy.group(1) in self.far_copies and method == "POST" and m_copy.group(2) == "messages":
            return self.relay(self.far_copies[m_copy.group(1)], m_copy.group(1), far_key, body)
        if m_copy and m_copy.group(1) in self.far_copies:
            return self.copy_read(self.far_copies[m_copy.group(1)], m_copy.group(2), m_copy.group(3) or "")
        if path == "/api/v1/chat/rooms/join":
            conv = body["address"].split(":", 1)[1].split("@", 1)[0]
            return self.arrive(self.rooms[conv], far_key, "active")
        raise AssertionError((method, path))


def stage(world, monkeypatch):
    async def no_wait(_s=0):
        return None
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(doors, "SEEN_S", 0.02)
    monkeypatch.setattr(doors, "QUIET_S", 0.02)
    monkeypatch.setattr(doors, "ERASE_S", 0.02)                 # 90-MV point 4: the waits for the copy and for the record
    monkeypatch.setattr(doors, "RECORD_S", 0.02)
    async def direct(rig, label, method, path, body=None):
        if not world.archiving:                     # the flow's end archives through the rig's route call, not a door
            world.direct.append((method, path))
        return await world.api(rig, label, method, path, body)
    monkeypatch.setattr(doors, "_api", direct)

    token_of = {}                                   # the bearer each person's tool calls carry -> the person

    async def to_world(request):                    # the tools' client, pointed at the stand-in
        label = token_of[request.headers["authorization"].split(" ", 1)[1]]
        path = request.url.path + (f"?{unquote_plus(request.url.query.decode())}" if request.url.query else "")
        body = json.loads(request.content) if request.content else None
        st, answer = await world.api(None, label, request.method, path, body)
        return httpx.Response(st, json=answer)
    monkeypatch.setattr(ta, "mcp_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(to_world), timeout=5))

    async def frames(rig):
        return dict(ORIGIN)
    monkeypatch.setattr(doors, "_frames", frames)

    class Own:
        @staticmethod
        async def register(rig, label, admin, tag, people):
            who = world.person(label)
            people.append((who, "pw"))
            return who

        @staticmethod
        async def retire(rig, people):
            return []
    monkeypatch.setattr(doors, "own_developer", Own)

    def recorded(label, tool, args, text):
        """mcp/audit._write_audit_row's details for this call: the word rule first (90-ER), then the sanitizer and the
        summary, as the public server hands the answer to the writer."""
        name, answer = f"theprotocol_{tool}", {"content": [{"type": "text", "text": text}], "isError": text.startswith("Error: ")}
        if audit_words.carries_words(name, args) and world.lie != "record_keeps_words":
            args, answer = audit_words.arguments_without_words(args), audit_words.answer_without_words(answer)
        who = world.people[label.split("#", 1)[0]]      # 91-MT group 6: a call with the person's own key is the person's
        world.record.append({"frame": who["frame"], "actor_id": str(who["id"]), "tool": name,
                             "details": json.dumps({"tool": name, "args": audit.sanitize_args(args),
                                                    "result_summary": audit._summarize_result(answer)}, default=str)})

    async def admin_read(rig, method, endpoint, label, body=None):
        """The frame admin's read of the tools' record (routers/admin_cicd.list_audit_logs, target_type mcp_tool)."""
        assert method == "GET" and endpoint.startswith("/api/v1/admin/audit-logs?"), endpoint
        q = dict(x.split("=", 1) for x in endpoint.split("?", 1)[1].split("&"))
        frame = A if label == g1._ADMIN[A] else B
        rows = [{"target_type": "mcp_tool", "target_id": r["tool"], "actor_id": r["actor_id"], "details": r["details"]}
                for r in world.record if r["frame"] == frame and r["tool"] == q["target_id"] and r["actor_id"] == q["actor_id"]]
        return 200, {"count": len(rows), "items": [] if world.lie == "record_empty" else rows}
    monkeypatch.setattr(doors, "_rest", admin_read)

    async def call(rig, label, tool, args):
        if tool in READ_TOOLS:
            token = f"jwt-{label}"
            token_of[token] = label
            auth = auth_bridge.MCPAuthContext(auth_type="developer", developer_id=world.people[label]["id"], raw_token=token)
            text = server._format_tool_result(await READ_TOOLS[tool](auth, **args))
            recorded(label, tool, args, text)
            return ({"_text": text}, text) if text.startswith("Error: ") else (json.loads(text), None)
        if tool in ROOM_TOOLS:
            if world.lie == "crash_after_org" and " away " in str(args.get("title")):
                raise RuntimeError("the flow fell over")      # after the organization was made: its end must still remove it
            world.tools.append(tool)
            person = label.split("#", 1)[0]
            token = f"avreg_offline-{person}" if label.endswith("#key") else f"jwt-{label}"
            token_of[token] = label
            auth = auth_bridge.MCPAuthContext(auth_type="developer", developer_id=world.people[person]["id"], raw_token=token)
            result = await ROOM_TOOLS[tool](auth, **args)
            text = server._format_tool_result(result)          # what the MCP server sends, and the rig's client reads back
            recorded(label, tool, args, text)
            if text.startswith("Error: "):
                return {"_text": text}, text
            return json.loads(text), None
        if tool == "createApiKey":                       # 91-MT group 6: the owner's own key
            assert "#" not in label and args["key_name"].startswith(doors._TAG), (label, args)
            if world.lie == "no_key":
                return {"_text": "Error: createApiKey returned HTTP 503: down"}, "Error: createApiKey returned HTTP 503: down"
            kid = world.next()
            world.keys[kid] = {"label": label, "revoked": False}
            return {"plain_api_key": f"avreg_offline-{label}", "api_key_info": {"id": kid, "key_name": args["key_name"]}}, None
        if tool == "revokeApiKey":
            assert world.keys[args["key_id"]]["label"] == label, (label, args)
            world.keys[args["key_id"]]["revoked"] = True
            return {"message": "revoked"}, None
        if tool == "createOrganization":
            oid = str(uuid.uuid4())
            world.orgs[oid] = {"owner": label, "open": True, "name": args["name"], "admins": set()}
            return {"id": oid, "name": args["name"]}, None
        assert tool == "getMyDeveloperProfile", tool
        return {"id": world.people[label]["id"], "email": world.people[label]["email"]}, None
    monkeypatch.setattr(doors, "_call", call)

    async def keyed(rig, label, key):
        assert key == f"avreg_offline-{label}", "the label calls with the key the owner made"
        return f"{label}#key"
    monkeypatch.setattr(doors, "_keyed", keyed)

    async def agent(rig, label, tag, made):
        did = f"did:theprotocol:sbx-a:{uuid.uuid4().hex[:8]}"
        world.agents[did.lower()] = label
        made.append((label, did))
        return {"did": did, "jwt": "j", "name": tag, "label": label}
    monkeypatch.setattr(doors, "_agent", agent)

    async def hook(rig, label, events, hooks):
        hid = f"h{world.next()}"
        world.hooks[hid] = {"label": label, "deliveries": []}
        hooks.append((label, hid))
        return hid
    monkeypatch.setattr(doors, "_hook", hook)

    async def told(rig, label, hook_id, event, conv_id, match=None):
        return [d["payload"] for d in world.hooks[hook_id]["deliveries"]
                if d["event_type"] == event and d["payload"]["conversation_id"] == conv_id]
    monkeypatch.setattr(doors, "_told", told)

    noted = []
    monkeypatch.setattr(doors, "_note_room", lambda label, conv, api: noted.append((label, conv, api)))

    async def run(rig, planned, description, body, owners=False):
        legs = g1._Legs(planned)
        own = {A: world.person(A), B: world.person(B)}
        await body(legs, [], [], own)
        world.archiving = True
        for label, conv, api in noted:              # the flow's end archives what it opened, as the one who opened it
            await api(rig, label, "POST", f"/api/v1/chat/rooms/{conv}/act", {"action": "archive"})
        return legs
    monkeypatch.setattr(doors, "_run", run)


ROOM_TOOLS = {"openChatRoom": ta.chat_open_room, "joinChatRoom": ta.chat_join_room, "findChatRooms": ta.chat_find_rooms,
              "actInChatRoom": ta.chat_act_in_room, "chatRoomLinks": ta.chat_room_link_tool,
              "changeChatMessage": ta.chat_change_message}

# 90-MV point 4: the reading tools of 90-MY the erase flow looks through (not doors: they change nothing)
READ_TOOLS = {"searchChat": ta.chat_search_thread, "listChatPins": ta.chat_list_pins, "listMyOrgRooms": ta.chat_list_my_org_rooms}

FLOWS = {"invitations": (doors.test_room_doors_invitations, doors.INVITATION_LEGS),
         "links": (doors.test_room_doors_links_and_search, doors.LINK_LEGS),
         "owners": (doors.test_room_doors_owners, doors.OWNER_LEGS),
         "erase": (doors.test_room_doors_erase, doors.ERASE_LEGS)}


def flow_of(leg):
    return next(name for name, (_f, legs) in FLOWS.items() if leg in legs)


def run_flow(world, monkeypatch, name):
    stage(world, monkeypatch)
    fn, _ = FLOWS[name]
    return asyncio.run(getattr(fn, "__wrapped__", fn)(None))


@pytest.mark.parametrize("name", sorted(FLOWS))
def test_honest_every_leg_holds_and_every_room_is_archived(monkeypatch, name):
    world = World()
    legs = run_flow(world, monkeypatch, name)
    assert legs.got == {leg: True for leg in FLOWS[name][1]}, {k: legs.evidence.get(k) for k, v in legs.got.items() if not v}
    open_rooms = [c for c, r in world.rooms.items() if not r["archived"] and r.get("kind") != "org"]
    assert open_rooms == [], open_rooms
    assert [o for o, v in world.orgs.items() if v["open"]] == [], "an organization of the flow's own was left open"
    assert len(world.orgs) == (1 if name in ("owners", "erase") else 0)
    # an organization's room has no archive act: the erase flow's one stays, with nothing left in it to read
    for r in (r for r in world.rooms.values() if r.get("kind") == "org"):
        assert name == "erase" and all(x.get("erased") and x.get("body") is None for x in r["lines"]), r["lines"]


LIES = {
    "invite_seats_active": "an_invitation_waits_in_their_requests_and_seats_nobody",
    "told_twice": "the_invitation_tells_them_once",
    "declined_shows_pending": "a_declined_invitation_stays_declined",
    "not_told_again": "invited_again_they_are_told_again",
    "declined_counts_as_contact": "a_contacts_only_person_is_not_asked_again",
    "stranger_passes_contacts_only": "a_contacts_only_person_is_not_invited_by_a_stranger",
    "blocker_told": "a_blocker_is_told_nothing_and_the_inviter_sees_nothing",
    "veil_shows": "a_blocker_is_told_nothing_and_the_inviter_sees_nothing",
    "agent_told_twice": "an_invited_agents_owner_is_told_once",
    "anyone_room_counts": "an_anyone_room_makes_nobody_a_contact",
    "shared_room_ignored": "a_room_both_were_seated_in_makes_them_contacts",
    "far_not_told": "across_the_border_the_invitation_waits_at_home_and_tells_once",
    "far_second_invite_taken": "across_the_border_a_second_invitation_waits_for_the_first",
    "declined_copy_returns": "across_the_border_the_declined_copy_stays_away",
    "first_press_waits": "a_link_seats_one_person",
    "used_link_says_so": "a_used_link_answers_like_an_unknown_one",
    "withdrawn_link_works": "a_withdrawn_link_answers_like_an_unknown_one",
    "far_link_refused": "a_link_seats_a_person_of_the_other_registry",
    # 90-KL
    "copy_reply_unquoted": "a_reply_on_the_copy_quotes_its_line",
    "copy_reply_names_host_id": "a_reply_on_the_copy_quotes_its_line",
    "copy_quotes_unheld_line": "a_reply_on_the_copy_quotes_its_line",
    "far_line_reply_unquoted": "a_reply_on_the_copy_quotes_its_line",
    "home_line_reply_unquoted": "a_reply_on_the_copy_quotes_its_line",
    "far_line_not_relayed": "a_reply_on_the_copy_quotes_its_line",
    "unlisted_shown": "the_search_shows_only_listed_rooms",
    "listing_shows_line": "the_search_shows_no_line",
    "offer_hands_at_once": "a_new_owner_says_yes_first",
    "offer_not_told": "the_offered_one_is_told_once",
    "org_room_offered": "a_room_of_an_organization_passes_only_to_one_who_may_name_it",
    "org_offer_tells": "a_room_of_an_organization_passes_only_to_one_who_may_name_it",
    "org_refused_in_other_words": "a_room_of_an_organization_passes_only_to_one_who_may_name_it",
    "org_admin_not_kept": "a_room_of_an_organization_passes_only_to_one_who_may_name_it",
    "org_delete_refused": "the_flows_organization_is_removed",
    "org_delete_leaves_it_readable": "the_flows_organization_is_removed",
    "waiting_made_moderator": "a_waiting_member_is_not_made_a_moderator",
    "plain_unmoderated": "a_plain_member_is_not_unmoderated",
    "join_marks_read": "a_join_leaves_the_owners_unread_alone",
    "owner_reinvited": "the_owner_who_left_cannot_be_invited",
    "owner_away_blocks_joins": "while_the_owner_is_away_others_come_in",
    "away_arrival_unwritten": "while_the_owner_is_away_others_come_in",
    "accept_writes_no_line": "an_accepted_invitation_writes_its_line",          # V0690's own way (the flow's docstring)
    "accept_keeps_role_invited": "an_accepted_invitation_writes_its_line",
    "owner_back_as_member": "the_owner_comes_back_as_the_owner_by_joining",
    "owner_back_by_link_as_member": "the_owner_comes_back_as_the_owner_by_a_link",
    "other_edits": "a_line_is_changed_by_its_writer_only",
    "other_refused_for_state": "a_line_is_changed_by_its_writer_only",
    "other_refused_other_words": "a_line_is_changed_by_its_writer_only",
    "edit_unmarked": "a_line_is_changed_by_its_writer_only",
    "reaction_twice": "a_reaction_counts_once_a_person_and_comes_off",
    "reaction_stays": "a_reaction_counts_once_a_person_and_comes_off",
    "member_pins": "in_a_room_its_owner_pins",
    "unpin_stays": "in_a_room_its_owner_pins",
    "other_takes_back": "a_line_taken_back_leaves_its_tombstone",
    "take_back_keeps_body": "a_line_taken_back_leaves_its_tombstone",
    # 90-MV point 4 (90-ER)
    "member_erase_answered_yes": "a_member_cannot_erase_anothers_line",
    "card_erased": "a_card_about_units_stays",
    "mark_names_the_owner": "an_erased_line_keeps_its_place_and_its_mark",
    "history_keeps_older": "the_word_is_found_by_no_door_here",
    "pin_survives_erase": "the_word_is_found_by_no_door_here",
    "search_finds_erased": "the_word_is_found_by_no_door_here",
    "answer_loses_its_reply": "the_word_is_found_by_no_door_here",
    "copy_keeps_words": "the_word_is_found_by_no_door_there",
    "copy_never_told": "the_word_is_found_by_no_door_there",
    "host_reads_copy_waiting": "the_word_is_found_by_no_door_there",
    "second_erase_answered_yes": "a_second_erase_changes_nothing",
    "erase_twice_moves_mark": "a_second_erase_changes_nothing",
    "preview_keeps_words": "the_last_line_of_an_organizations_room_leaves_its_list",
    "record_keeps_words": "the_tools_record_keeps_no_word",
    "record_empty": "the_tools_record_keeps_no_word",
    # 91-MT group 6: the owner's own key, each door three ways: let through, refused for another reason, refused but done
    "key_act_lets_through": "the_owners_key_does_not_act_in_its_room",
    "key_act_other_words": "the_owners_key_does_not_act_in_its_room",
    "key_act_refused_but_done": "the_owners_key_does_not_act_in_its_room",
    "key_link_lets_through": "the_owners_key_makes_no_link",
    "key_link_other_words": "the_owners_key_makes_no_link",
    "key_link_refused_but_done": "the_owners_key_makes_no_link",
    "key_edit_lets_through": "the_owners_key_does_not_change_its_line",
    "key_edit_other_words": "the_owners_key_does_not_change_its_line",
    "key_edit_refused_but_done": "the_owners_key_does_not_change_its_line",
    # 91-MT group 2: who may not in a room, each door three ways
    **{f"who_{kind}_outside_{way}": "a_person_outside_the_room_neither_acts_nor_links_in_it"
       for kind in ("act", "link") for way in ("lets_through", "other_words", "refused_but_done")},
    **{f"who_{kind}_member_{way}": "a_plain_member_neither_acts_nor_links_nor_takes_a_link_back"
       for kind in ("act", "link", "back") for way in ("lets_through", "other_words", "refused_but_done")},
    **{f"who_join_outside_{way}": "a_person_without_an_invitation_does_not_join_an_invited_room"
       for way in ("lets_through", "other_words", "refused_but_done")},
}


def test_91mt_the_owners_key_is_revoked_and_never_reaches_the_evidence(monkeypatch):
    world = World()
    legs = run_flow(world, monkeypatch, "links")
    assert [k for k in world.keys.values()] == [{"label": k["label"], "revoked": True} for k in world.keys.values()]
    assert len(world.keys) == 1, world.keys
    assert "avreg_" not in repr(legs.evidence), "the key goes into no leg"


def test_91mt_without_a_key_of_the_owners_own_the_key_legs_are_red_and_say_why(monkeypatch):
    legs = run_flow(World(lie="no_key"), monkeypatch, "links")
    for leg in doors.LINK_LEGS[-3:]:
        assert legs.got[leg] is False and "no developer key of the owner's own" in str(legs.evidence[leg]), leg
    assert {k for k, v in legs.got.items() if v is False} == set(doors.LINK_LEGS[-3:])


def test_the_organization_is_removed_also_when_the_flow_breaks_after_making_it(monkeypatch):
    world = World(lie="crash_after_org")
    with pytest.raises(RuntimeError):
        run_flow(world, monkeypatch, "owners")
    assert len(world.orgs) == 1 and [o for o, v in world.orgs.items() if v["open"]] == []


def test_the_invitations_token_never_reaches_the_evidence(monkeypatch):
    world = World()
    legs = run_flow(world, monkeypatch, "owners")
    tokens = [t for t in world.issued_tokens]
    assert tokens, "the flow invited nobody"
    text = repr(legs.evidence)
    assert not any(t in text for t in tokens) and "token" not in text


def test_every_leg_has_a_lie_of_its_own():
    every = set(doors.INVITATION_LEGS) | set(doors.LINK_LEGS) | set(doors.OWNER_LEGS) | set(doors.ERASE_LEGS)
    assert set(LIES.values()) == every, every - set(LIES.values())


# a leg that needs another's outcome: with no far seat there is no copy to read a reply on (90-KL)
NEEDS = {"far_link_refused": {"a_reply_on_the_copy_quotes_its_line"}}
# a leg that reads what another's wrong step left: the waiting member made a moderator accepts as one, not as a member (90-MV)
LEFT_BY = {"waiting_made_moderator": ("an_accepted_invitation_writes_its_line", ["moderator", "active"])}


@pytest.mark.parametrize("lie", sorted(LIES))
def test_each_way_of_being_wrong_turns_its_own_leg_red(monkeypatch, lie):
    leg = LIES[lie]
    legs = run_flow(World(lie=lie), monkeypatch, flow_of(leg))
    assert legs.got.get(leg) is False, (lie, legs.got)
    left = LEFT_BY.get(lie)
    others = {k: v for k, v in legs.got.items() if k != leg and v is False and k not in NEEDS.get(lie, set())
              and not (left and k == left[0])}
    assert others == {}, (lie, others)
    if left:
        assert legs.evidence[left[0]]["seat"] == left[1], (lie, legs.evidence.get(left[0]))
    for needing in NEEDS.get(lie, set()):
        assert "not seated" in json.dumps(legs.evidence.get(needing), default=str), (lie, needing, legs.evidence.get(needing))


PART = {"c": "{conversation_id}", "link": "{link_id}", "m": "{message_id}", "w": "{word}", "org": "{org_id}"}


def test_the_door_is_one_value_and_every_door_is_a_route_of_the_chat_router():
    assert doors.DOOR == "tools"
    from agentvault_registry.routers import chat as chat_router
    from agentvault_registry.routers import notifications as bell_router
    paths = {(m, r.path) for r in chat_router.router.routes for m in getattr(r, "methods", ())}
    paths |= {(m, r.path) for r in bell_router.router.routes for m in getattr(r, "methods", ())}
    for name, (method, path) in doors._ROUTES.items():
        shape = re.sub(r"\{(c|link|m|w|org)\}", lambda m: PART[m.group(1)], path.split("?")[0])
        assert any(m == method and (p == shape or p.endswith(shape.split("/api/v1", 1)[1])) for m, p in paths), (name, method, shape)
    assert doors.TOOL_DOORS <= set(doors._ROUTES), "a door a tool opens is a route too (DOOR = \"route\" sends it there)"


def test_the_room_tools_the_flows_name_are_the_ones_the_server_dispatches():
    import inspect
    named = set(re.findall(r'_tool\(rig, label, "(\w+)"', inspect.getsource(doors._tool_door)))
    assert named == set(ROOM_TOOLS), named
    for name, fn in ROOM_TOOLS.items():
        assert server.TOOL_DISPATCH[f"theprotocol_{name}"] is fn, name


# the route paths of the doors a room tool opens: none of them is asked of the route directly while DOOR is "tools"
TOOL_PATHS = re.compile(r"/api/v1/chat/(rooms(/join|/[0-9a-f-]{36}/(act|join|links(/\w+)?))?|room-links/join|listed-rooms\?.*"
                        r"|conversations/[0-9a-f-]{36}/messages/\w+(/reactions/\w+|/pin|/erase)?)")


def test_every_door_a_room_tool_has_goes_through_the_tool(monkeypatch):
    called, direct = set(), []
    for name in sorted(FLOWS):
        world = World()
        run_flow(world, monkeypatch, name)
        called |= set(world.tools)
        direct += world.direct
    assert called == set(ROOM_TOOLS), called
    assert direct and not [x for x in direct if TOOL_PATHS.fullmatch(x[1])], [x for x in direct if TOOL_PATHS.fullmatch(x[1])]


def test_the_record_lists_every_tool_the_erase_flow_reads_through():
    """90-MV point 4: the record's word rule (mcp/audit_words.ROOM_TOOLS) holds every tool the erase flow calls with a room's
    words in its question or its answer. Red until 90-ER and 90-MY are joined with the four reading tools listed."""
    called = {f"theprotocol_{t}" for t in ("changeChatMessage", *READ_TOOLS)}
    assert sorted(called - audit_words.ROOM_TOOLS) == []
