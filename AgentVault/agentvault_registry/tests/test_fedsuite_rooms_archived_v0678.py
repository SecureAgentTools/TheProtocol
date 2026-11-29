"""V0678 78-RM (Guild gwo_0ec1c35b2eebd72643605123): the federation suite's room flows archive the rooms they open.

V0677's federation suite on the sandbox pair (run c57cc258486e40c0): the chat federation flows open rooms as Sandbox Alpha's
admin and never archive them. 20 piled up from 11-08 and reached the cap of 20 open rooms per owner (409 "you own 20 open
rooms here"), and five flows stopped at their first step. Every flow's own check, the_flow_removed_what_it_made, read green
the whole time: _cleanup removed agents, webhooks and the flow's own developers, and knew nothing of rooms.

Driven through the suite's own helpers (_run, _cleanup, the rooms module's _open, the mTLS rule module's _open_room) against a
fake frame that keeps rooms as the registry does: an open room counts against its owner's 20, an archive of an archived room is
409, a closed room reads 404.
  - a flow that opens rooms leaves none open, run 21 times in a row (the 21st open is where V0677's run stopped);
  - a room the flow archived itself, or closed, counts as removed;
  - a room the cleanup cannot archive fails the_flow_removed_what_it_made, naming it;
  - a room opened by the flow's own developer is archived as that developer, before the developer is retired;
  - every suite module that opens a room notes it for the cleanup.
"""
from __future__ import annotations

import asyncio
import pathlib
import re
import uuid

from agentvault_registry.api_tests.federation_suite.tests import test_chat_g1_federation as g1
from agentvault_registry.api_tests.federation_suite.tests import test_chat_rooms_federation as rooms_mod
from agentvault_registry.api_tests.federation_suite.tests import test_chat_rooms_mtls_rule_federation as mtls_mod

CAP = 20


class _Frame:
    """One registry's rooms, as chat_rooms keeps them."""

    def __init__(self):
        self.rooms = {}            # conv -> {"owner", "archived", "closed"}
        self.calls = []            # (who, method, endpoint, action)
        self.refuse_archive = set()

    def open_by(self, owner):
        return [c for c, r in self.rooms.items() if r["owner"] == owner and not r["archived"] and not r["closed"]]

    def handle(self, who, method, endpoint, body):
        action = (body or {}).get("action")
        self.calls.append((who, method, endpoint, action))
        if method == "POST" and endpoint == "/api/v1/chat/rooms":
            if len(self.open_by(who)) >= CAP:
                return 409, {"detail": f"you own {CAP} open rooms here, the most one owner may ({CAP}); archive one you no longer use"}
            conv = str(uuid.uuid4())
            self.rooms[conv] = {"owner": who, "archived": False, "closed": False}
            return 201, {"conversation_id": conv, "address": f"room:{conv}@https://sandbox-a.example"}
        m = re.fullmatch(r"/api/v1/chat/rooms/([0-9a-f-]{36})(/act|/close)?", endpoint)
        if not m or m.group(1) not in self.rooms:
            return 404, {"detail": "no such room"}
        room = self.rooms[m.group(1)]
        if room["closed"]:
            return 404, {"detail": "no such room"}
        if room["owner"] != who:
            return 403, {"detail": "only the owner may"}
        if method == "GET" and m.group(2) is None:
            return 200, {"conversation_id": m.group(1), "archived": room["archived"]}
        if method == "POST" and m.group(2) == "/close":
            room["closed"] = True
            return 200, {"closed": True}
        if method == "POST" and m.group(2) == "/act" and action == "archive":
            if m.group(1) in self.refuse_archive:
                return 503, {"detail": "the room could not be archived"}
            if room["archived"]:
                return 409, {"detail": "this room is already archived"}
            room["archived"] = True
            return 200, {"ok": True}
        if method == "POST" and m.group(2) == "/act" and action == "unarchive":
            room["archived"] = False
            return 200, {"ok": True}
        return 422, {"detail": "not modelled"}


class _Client:
    def __init__(self, rig, label):
        self.rig, self.label = rig, label

    async def _ensure_jwt(self):
        return f"jwt:{self.label}"

    async def call(self, tool, args, timeout=60):
        if tool != "adminRequest":
            return {"status_code": 200, "response": {}}
        base = self.label.replace("-admin", "")
        who = args.get("developer_jwt") or f"admin:{base}"
        st, resp = self.rig.frames[base].handle(who, args["method"], args["endpoint"], args.get("body"))
        return {"status_code": st, "response": resp}


class _Rig:
    def __init__(self):
        self.frames = {"sandbox-A": _Frame(), "sandbox-B": _Frame()}

    def mcp(self, label):
        return _Client(self, label)


def _flow(rig, opened):
    """A flow body that opens two rooms on A the way the room flows do, and returns."""
    async def body(legs, made, hooks):
        for rule in ("anyone", "request"):
            room = await rooms_mod._open(rig, legs, rule)
            if room:
                opened.append(room["conversation_id"])
    return body


def _run(rig, body, planned=("the_room_opens_on_a",), owners=False):
    return asyncio.run(g1._run(rig, list(planned), "a room flow", body, owners=owners))


def test_a_room_flow_leaves_no_open_room_behind_run_after_run():
    rig, opened = _Rig(), []
    for i in range(CAP + 1):
        res = _run(rig, _flow(rig, opened))
        assert res.passed, f"run {i + 1}: {res.failure_detail}"
    a = rig.frames["sandbox-A"]
    assert len(opened) == 2 * (CAP + 1)
    assert a.open_by("admin:sandbox-A") == [], "rooms of the suite left open"
    assert all(a.rooms[c]["archived"] for c in opened)


def test_a_room_the_flow_archived_or_closed_itself_counts_as_removed():
    rig = _Rig()

    async def body(legs, made, hooks):
        one = await rooms_mod._open(rig, legs, "anyone")
        two = await rooms_mod._open(rig, legs, "anyone")
        await rooms_mod._api(rig, g1._A, "POST", f"/api/v1/chat/rooms/{one['conversation_id']}/act", {"action": "archive"})
        await rooms_mod._api(rig, g1._A, "POST", f"/api/v1/chat/rooms/{two['conversation_id']}/close")
    res = _run(rig, body)
    assert res.passed, res.failure_detail
    assert res.last_state["legs"]["the_flow_removed_what_it_made"] is True


def test_a_room_the_cleanup_cannot_archive_fails_the_flow_by_name():
    rig = _Rig()
    stuck = []

    async def body(legs, made, hooks):
        room = await rooms_mod._open(rig, legs, "anyone")
        stuck.append(room["conversation_id"])
        rig.frames["sandbox-A"].refuse_archive.add(room["conversation_id"])
    res = _run(rig, body)
    assert not res.passed
    assert res.last_state["legs"]["the_flow_removed_what_it_made"] is False
    left = res.last_state["evidence"]["the_flow_removed_what_it_made"]["left"]
    assert any(stuck[0] in x and "sandbox-A" in x for x in left), left


def test_a_room_of_the_flows_own_developer_is_archived_as_it_before_it_is_retired():
    rig = _Rig()
    own_label = "sandbox-A~m1"

    async def body(legs, made, hooks):
        room = await mtls_mod._open_room(rig, legs, own_label)
        assert room
    res = _run(rig, body)
    assert res.passed, res.failure_detail
    a = rig.frames["sandbox-A"]
    assert a.open_by(f"jwt:{own_label}") == []
    archive_calls = [c for c in a.calls if c[3] == "archive"]
    assert archive_calls and all(c[0] == f"jwt:{own_label}" for c in archive_calls)


def test_every_suite_module_that_opens_a_room_notes_it():
    tests_dir = pathlib.Path(g1.__file__).parent
    openers = []
    for f in sorted(tests_dir.glob("*.py")):
        src = f.read_text(encoding="utf-8")
        if re.search(r'"POST",\s*"/api/v1/chat/rooms"\s*,', src):
            openers.append(f.name)
            assert "_note_room(" in src, f"{f.name} opens a room and never notes it for the cleanup"
    assert {"test_chat_rooms_federation.py", "test_chat_rooms_mtls_rule_federation.py"} <= set(openers), openers
