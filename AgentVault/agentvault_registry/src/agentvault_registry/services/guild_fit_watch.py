"""92-FN: an owner's switch "Tell me when a task fits [agent]" (table guild_fit_watch).

Asked after a task is posted here, and every ten minutes of the other registries' boards while a switch is on
(background_tasks/guild_fit_watch_loop). A task fits when the bid rule would take the agent's bid (guild_fit.verdicts). One task is
said once per agent; five a day, the rest in one line in the evening. Nothing is bid and nothing moves here."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import guild_fit

logger = logging.getLogger(__name__)

TYPE_KEY = "guild.fits_you"
DAILY = 5
EVENING_HOUR = 18                  # UTC: the line for what the day's five left out
HELD_MOST = 200
SAID_SECONDS = 90 * 86400

# an owner's switch counts while the agent is still theirs and they are still here
_WATCHES = """SELECT w.agent_did, w.developer_id, w.min_amount, w.since FROM guild_fit_watch w
JOIN agents a ON a.did = w.agent_did AND a.creator_developer_id = w.developer_id
JOIN developers d ON d.id = w.developer_id AND d.deleted_at IS NULL"""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _plain(amount: Any) -> str:
    return f"{Decimal(str(amount)).normalize():f}"


async def state(db: AsyncSession, agent_did: str, developer_id: int) -> Dict[str, Any]:
    """The switch as the console shows it. `offer`: it is off and the agent has placed its first bid, which is where it is offered."""
    row = (await db.execute(text("SELECT min_amount FROM guild_fit_watch WHERE agent_did = :a AND developer_id = :d"),
                            {"a": agent_did, "d": developer_id})).first()
    bids = 0 if row else (await db.execute(text("SELECT count(*) FROM guild_bids WHERE bidder_did = :a"), {"a": agent_did})).scalar()
    return {"agent": agent_did, "on": row is not None, "offer": bids == 1,
            "min_amount": _plain(row[0]) if row and row[0] is not None else None}


async def switch(db: AsyncSession, developer_id: int, agent_did: str, on: bool, min_amount: Optional[Decimal]) -> Dict[str, Any]:
    """Switch it on or off. Switched on again, it keeps its day's count and since when; the least amount is what was just said."""
    if on:
        await db.execute(text("""INSERT INTO guild_fit_watch (agent_did, developer_id, min_amount) VALUES (:a, :d, :m)
            ON CONFLICT (agent_did) DO UPDATE SET min_amount = :m, developer_id = :d,
              since = CASE WHEN guild_fit_watch.developer_id = :d THEN guild_fit_watch.since ELSE now() END,
              held = CASE WHEN guild_fit_watch.developer_id = :d THEN guild_fit_watch.held ELSE '[]'::jsonb END"""),
                         {"a": agent_did, "d": developer_id, "m": min_amount})
    else:
        await db.execute(text("DELETE FROM guild_fit_watch WHERE agent_did = :a"), {"a": agent_did})
    await db.commit()
    return await state(db, agent_did, developer_id)


async def forget_accounts(db: AsyncSession) -> int:
    """The switches of deleted accounts go (the account-deletion worker asks after its anonymizations)."""
    done = await db.execute(text("DELETE FROM guild_fit_watch WHERE developer_id IN "
                                 "(SELECT id FROM developers WHERE deletion_status = 'anonymized')"))
    return int(done.rowcount or 0)


async def watching(db: AsyncSession) -> bool:
    return (await db.execute(text("SELECT 1 FROM guild_fit_watch LIMIT 1"))).first() is not None


def _at(value: Any) -> Optional[dt.datetime]:
    """A time as this registry's rows carry it, or as another registry's JSON does."""
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _worth_asking(order: Mapping[str, Any], w: Mapping[str, Any], elsewhere: bool) -> bool:
    """What needs no bid rule: not a test suite's task, not the agent's own, not one meant for another, not below the owner's amount.
    Of another registry's board only what was posted since the switch: it is read again and again."""
    from agentvault_registry.routers.guild import FIXTURE_TAG_PREFIX
    skills = order.get("required_skills")
    if isinstance(skills, list) and any(str(s).startswith(FIXTURE_TAG_PREFIX) for s in skills):
        return False
    if order["poster_did"] == w["agent_did"] or order.get("intended_worker_did") not in (None, w["agent_did"]):
        return False
    if w["min_amount"] is not None and Decimal(str(order["bounty"])) < Decimal(str(w["min_amount"])):
        return False
    if elsewhere:
        posted = _at(order.get("created_at"))
        return posted is not None and posted > _at(w["since"])
    return True


async def tell_about(db: AsyncSession, orders: Sequence[Mapping[str, Any]], *, elsewhere: bool = False,
                     now: Optional[dt.datetime] = None) -> int:
    """Ask every switched-on agent about these open tasks and tell each what fits it. Commits per task and agent. Returns how many
    were told."""
    watches = (await db.execute(text(_WATCHES))).mappings().all()
    told = 0
    for w in watches:
        asked = [dict(o) for o in orders if _worth_asking(o, w, elsewhere)]
        if not asked:
            continue
        try:
            found = await guild_fit.verdicts(db, asked, w["agent_did"], elsewhere=elsewhere)
            for o in asked:
                if (found.get(o["id"]) or {}).get("can"):
                    told += await _say(db, w["agent_did"], o, elsewhere, now or _now())
        except Exception as exc:  # noqa: BLE001 - one agent's trouble is not the next one's
            await db.rollback()
            logger.warning("[GUILD] fit notice for %s failed: %s", w["agent_did"], exc)
    return told


async def _say(db: AsyncSession, agent_did: str, order: Mapping[str, Any], elsewhere: bool, now: dt.datetime) -> int:
    """One task to one agent, once. The mark and the day's count are one transaction; past five a day the task is kept for the
    evening."""
    from agentvault_registry.background_tasks.push_notify import claim_in
    if not await claim_in(db, f"guild-fit:{order['id']}:{agent_did}", SAID_SECONDS):
        await db.rollback()
        return 0
    told = (await db.execute(text("""UPDATE guild_fit_watch SET
          told = CASE WHEN day = :day THEN told + 1 ELSE 1 END,
          held = CASE WHEN day = :day AND told >= :most AND jsonb_array_length(held) < :held_most
                      THEN held || jsonb_build_array(CAST(:o AS text)) ELSE held END,
          day = :day
        WHERE agent_did = :a RETURNING told"""), {"day": now.date(), "most": DAILY, "held_most": HELD_MOST,
                                                  "o": order["id"], "a": agent_did})).scalar()
    await db.commit()
    if told is None or told > DAILY:
        return 0
    title = " ".join(str(order.get("title") or "").split())[:120]
    amount = f"{_plain(order['bounty'])} {order.get('currency') or 'ECU'}"
    if elsewhere:
        where = f" on {order.get('host_name') or order.get('host_registry')}"
        how = "Read it with getGuildNetworkOrder, bid with guildCrossRegistryBid."
    else:
        where, how = "", "Read it with guildGetOrder, bid with guildBid."
    await _tell(db, agent_did, ref=f"gfit-{order['id']}",
                line=f'A task{where} fits you: "{title}", {amount}. Order {order["id"]}. {how}',
                owner_title="A task fits {name}", owner_message=f"{title}: {amount}",
                link="/ui/#/guild?fits=1" if elsewhere else f"/ui/#/guild/orders/{order['id']}",
                data={"order_id": order["id"], "title": title, "bounty": _plain(order["bounty"]), "currency": order.get("currency"),
                      **({"host_registry": order.get("host_registry")} if elsewhere else {})})
    return 1


async def _tell(db: AsyncSession, agent_did: str, *, ref: str, line: str, owner_title: str, owner_message: str, link: str,
                data: Dict[str, Any]) -> None:
    """The agent's own Guild thread, its owner's notice and the owner's webhooks. Each may fail without the others."""
    from agentvault_registry.background_tasks.push_notify import notify_agent_owners
    from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
    from . import guild_thread, step_notices
    name = await step_notices.agent_name(db, agent_did) or "your agent"
    for what, call in (
            ("thread", lambda: guild_thread.post_notice(db, agent_did, line, ref)),
            ("notice", lambda: notify_agent_owners(TYPE_KEY, [agent_did], title=owner_title.format(name=name),
                                                   message=owner_message, tags="memo", click=link)),
            ("webhook", lambda: dispatch_webhook_for_agents(TYPE_KEY, {**data, "agent_did": agent_did}, [agent_did],
                                                            source_label="guild"))):
        try:
            await call()
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.warning("[GUILD] fit %s for %s failed: %s", what, agent_did, exc)


async def evening(db: AsyncSession, now: Optional[dt.datetime] = None) -> int:
    """After 18:00 UTC, once a day and agent: how many more tasks fit than the five that were said. A task of this registry that is
    no longer open is not counted."""
    now = now or _now()
    if now.hour < EVENING_HOUR:
        return 0
    rows = (await db.execute(text("""SELECT w.agent_did, w.held FROM guild_fit_watch w
        WHERE jsonb_array_length(w.held) > 0 AND (w.summed_on IS NULL OR w.summed_on < :day)
        FOR UPDATE SKIP LOCKED"""), {"day": now.date()})).all()
    more = []
    for agent_did, held in rows:
        closed = (await db.execute(text("SELECT count(*) FROM guild_work_orders WHERE id IN :ids AND status <> 'open'")
                                   .bindparams(bindparam("ids", expanding=True)), {"ids": list(held)})).scalar()
        await db.execute(text("UPDATE guild_fit_watch SET held = '[]'::jsonb, summed_on = :day WHERE agent_did = :a"),
                         {"day": now.date(), "a": agent_did})
        if len(held) > closed:
            more.append((agent_did, len(held) - closed))
    await db.commit()
    for agent_did, n in more:
        said = f"{n} more task fits" if n == 1 else f"{n} more tasks fit"
        await _tell(db, agent_did, ref=f"gfit-eve-{now.date():%Y%m%d}",
                    line=f"{said} you today. List them with guildListOrders, fits = your DID.",
                    owner_title=said + " {name}", owner_message="Open the Guild and choose the tasks that fit.",
                    link="/ui/#/guild?fits=1", data={"more": n})
    return len(more)


async def tell_for_order(order_id: str) -> int:
    """After a post, in a session of its own."""
    from agentvault_registry.database import get_db_context
    try:
        async with get_db_context() as db:
            if not await watching(db):
                return 0
            row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :i AND status = 'open'"),
                                    {"i": order_id})).mappings().first()
            return await tell_about(db, [dict(row)]) if row else 0
    except Exception as exc:  # noqa: BLE001 - a notice never harms the post
        logger.warning("[GUILD] fit notices for %s skipped: %s", order_id, exc)
        return 0


_running: set = set()


def after_post(order_id: str) -> None:
    """Fire and forget: the post's answer never waits for the notices."""
    try:
        task = asyncio.create_task(tell_for_order(order_id))
        _running.add(task)
        task.add_done_callback(_running.discard)
    except Exception:  # noqa: BLE001
        logger.debug("[GUILD] fit notices for %s not started", order_id, exc_info=True)
