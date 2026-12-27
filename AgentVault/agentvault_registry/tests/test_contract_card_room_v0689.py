"""V0689 89-OC: a contract's card in a chat. Where it stands (the room the offer names, else the two sides' direct chat, else
nowhere), that every step keeps the one card current and says whom it names, and that no card appears for a contract offered before
this release or for a Guild order's contract."""
import asyncio
import contextlib
import datetime
import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import event, select, text

from agentvault_registry import database, models
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import contract_live_card as live
from agentvault_registry.services import contract_settlement as settlement
from tests._sqlite_db import sqlite_db

CLIENT, PROVIDER = "did:theprotocol:a:client", "did:theprotocol:a:provider"
CID = "ctr_0123456789abcdef"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def env(monkeypatch):
    tables = (models.Developer, models.Agent, models.AgentCard, models.Conversation, models.ConversationParticipant, models.ChatMessage,
              models.ChatMessageEdit, models.ChatReaction, models.ChatPin, models.ChatFederationOutbox, models.ChatRoomBan, models.ChatBlock, models.ChatCardUpdate,
              models.Organization, models.OrganizationMember,
              models.Contract, models.ContractMilestone)
    shared = sqlite_db(*tables)
    shared.sync.get_bind().raw_connection().driver_connection.create_function(       # Postgres's now()
        "now", 0, lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(sep=" "))
    shared.sync.get_bind().raw_connection().driver_connection.create_function(       # and its GREATEST()
        "GREATEST", -1, lambda *values: max(v for v in values if v is not None))
    def in_sqlite(conn, cur, statement, params, ctx_, many):
        statement = statement.replace("CAST(? AS JSONB)", "?")        # it would read the JSON as a number
        statement = statement.replace("terms, amount, due_at)", "terms, amount, due_at, status)").replace(
            "VALUES (?,?,?,?,?,?,?)", "VALUES (?,?,?,?,?,?,?,'pending')") if "INSERT INTO contract_milestones" in statement \
            and "status" not in statement else statement              # the column's default is Postgres's own (mig)
        if "= ANY(?)" in statement:
            statement = statement.replace("= ANY(?)", "IN (SELECT value FROM json_each(?))")
            params = tuple(json.dumps(p) if isinstance(p, list) else p for p in params)
        if isinstance(params, tuple):                                  # SQLite binds no Decimal
            params = tuple(float(p) if isinstance(p, Decimal) else p for p in params)
        return statement, params

    event.listen(shared.sync.get_bind(), "before_cursor_execute", in_sqlite, retval=True)
    # read by the unread count, added by a migration and not mapped by the model
    shared.sync.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled BOOLEAN NOT NULL DEFAULT 1"))
    # SQLite numbers only an INTEGER key by itself; the model's is a BIGINT
    shared.sync.execute(text("CREATE TABLE contract_events (id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id TEXT, seq INTEGER, "
                             "event_type TEXT, actor_did TEXT, payload TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"))

    @contextlib.asynccontextmanager
    async def ctx():
        yield shared

    async def no_lock(db, cid):                      # an advisory lock is Postgres's own
        return None

    monkeypatch.setattr(database, "get_db_context", ctx)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(live, "_lock", no_lock)
    monkeypatch.setattr(live, "refresh_soon", lambda *a: None)          # each test says itself when the card is rendered
    shared.add(models.Developer(id=6, name="d", email="d@example.test", hashed_password="x"))
    for i, (did, name) in enumerate(((CLIENT, "Mara's Stall"), (PROVIDER, "Quill and Bench"))):
        shared.add(models.Agent(did=did, client_id=f"c{i}", hashed_client_secret="x", creator_developer_id=6, status="active"))
        shared.add(models.AgentCard(id=uuid.uuid4(), developer_id=6, card_data={}, name=name, agent_did=did))
    shared.sync.commit()
    return ctx


async def room(db, *members) -> str:
    conv = models.Conversation(kind="room", title="Catalogue", created_by_ptype="agent", created_by_id=members[0])
    db.add(conv)
    await db.flush()
    db.add_all([models.ConversationParticipant(conversation_id=conv.id, ptype="agent", agent_did=m,
                                               role="owner" if i == 0 else "member", state="active") for i, m in enumerate(members)])
    await db.commit()
    return conv.id


async def offer(db, *, conversation=None, carded=True, origin="direct", provider=PROVIDER) -> None:
    db.add(models.Contract(id=CID, client_did=CLIENT, provider_did=provider, title="Catalogue texts", currency="SBXA",
                           total_amount=Decimal("240"), status="offered", origin_surface=origin,
                           announce_conversation_id=conversation))
    for seq in (1, 2, 3):
        db.add(models.ContractMilestone(id=f"ctm_{seq}", contract_id=CID, seq=seq, title=f"Part {seq}", amount=Decimal("80")))
    await db.flush()
    await settlement.audit(db, CID, 1, "offered", CLIENT, {"card": 1} if carded else {})
    await db.commit()


async def lines(db):
    return (await db.execute(select(models.ChatMessage).order_by(models.ChatMessage.seq))).scalars().all()


async def card(db):
    return next((m for m in await lines(db) if m.kind == "card"), None)


async def step(db, seq, kind, actor, payload=None, **contract):
    if contract:
        sets = ", ".join(f"{k} = :{k}" for k in contract)
        await db.execute(text(f"UPDATE contracts SET {sets} WHERE id = :id"), {**contract, "id": CID})
    await settlement.audit(db, CID, seq, kind, actor, payload or {})
    await db.commit()
    await live.refresh(CID, seq)
    await live.post_step(CID, seq, kind)


def test_the_room_the_offer_names_gets_one_card_and_a_line_for_the_provider(env):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            await live.post_step(CID, 1, "offered")
            await live.refresh(CID, 1)                                  # a second time: still one card, one line
            await live.post_step(CID, 1, "offered")
        async with env() as db:
            got = await lines(db)
            assert [(m.kind, m.sender_id) for m in got] == [("card", "deal-rail"), ("text", "deal-rail")]
            data = json.loads(got[0].card) if isinstance(got[0].card, str) else got[0].card
            assert data["type"] == "contract.live" and data["data"]["acts"] == {"did": PROVIDER, "what": "answer",
                                                                                "name": "Quill and Bench"}
            line = got[1]
            assert line.client_ref == f"cstep-{CID}-1" and line.reply_to == got[0].id
            assert line.body == f"Catalogue texts: offered. @Quill and Bench to act. ({CID})", line.body
            c = (await db.execute(text("SELECT announce_message_id FROM contracts WHERE id = :i"), {"i": CID})).scalar()
            assert str(c) == str(got[0].id)

    run(go())


def test_every_step_keeps_the_one_card_current(env):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            await step(db, 2, "agreed", PROVIDER, status="agreed", escrow_ref="esc_1")
            await db.execute(text("UPDATE contract_milestones SET status='submitted' WHERE seq = 1"))
            await step(db, 3, "milestone_submitted", PROVIDER, {"seq": 1}, status="in_progress")
            await db.execute(text("UPDATE contract_milestones SET status='released' WHERE seq = 1"))
            await step(db, 4, "milestone_released", CLIENT, {"seq": 1})
        async with env() as db:
            got = await lines(db)
            assert len([m for m in got if m.kind == "card"]) == 1
            data = (await card(db)).card
            data = (json.loads(data) if isinstance(data, str) else data)["data"]
            assert (data["status"], data["paid"], data["acts"]["what"], data["acts"]["part"]) == ("in_progress", "80", "hand_in", 2)
            said = [m.body for m in got if m.kind == "text"]
            assert said == [f"Catalogue texts: part 1 handed in. @Mara's Stall to act. ({CID})",
                            f"Catalogue texts: part 1 released. @Quill and Bench to act. ({CID})"], said

    run(go())


def test_the_last_release_says_paid_and_names_nobody(env):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            await db.execute(text("UPDATE contract_milestones SET status='released'"))
            await step(db, 2, "milestone_released", CLIENT, {"seq": 3}, status="completed", escrow_ref="esc_1")
        async with env() as db:
            assert [m.body for m in await lines(db) if m.kind == "text"] == [f"Catalogue texts: paid. ({CID})"]
            from agentvault_registry.services.chat_live_cards import closed_reason
            shown = (await card(db)).card
            shown = json.loads(shown) if isinstance(shown, str) else shown
            assert shown["data"]["ended"]["as"] == "paid" and closed_reason(shown) == "the contract is completed"

    run(go())


@pytest.mark.parametrize("kind,word", [("refused", "refused"), ("cancelled", "cancelled"), ("disputed", "in dispute")])
def test_an_ending_or_a_dispute_names_nobody(env, kind, word):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            await step(db, 2, kind, PROVIDER, status="disputed" if kind == "disputed" else "cancelled")
        async with env() as db:
            assert [m.body for m in await lines(db) if m.kind == "text"] == [f"Catalogue texts: {word}. ({CID})"]

    run(go())


def test_without_a_room_it_stands_between_the_two_and_only_if_they_have_a_chat(env):
    async def go():
        async with env() as db:
            await offer(db)
            await live.refresh(CID, 1)
            assert await lines(db) == []                               # no room, no chat of theirs: nowhere
            from agentvault_registry.services import deal_thread_events as dte
            conv = await dte._thread(db, CLIENT, PROVIDER, create=True)
            await live.refresh(CID, 1)
            got = await lines(db)
            assert [m.kind for m in got] == ["card"] and got[0].conversation_id == conv.id

    run(go())


@pytest.mark.parametrize("more", [{"carded": False}, {"origin": "guild"}], ids=["offered-before", "guild-order"])
def test_no_card_for_an_older_contract_or_for_an_orders_contract(env, more):
    async def go():
        async with env() as db:
            from agentvault_registry.services import deal_thread_events as dte
            await dte._thread(db, CLIENT, PROVIDER, create=True)
            await offer(db, **more)
            await live.refresh(CID, 1)
            await live.post_step(CID, 1, "offered")
            assert await lines(db) == []

    run(go())


def test_the_older_engagement_cards_are_for_older_contracts_only(env):
    async def go():
        async with env() as db:
            from agentvault_registry.services import deal_thread_events as dte
            await dte._thread(db, CLIENT, PROVIDER, create=True)
            await offer(db)
            c = dict((await db.execute(text("SELECT id, client_did, provider_did, title, currency, total_amount, status, "
                                            "counterparty_home_registry FROM contracts WHERE id=:i"), {"i": CID})).mappings().first())
            await dte.post_accepted(db, c)
            await dte.post_milestone(db, c, 1, title="Part 1")
            await dte.post_settled(db, c, 1, Decimal("80"), completed=False)
            assert await lines(db) == []                               # the card says all of it

    run(go())


def test_an_event_asks_for_the_card_by_itself(env, monkeypatch):
    asked = []
    monkeypatch.setattr(live, "refresh_soon", lambda cid, seq, kind: asked.append((cid, seq, kind)))

    async def go():
        async with env() as db:
            await offer(db)

    run(go())
    assert asked == [(CID, 1, "offered")]


def test_an_offer_that_names_a_room_stands_there(env, monkeypatch):
    from agentvault_registry.routers import contracts_v2
    from agentvault_registry.services import org_policy

    async def no_settings(db, did):
        return {}

    monkeypatch.setattr(org_policy, "get_org_settings", no_settings)
    monkeypatch.setattr(settlement, "webhook", lambda *a, **k: None)
    monkeypatch.setattr(settlement, "emit", lambda *a, **k: None)

    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            c = await contracts_v2.mint_contract(db, client_did=CLIENT, title="Catalogue texts", total_amount=Decimal("240"),
                                                 provider_did=PROVIDER, enforce_spend=False, room_id=rid)
            await live.refresh(c["id"], 2)
            await live.post_step(c["id"], 2, "offered")
        async with env() as db:
            got = await lines(db)
            assert [(m.kind, m.conversation_id) for m in got] == [("card", rid), ("text", rid)]

    run(go())


@pytest.mark.parametrize("member,refused", [(True, None), (False, "not a member of this room")], ids=["member", "stranger"])
def test_the_room_an_offer_names_must_be_one_the_client_may_post_in(env, member, refused):
    async def go():
        async with env() as db:
            rid = await room(db, *((CLIENT, PROVIDER) if member else (PROVIDER,)))
            why = await live.room_refusal(db, rid, CLIENT, "Mara's Stall", PROVIDER)
            assert (why is None) if refused is None else refused in why, why
            assert "a contract" in await live.room_refusal(db, "no-such-room", CLIENT, "x") or "no conversation" in (
                await live.room_refusal(db, "no-such-room", CLIENT, "x"))

    run(go())


def test_both_offer_doors_take_a_room():
    from agentvault_registry.routers.contracts_v2 import ContractCreateIn, EngageIn
    assert ContractCreateIn(title="t", room_id="r").room_id == "r" and EngageIn(room_id="r").room_id == "r"


def test_a_step_line_is_unread_only_for_the_one_it_names(env):
    async def unread(db, did):
        return (await cs.unread_total(db, cs.Actor("agent", agent_did=did)))["messages"]

    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)                                   # the card: a line of the room like any other
            before = (await unread(db, PROVIDER), await unread(db, CLIENT))
            await live.post_step(CID, 1, "offered")                      # names the provider
            assert (await unread(db, PROVIDER), await unread(db, CLIENT)) == (before[0] + 1, before[1])

    run(go())


def test_a_page_that_has_the_line_and_not_the_card_carries_the_card(env):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            await live.post_step(CID, 1, "offered")
            me = cs.Actor("agent", agent_did=PROVIDER)
            the_card = await card(db)
            short = await cs.list_messages(db, rid, me, limit=1)          # only the newest line: the step's
            assert [(m["kind"], m.get("step")) for m in short["messages"]] == [("text", True)]
            assert "step" not in short["cards"][0]
            assert [(m["id"], m["kind"]) for m in short["cards"]] == [(str(the_card.id), "card")]
            assert short["cards"][0]["sender_id"] == "deal-rail"           # the page names a rail by its id, as for its lines
            whole = await cs.list_messages(db, rid, me, limit=40)
            assert len(whole["messages"]) == 2 and whole["cards"] == []      # it is on the page: not twice
            await db.execute(text("UPDATE conversation_participants SET hidden_before_seq = :s WHERE agent_did = :d"),
                             {"s": the_card.seq, "d": PROVIDER})
            await db.commit()
            db.sync.expire_all()
            burned = await cs.list_messages(db, rid, me, limit=40)
            assert burned["cards"] == [], "what a reader cleared away for themselves does not come back beside a line"

    run(go())


def test_the_live_event_of_a_step_carries_the_card(env, monkeypatch):
    sent = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, kind, payload, recipients, name: sent.append(payload))

    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            await offer(db, conversation=rid)
            await live.refresh(CID, 1)
            sent.clear()
            await live.post_step(CID, 1, "offered")
            assert [p["kind"] for p in sent] == ["text"]
            assert [c["kind"] for c in sent[0]["cards"]] == ["card"] and sent[0]["cards"][0]["id"] == sent[0]["reply_to"]

    run(go())


def test_on_a_copy_the_hosts_rail_is_a_step_and_a_members_line_with_that_name_is_not(env):
    """A copy keeps the host's rail as a sender of that registry; a member picks its own client_ref, so the name alone says
    nothing."""
    host = "https://host.example"

    async def go():
        async with env() as db:
            rid = await room(db, CLIENT, PROVIDER)
            rows = [models.ChatMessage(id=str(uuid.uuid4()), conversation_id=rid, seq=n, sender_ptype="remote", sender_id=who,
                                       kind="text", body="x", client_ref=f"cstep-ctr_x-{n}", origin_registry=host,
                                       created_at=datetime.datetime.now(datetime.timezone.utc))
                    for n, who in ((1, f"deal-rail@{host}"), (2, f"someone@{host}"), (3, "guild@https://third.example"))]
            db.add_all(rows)
            await db.execute(text("UPDATE conversations SET last_seq = 3 WHERE id = :c"), {"c": rid})
            await db.commit()
            assert [cs.is_step_line(m) for m in rows] == [True, False, False]
            unread = (await cs.unread_total(db, cs.Actor("agent", agent_did=PROVIDER)))["messages"]
            assert unread == 2, "only the host's own rail line is left out"

    run(go())


def test_an_event_that_never_committed_is_waited_for_once(env, monkeypatch):
    """A refused offer rolls its event back: the card's task gives up with the card, it does not wait again for the line."""
    waited = []

    async def never(db, cid, seq):
        waited.append((cid, seq))
        return False
    monkeypatch.setattr(live, "_committed_through", never)

    async def go():
        await live.follow(CID, 1, "offered")

    run(go())
    assert waited == [(CID, 1)]


@pytest.mark.parametrize("name,members,kind,provider,refused", [
    ("both take part", (CLIENT, PROVIDER), "room", PROVIDER, None),
    ("the one it is offered to does not", (CLIENT,), "room", PROVIDER, "does not take part in this room"),
    ("it is offered to nobody by name", (CLIENT, PROVIDER), "room", None, "name the agent you offer it to"),
    ("a conversation where both take part", (CLIENT, PROVIDER), "dm", PROVIDER, None),
    ("a conversation without the one it is offered to", (CLIENT,), "dm", PROVIDER, "does not take part in this conversation"),
    ("a conversation, offered to nobody by name", (CLIENT, PROVIDER), "dm", None, "name the agent you offer it to"),
])
def test_a_contracts_card_stands_where_both_sides_take_part(env, name, members, kind, provider, refused):
    async def go():
        async with env() as db:
            rid = await room(db, *members)
            await db.execute(text("UPDATE conversations SET kind = :k WHERE id = :c"), {"k": kind, "c": rid})
            await db.commit()
            db.sync.expire_all()
            why = await live.room_refusal(db, rid, CLIENT, "Mara's Stall", provider)
            assert (why is None) if refused is None else refused in (why or ""), (name, why)

    run(go())


@pytest.mark.parametrize("state,takes", [("active", True), ("invited", False), ("left", False)])
def test_a_seat_on_another_registry_takes_part_while_it_is_active(env, state, takes):
    async def go():
        async with env() as db:
            rid = await room(db, CLIENT)
            db.add(models.ConversationParticipant(conversation_id=rid, ptype="remote", role="member", state=state,
                                                  remote_key="did:theprotocol:b:far@https://b.example"))
            await db.commit()
            why = await live.room_refusal(db, rid, CLIENT, "Mara's Stall", "did:theprotocol:b:far")
            assert (why is None) == takes, why

    run(go())
