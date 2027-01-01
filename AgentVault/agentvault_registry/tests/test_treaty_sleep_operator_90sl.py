"""90-SL, the operator's evening: the pieces a run of kind "operator" leaves before the operator sleeps, what it does on the parent
meanwhile, how it looks after the waking and how it ends (federation_suite/treaty/sleep.py), against a scripted parent (A) and operator (B).

The scripted pair answers in the product's own words: a room line written on A while B sleeps waits in A's outbox and reaches B's copy
after the waking, in the host's order; a delegation withdrawn at A while B sleeps is refused at its first use at B (B asks its issuer); the
ledgers know no partner after the stop until the registry tells them again, so the first payment each way is refused for a while and then
arrives once with the same key. One lie at a time must turn its own row's words. The payment to the operator is pressed only after the one
to the parent came through or passed its limit, and counts from its own first press.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import relation as R
from agentvault_registry.api_tests.federation_suite.treaty import sleep as S
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer

T0 = datetime(2026, 12, 30, 6, 3, 0, tzinfo=timezone.utc)       # the doors answered
LEFT_AT = T0 - timedelta(hours=10)
STOP = LEFT_AT + timedelta(minutes=30)
WORD = "quietlark"
PIECES = S.OPERATOR_PIECES
WITHIN = {"room_lines": 3600, "delegation": 60, "first_to_parent": 300, "first_to_operator": 300}
OP = {"kind": S.OPERATOR}


class World:
    def __init__(self, lie: str = "", *, heal_s: float = 40.0, line_s: float = 30.0, left_at: datetime = LEFT_AT):
        self.lie, self.heal_s, self.line_s = lie, heal_s, line_s
        self.now = left_at
        self.asleep = False
        self.woke_at: Optional[datetime] = None
        self.n = 0
        self.balance: Dict[str, Decimal] = {}
        self.creds: Dict[str, str] = {}
        self.keys: Dict[str, str] = {}
        self.presses: List[str] = []                 # "A" or "B": who pressed a first payment, in order
        self.rooms: Dict[str, List[Dict[str, Any]]] = {}   # conversation id -> its lines (A's room and B's copy)
        self.copy_of: Dict[str, str] = {}            # A's room -> B's copy
        self.outbox: List[Dict[str, Any]] = []       # lines A owes B's copy
        self.host_seq = 0
        self.may_delegate: set = set()
        self.grants: Dict[str, Dict[str, Any]] = {}
        self.uses: int = 0
        self.archived: List[str] = []
        self.calls: List[str] = []

    async def sleep(self, s: float) -> None:
        self.now += timedelta(seconds=s)

    def clock(self) -> datetime:
        return self.now

    def wake(self) -> None:
        self.asleep, self.woke_at = False, self.now

    def healed(self) -> bool:
        return self.lie != "never_heals" and self.woke_at is not None and self.now >= self.woke_at + timedelta(seconds=self.heal_s)

    def tick(self) -> None:
        if self.asleep or self.woke_at is None or self.now < self.woke_at + timedelta(seconds=self.line_s) or self.lie == "line_lost":
            return
        for line in self.outbox:
            copy = self.rooms[self.copy_of[line["room"]]]
            row = dict(line["row"])
            if self.lie == "out_of_order":
                row["host_seq"] = 0          # B's copy numbers it before the two lines written earlier
            copy.append(row)
            if self.lie == "line_twice":
                copy.append(dict(row))
        self.outbox = []

    def post(self, room: str, body: str) -> None:
        self.host_seq += 1
        row = {"kind": "text", "body": body, "host_seq": self.host_seq, "seq": self.host_seq}
        self.rooms[room].append(row)
        if room in self.copy_of:
            if self.asleep or self.lie == "room_dead":
                self.outbox.append({"room": room, "row": row}) if self.lie != "room_dead" else None
            else:
                self.rooms[self.copy_of[room]].append(dict(row))


class Side:
    def __init__(self, world: World, key: str):
        self.world, self.key = world, key
        self.owner, self.agent_label, self.rig = None, f"sandbox-{key}", None
        self.base_url = f"https://registry-{key.lower()}.test"

    def down(self) -> bool:
        return self.key == "B" and self.world.asleep

    async def new_agent(self, tag, fund=None, credentials=None) -> Actor:
        w = self.world
        w.n += 1
        did = f"did:{self.key}:{w.n}"
        w.balance[did] = Decimal(fund or 0)
        cid, sec = f"cid-{w.n}", f"sec-{w.n}-secret"
        w.creds[cid] = did
        if credentials:
            credentials(did, cid, sec)
        return Actor(self.key, did, f"jwt-{did}", tag)

    async def balance(self, who: Actor) -> Decimal:
        if self.down():
            raise RuntimeError("B does not answer")
        self.world.tick()
        return self.world.balance[who.did]

    async def delta(self) -> Optional[float]:
        return None if self.down() else 0.0

    async def tool(self, name: str, args: Dict[str, Any], **kw):
        w = self.world
        if self.down():
            return None, "B does not answer"
        if name == "getAgentToken":
            did = w.creds.get(args["client_id"])
            return ({"access_token": f"jwt-{did}"}, None) if did else (None, "invalid client")
        raise AssertionError(name)

    async def rest(self, method, path, *, body=None, params=None, jwt=None, headers=None) -> Answer:
        w = self.world
        w.tick()
        w.calls.append(f"{self.key} {method} {path}")
        me = (jwt or "")[len("jwt-"):]
        if self.down():
            return Answer(-1, "B does not answer")
        if path == "/.well-known/registry-card.json":
            return Answer(200, "card", {"identity": {"public_url": self.base_url}, "software_version": "v0691-cut2"})
        if path == "/api/v1/teg/cross-registry-transfer":
            w.presses.append(self.key)
            key = headers["Idempotency-Key"]
            if w.keys.get(key) == "paid":
                return Answer(200, "the same answer as before", {"status": "completed"})
            if not w.healed():
                return Answer(503, "the ledger knows no partner for it now: nothing moved")
            w.keys[key] = "paid"
            w.balance[me] -= Decimal(body["amount"])
            w.balance[body["receiver_did"]] += Decimal(body["amount"]) * (2 if w.lie == "pays_twice" else 1)
            return Answer(200, "sent", {"status": "completed"})
        if path == "/api/v1/chat/rooms" and method == "POST":
            assert self.key == "A" and body["join_rule"] == "anyone" and WORD in body["title"], body
            rid = f"room_{len(w.rooms) + 1}"
            w.rooms[rid] = []
            return Answer(201, "room", {"conversation_id": rid, "address": f"room:{rid}@https://registry-a.test"})
        if path == "/api/v1/chat/rooms/join":
            assert self.key == "B"
            rid = body["address"].split(":")[1].split("@")[0]
            cid = f"copy_{rid}"
            w.rooms[cid], w.copy_of[rid] = [dict(r) for r in w.rooms[rid]], cid
            return Answer(200, "joined", {"conversation_id": cid})
        if path.startswith("/api/v1/chat/conversations/") and path.endswith("/messages"):
            conv = path.split("/")[5]
            if method == "GET":
                assert params == {"limit": 40}, params
                rows = [{"kind": "system", "body": "someone joined (line sleep-00000000000000000000)", "host_seq": 0}] + w.rooms[conv]
                return Answer(200, "page", {"conversation_id": conv, "messages": list(reversed(rows))})
            assert WORD in body["body"] and body["client_ref"] in body["body"], body
            if self.key == "A":
                w.post(conv, body["body"])
            else:
                host = next(r for r, c in w.copy_of.items() if c == conv)
                w.post(host, body["body"])
            return Answer(201, "posted", {"message": {"client_ref": body["client_ref"]}})
        if path.startswith("/api/v1/chat/rooms/") and path.endswith("/act"):
            w.archived.append(path.split("/")[5])
            return Answer(200, "archived", {"ok": True})
        if path.startswith("/api/v1/agents/") and path.endswith("/authz") and method == "PUT":
            assert jwt == "jwt-person-of-A" and body == {"delegate_enabled": True}, (jwt, body)
            w.may_delegate.add(path.split("/")[4])
            return Answer(200, "authz", {"effective_permissions": ["a2a.pay", "authz.delegate", "reputation.signal"]})
        if path == "/api/v1/agents/delegate-cross-registry" and method == "POST":
            assert me in w.may_delegate and body["permissions"] == ["reputation.signal"], body
            assert body["delegate_registry_url"] == "https://registry-b.test", body
            cred = f"cred_{len(w.grants) + 1}"
            ttl = timedelta(seconds=60) if w.lie == "lapses" else timedelta(hours=body["ttl_hours"])
            w.grants[cred] = {"issuer": me, "delegate": body["delegate_did"], "revoked": False, "expires": w.now + ttl}
            return Answer(200, "issued", {"ok": True, "credential_id": cred, "expires_at": (w.now + ttl).isoformat()})
        if path == "/api/v1/agents/delegate-cross-registry" and method == "GET":
            return Answer(200, "mine", {"delegations": [
                {"credential_id": c, "state": "revoked" if g["revoked"] and w.lie != "record_lost" else "active",
                 "revoke_delivery": "delivered" if g["revoked"] else None}
                for c, g in w.grants.items() if g["issuer"] == me]})
        if path.startswith("/api/v1/agents/delegate-cross-registry/") and method == "DELETE":
            if w.lie == "not_withdrawn":
                return Answer(500, "the withdrawal was not recorded")
            w.grants[path.split("/")[-1]]["revoked"] = True
            return Answer(200, "withdrawn", {"ok": True, "delivery": "queued"})
        if path == "/api/v1/agents/act-token":
            assert self.key == "B"
            g = next(g for g in w.grants.values() if g["delegate"] == me and body["act_as"] == f"agent:{g['issuer']}")
            w.uses += 1
            if w.lie == "refused_before":
                return Answer(403, "No live delegation grant")
            if w.lie == "undecided_once" and w.woke_at is not None and w.uses == 2:
                return Answer(502, "the issuer's registry did not answer")
            if g["revoked"] and w.lie != "accepted_after":
                return Answer(403, "the issuer says this delegation is revoked")
            return Answer(200, "act key", {"access_token": "act-secret-key", "act_as": body["act_as"]})
        raise AssertionError(f"{self.key} {method} {path}")


@pytest.fixture(autouse=True)
def retired(monkeypatch):
    async def jwt(side):
        return f"jwt-person-of-{side.key}"
    monkeypatch.setattr(S, "developer_jwt", jwt)
    done: List[tuple] = []

    async def retire(rig, label, did):
        done.append((label, did))
        return None, None
    monkeypatch.setattr(S.throwaways, "retire", retire)
    return done


def make(w: World, folder) -> S.Ctx:
    return S.Ctx(Side(w, "A"), Side(w, "B"), store=S.Store(str(folder / "store" / "parties.json")), sleep=w.sleep, now=w.clock)


def run(coro):
    return asyncio.run(coro)


def leave_all(ctx: S.Ctx) -> Dict[str, Any]:
    return {p: run(S.run_phase("leave", {"piece": p, "word": WORD, **OP}, ctx=ctx))["refs"] for p in PIECES}


def through_the_sleep(w: World, ctx: S.Ctx, refs, acts=S.OPERATOR_ACTS):
    w.now = STOP
    w.asleep = True
    w.now += timedelta(minutes=20)
    record = [{"act": a, **run(S.run_phase("meanwhile", {"act": a, "refs": refs, "word": WORD, **OP}, ctx=ctx))} for a in acts]
    w.now = T0
    w.wake()
    return record


def sleep_of(stopped=STOP):
    return {"stopped_at": S.iso(stopped), "start_at": S.iso(T0 - timedelta(minutes=2)), "doors_at": S.iso(T0)}


def look(ctx: S.Ctx, refs, record, within=WITHIN):
    return run(S.run_phase("look", {"refs": refs, "sleep": sleep_of(), "acts": record, "within": within, "word": WORD, **OP}, ctx=ctx))


def rows_after(w: World, folder, start_late: float = 0.0, **kw):
    ctx = make(w, folder)
    refs = leave_all(ctx)
    record = through_the_sleep(w, ctx, refs, **kw)
    w.now += timedelta(seconds=start_late)
    return look(ctx, refs, record)["rows"], refs, ctx


GOOD = {"room_lines": S.THERE_IN_ORDER, "delegation": S.REFUSED_FIRST, "first_to_parent": S.ARRIVED_ONCE, "first_to_operator": S.ARRIVED_ONCE}


# -- the two registries ---------------------------------------------------------------------------------------------------------------
def card(name, td, url, root="sandbox-a.theprotocol.cloud"):
    return {"identity": {"registry_name": name, "trust_domain": td, "public_url": url}, "federation": {"licence": {"network": root}}}


PARENT = card("Sandbox Beta", "sandbox-b.theprotocol.cloud", "https://sandbox-b.theprotocol.cloud")
OPERATOR = card("sbxbetaop", "sandbox-b.theprotocol.cloud", "https://sbxbetaop.op.theprotocol.cloud")
TESTS = ["sandbox-a.theprotocol.cloud"]


def test_the_evening_runs_only_between_a_test_network_and_its_own_operator():
    ok, why = R.operator_of(PARENT, OPERATOR, TESTS)
    assert ok and "sbxbetaop runs in sandbox-b.theprotocol.cloud" in why, why
    other_frame = card("Sandbox Alpha", "sandbox-a.theprotocol.cloud", "https://sandbox-a.theprotocol.cloud")
    for a, b, roots, said in (
            (PARENT, other_frame, TESTS, "not in the first's"),                       # another frame of the network, not an operator
            (PARENT, OPERATOR, ["eu.theprotocol.cloud"], "not a test root"),           # never on production
            (PARENT, PARENT, TESTS, "name one registry"),
            (OPERATOR, PARENT, TESTS, "not the network's own registry"),              # the operator as A
            (PARENT, card("sbxbetaop", "sandbox-b.theprotocol.cloud", "https://x.test", root="nt.test"), TESTS + ["nt.test"], "not one network"),
            (PARENT, {"identity": {}}, TESTS, "not one network")):
        ok, why = R.operator_of(a, b, roots)
        assert not ok and said in why, (said, why)


@pytest.mark.parametrize("phase, payload, said", [
    ("leave", {"piece": "room_lines", "word": WORD}, "belongs to the operator's evening, not to a run of kind short"),
    ("leave", {"piece": "payment_asleep", "word": WORD, **OP}, "belongs to a treaty run, not to a run of kind operator"),
    ("meanwhile", {"act": "delegation_withdrawn", "refs": {}, "kind": "short", "word": WORD}, "belongs to the operator's evening"),
    ("meanwhile", {"act": "payment_pressed", "refs": {}, "word": WORD, **OP}, "belongs to a treaty run"),
    ("end", {"piece": "first_to_parent", "refs": {}, "word": WORD, "kind": "long"}, "belongs to the operator's evening"),
    ("look", {"refs": {"delegation": {}, "notices": {}}, "sleep": {}, **OP}, "notices belongs to a treaty run"),
])
def test_a_piece_or_act_of_the_other_kind_of_run_is_refused_before_anything_runs(tmp_path, phase, payload, said):
    w = World()
    with pytest.raises(ValueError, match=said):
        run(S.run_phase(phase, payload, ctx=make(w, tmp_path)))
    assert w.calls == [] and w.n == 0


# -- leave ----------------------------------------------------------------------------------------------------------------------------
def test_no_reference_carries_a_sign_in_a_token_or_an_act_key(tmp_path):
    w = World()
    rows, refs, ctx = rows_after(w, tmp_path)
    text = json.dumps(refs) + json.dumps(rows)
    assert "secret" not in text and "jwt-" not in text and "act-secret" not in json.dumps(ctx.store.load())
    assert refs["first_to_parent"]["payer_side"] == "B" and refs["first_to_operator"]["payer_side"] == "A"
    assert refs["delegation"]["before"] == "HTTP 200" and len(refs["room_lines"]["lines"]) == 2


@pytest.mark.parametrize("lie, piece, said", [
    ("room_dead", "room_lines", "did not stand in both copies"),
    ("refused_before", "delegation", "did not let the delegate act on it before the stop"),
])
def test_a_piece_that_does_not_work_before_the_stop_is_never_left(tmp_path, lie, piece, said):
    with pytest.raises(RuntimeError, match=said):
        run(S.run_phase("leave", {"piece": piece, "word": WORD, **OP}, ctx=make(World(lie), tmp_path)))


# -- look -----------------------------------------------------------------------------------------------------------------------------
def test_after_the_waking_every_operator_piece_reads_its_good_words_on_both_sides(tmp_path):
    rows, refs, ctx = rows_after(World(), tmp_path)
    assert {k: (r.get("word_a"), r.get("word_b")) for k, r in rows.items()} == {k: (g, g) for k, g in GOOD.items()}, rows
    assert all(r["measured"] and r.get("through_at") and r.get("once") is not False for r in rows.values()), rows


def test_the_payment_to_the_operator_is_pressed_only_after_the_one_to_the_parent_and_counts_from_its_own_first_press(tmp_path):
    w = World(heal_s=200)
    rows, refs, ctx = rows_after(w, tmp_path)
    first_a = w.presses.index("A")
    assert set(w.presses[:first_a]) == {"B"} and len(w.presses[:first_a]) > 1, w.presses      # the same key, again and again
    up, down = rows["first_to_parent"], rows["first_to_operator"]
    assert down["due_at"] == up["through_at"], (up, down)          # pressed in the round the payment to the parent came through
    assert "pressed 1 time(s)" in down["detail"] and up["word_b"] == down["word_a"] == S.ARRIVED_ONCE


def test_a_refusal_that_stays_is_said_with_its_words_and_the_payment_to_the_operator_is_pressed_after_the_limit(tmp_path):
    w = World("never_heals")
    rows, refs, ctx = rows_after(w, tmp_path)
    up, down = rows["first_to_parent"], rows["first_to_operator"]
    assert up["word_b"].startswith("refused: HTTP 503") and up["word_a"] == "nothing arrived yet" and not up.get("through_at"), up
    assert S.parse_ts(up["absent_at"]) > T0 + timedelta(seconds=300), up
    assert down["word_a"].startswith("refused: HTTP 503") and S.parse_ts(down["due_at"]) > T0 + timedelta(seconds=300), down


@pytest.mark.parametrize("lie, key, word_a, word_b", [
    ("line_lost", "room_lines", S.THERE_IN_ORDER, S.WAITING),
    ("line_twice", "room_lines", S.THERE_IN_ORDER, "the line written while it slept stands there 2 times"),
    ("out_of_order", "room_lines", S.THERE_IN_ORDER, "not in the host's order: 3, 1, 2"),
    ("accepted_after", "delegation", S.REFUSED_FIRST, S.ACCEPTED_AFTER),
    ("record_lost", "delegation", "the issuer's record reads active", S.REFUSED_FIRST),
])
def test_one_lie_turns_its_own_rows_words(tmp_path, lie, key, word_a, word_b):
    rows, _, _ = rows_after(World(lie), tmp_path)
    assert (rows[key]["word_a"], rows[key]["word_b"]) == (word_a, word_b), rows[key]
    for other, good in GOOD.items():
        if other != key:
            assert (rows[other]["word_a"], rows[other]["word_b"]) == (good, good), (other, rows[other])


def test_a_line_there_twice_is_never_once_and_a_payment_paid_twice_neither(tmp_path):
    rows, _, _ = rows_after(World("line_twice"), tmp_path)
    assert rows["room_lines"]["once"] is False
    rows, _, _ = rows_after(World("pays_twice"), tmp_path)
    assert rows["first_to_parent"]["once"] is False and rows["first_to_operator"]["once"] is False


@pytest.mark.parametrize("lie, said", [
    ("not_withdrawn", "the delegation was not withdrawn at A while it slept (A answered 500"),
    ("lapses", "the delegation lapsed at"),
])
def test_a_delegation_not_withdrawn_or_lapsed_is_not_measured_and_says_why(tmp_path, lie, said):
    rows, _, _ = rows_after(World(lie), tmp_path)
    assert rows["delegation"]["measured"] is False and said in rows["delegation"]["why"], rows["delegation"]


def test_a_first_use_b_did_not_decide_is_asked_again_and_the_act_key_is_never_kept(tmp_path):
    w = World("undecided_once")
    rows, refs, ctx = rows_after(w, tmp_path)
    assert (rows["delegation"]["word_a"], rows["delegation"]["word_b"]) == (S.REFUSED_FIRST, S.REFUSED_FIRST), rows["delegation"]
    assert w.uses == 3 and "act-secret" not in json.dumps(rows)


def test_a_look_that_begins_past_the_limit_does_not_watch_the_first_payment(tmp_path):
    rows, _, _ = rows_after(World(), tmp_path, start_late=400)
    assert rows["first_to_parent"]["measured"] is False and "look began 400 s after the doors" in rows["first_to_parent"]["why"]


def test_no_line_written_while_it_slept_is_not_measured(tmp_path):
    rows, _, _ = rows_after(World(), tmp_path, acts=("delegation_withdrawn",))
    assert rows["room_lines"]["measured"] is False and "no line was written on A while it slept" in rows["room_lines"]["why"]


# -- end ------------------------------------------------------------------------------------------------------------------------------
def end(ctx, piece, refs):
    return run(S.run_phase("end", {"piece": piece, "refs": refs, "word": WORD, **OP}, ctx=ctx))


def test_end_archives_the_room_withdraws_a_live_delegation_and_retires_each_role_on_its_own_side(tmp_path, retired):
    w = World()
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)                   # never slept: nothing withdrawn, nothing paid
    said = {p: end(ctx, p, refs[p]) for p in PIECES}
    assert w.archived == [refs["room_lines"]["room"]] and all(g["revoked"] for g in w.grants.values()), said
    assert said["delegation"]["did"] == [f"the delegation {refs['delegation']['credential']} withdrawn"]
    sides = {did: label for label, did in retired}
    assert sides[refs["first_to_parent"]["payer"]] == "sandbox-B" and sides[refs["first_to_parent"]["payee"]] == "sandbox-A"
    assert sides[refs["delegation"]["delegate"]] == "sandbox-B" and sides[refs["room_lines"]["host"]] == "sandbox-A"
    assert len(retired) == 8 and ctx.store.load()["agents"] == {}


def test_end_keeps_a_payment_that_is_between_the_two_ledgers_and_retires_nobody(tmp_path, retired):
    w = World()
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)
    w.balance[refs["first_to_parent"]["payer"]] -= Decimal("1")          # paid at B, not arrived at A
    with pytest.raises(RuntimeError, match="first_to_parent: the payer paid 1, the payee got 0: it is under way"):
        end(ctx, "first_to_parent", refs["first_to_parent"])
    assert retired == []


def test_end_keeps_a_delegation_it_could_not_withdraw(tmp_path, retired):
    w = World("not_withdrawn")
    ctx = make(w, tmp_path)
    refs = leave_all(ctx)
    with pytest.raises(RuntimeError, match="reads active and could not be withdrawn: HTTP 500"):
        end(ctx, "delegation", refs["delegation"])
    assert retired == []


# -- the stack's table ----------------------------------------------------------------------------------------------------------------
OP_TABLE = {"room_lines": (("there once, in order",), ("waiting",)), "delegation": (("refused at its first use",), None),
            "first_to_parent": (("arrived once",), None), "first_to_operator": (("arrived once",), None)}


def test_the_operator_pieces_acts_and_words_are_the_ones_the_stacks_table_reads():
    assert [k for k in S.LEAVE if k in S.OPERATOR_PIECES] == list(OP_TABLE) == list(S.OPERATOR_PIECES)
    assert [a for a in S.ACTS if a in S.OPERATOR_ACTS] == ["room_line_written", "delegation_withdrawn"]
    assert {S.THERE_IN_ORDER, S.WAITING, S.REFUSED_FIRST, S.ARRIVED_ONCE} == {w for g, t in OP_TABLE.values() for w in g + (t or ())}
    assert all(hasattr(S.Looker, k) for k in OP_TABLE)


# ── the acts run while the other side answers nothing (30 December, the first live sleep) ────────


def _cards(monkeypatch, a_root="sandbox-a.theprotocol.cloud"):
    """A's card answers, B's does not: B is off. What the sides' builder reads."""
    from agentvault_registry.api_tests.federation_suite.treaty import runner
    from agentvault_registry.services import mcp_tester_targets as tt

    async def read(side):
        return card("Sandbox A", "sandbox-a.theprotocol.cloud", "https://sandbox-a.theprotocol.cloud", a_root) if side.key == "A" else None
    monkeypatch.setattr(runner, "_card", read)
    monkeypatch.setattr(tt, "test_genesis_domains", lambda: ["sandbox-a.theprotocol.cloud"])


@pytest.mark.parametrize("kind", ["operator", "short"])
async def test_an_act_runs_while_the_other_side_is_off(monkeypatch, kind):
    _cards(monkeypatch)
    act = "room_line_written" if kind == "operator" else "order_accepted"

    async def fake(ctx, refs):
        return {"awake": ctx.a.name, "other": ctx.b.key}
    monkeypatch.setitem(S.ACTS, act, fake)
    got = await S.run_phase("meanwhile", {"kind": kind, "act": act, "word": "abcdefgh", "refs": {}})
    assert got == {"awake": "Sandbox A", "other": "B"}


@pytest.mark.parametrize("kind", ["operator", "short"])
async def test_no_act_on_a_network_that_is_not_a_test_one(monkeypatch, kind):
    _cards(monkeypatch, a_root="theprotocol.cloud")
    act = "room_line_written" if kind == "operator" else "order_accepted"
    with pytest.raises(RuntimeError, match="test root"):
        await S.run_phase("meanwhile", {"kind": kind, "act": act, "word": "abcdefgh", "refs": {}})


@pytest.mark.parametrize("phase", ["leave", "look", "end"])
async def test_every_other_phase_still_asks_both_cards(monkeypatch, phase):
    _cards(monkeypatch)
    payload = {"kind": "operator", "word": "abcdefgh", "piece": "room_lines", "refs": {}}
    with pytest.raises(RuntimeError, match="public card could not be read"):
        await S.run_phase(phase, payload)
