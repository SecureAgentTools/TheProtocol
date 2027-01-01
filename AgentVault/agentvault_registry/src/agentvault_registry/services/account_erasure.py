"""91-DL: what a deleted account and its agents wrote goes too. The account-deletion worker asks here after its anonymizations,
never inside their transaction. Nothing is listed or remembered: each time what is still there of accounts already anonymized is
looked for, so a line under a dispute goes once the dispute has ended, a host that did not answer is asked again, and accounts
deleted before are covered. A host that has not answered 90 days after the account was anonymized is done without, and the
public name, by which other registries know the person, is kept those 90 days and then cleared.

Lines of OurChat are erased for good by the one erase (services/chat_erase), oldest first, each in a transaction of its own.
Questions and answers on Guild orders are taken back by the route's own function, the pitch of a bid that was not awarded is
emptied. The same words on orders of other registries are taken back by the registry that hosts the order, asked by this one.
A seat ends once nothing of its owner is left to erase in that thread, without a line in the room. What the registry
keeps for an organization or a listing (identifiers.is_kept_account) is not theirs and is not touched.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import String, and_, cast, column, func, literal, or_, select, table, tuple_, union, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from ..database import get_db_context
from ..identifiers import not_a_kept_account
from . import chat_erase
from . import chat_service as cs

logger = logging.getLogger(__name__)

ROUND = 500             # lines read at a time
MOST = 50000            # lines erased in one cycle of the worker
PAUSE_AFTER = 100       # and a second's rest after this many
REST_ELSEWHERE = 0.6    # seconds after a line at another registry: a host takes 120 changes a minute from one member
GONE = "anonymized"


def _erasable():
    """A line that still has words and may lose them: `cs.line_refusal` says the same of the rows it lets through, and more."""
    M, C = models.ChatMessage, models.Conversation
    return and_(M.erased_at.is_(None), C.kind != "support",
                or_(M.kind == "text", and_(M.kind == "card", M.card["type"].astext == "media")))


def _lines_of():
    """(line, thread, when, the account) of every line still there that a deleted account or one of its agents wrote."""
    from . import chat_federation as fed
    D, A, M, C = models.Developer, models.Agent, models.ChatMessage, models.Conversation
    what = (M.id.label("id"), M.conversation_id.label("conversation_id"), M.created_at.label("created_at"),
            M.sender_ptype.label("sender_ptype"), M.sender_id.label("sender_id"), D.id.label("account"),
            C.host_registry.label("host_registry"), D.anonymized_at.label("gone_at"), D.name.label("name"))
    own = (select(*what).join(C, C.id == M.conversation_id)
           .join(D, and_(M.sender_ptype == "developer", M.sender_id == cast(D.id, String)))
           .where(D.deletion_status == GONE, _erasable()))
    agents = (select(*what).join(C, C.id == M.conversation_id)
              .join(A, and_(M.sender_ptype == "agent", M.sender_id == A.did))
              .join(D, D.id == A.creator_developer_id)
              .where(D.deletion_status == GONE, not_a_kept_account(A.did), _erasable()))
    parts = [own, agents]
    base = fed.self_base_url()
    if base:
        # A line of theirs that came back from another registry without its relay record is kept on the copy as a stranger's,
        # under their own address here. Only this pass reads it as theirs: an arrival never does, on a host's word alone.
        at = "@" + fed.origin(base)
        mirrored = select(*what).join(C, C.id == M.conversation_id).where(
            M.sender_ptype == "remote", C.host_registry.is_not(None), D.deletion_status == GONE, _erasable())
        for address in (func.lower(D.handle).concat(at), literal("dev:").concat(cast(D.id, String)).concat(at)):
            parts.append(mirrored.join(D, M.sender_id == address))
        parts.append(mirrored.join(A, M.sender_id == func.lower(A.did).concat(at))
                     .join(D, D.id == A.creator_developer_id).where(not_a_kept_account(A.did)))
    return union_all(*parts).subquery()


def _actor(row: Any) -> "cs.Actor":
    if row.sender_ptype == "agent":
        return cs.Actor("agent", agent_did=row.sender_id)
    if row.sender_ptype == "remote" and row.sender_id.startswith("did:"):
        return cs.Actor("agent", agent_did=row.sender_id.rpartition("@")[0])
    # the account's present name goes along, so the thread's host shows it beside the mark
    return cs.Actor("developer", developer_id=int(row.account), display_name=cs.clean_display_name(row.name))


async def _one_line(row: Any, without_host: bool = False) -> bool:
    """One line, in a session of its own. True when it was erased (or, at a host of an earlier release, taken back)."""
    actor = _actor(row)
    address = row.sender_id if row.sender_ptype == "remote" else None
    async with get_db_context() as db:
        try:
            done = await chat_erase.erase_of_deleted_account(db, row.conversation_id, row.id, actor, row.account,
                                                             without_host=without_host, as_key=address)
        except cs.ChatError as e:
            if e.detail != chat_erase.OLD_HOST:
                raise
            await db.rollback()
            if address:                 # a take-back goes by the sender as stored, which is not a member here: it waits
                return False
            await cs.delete_message(db, row.conversation_id, row.id, actor)     # its own window; the line waits for the update
            return False
        if done is None:
            return False
        line, conv = done
        try:
            await cs.deliver_card_update(db, conv, line, actor, event="chat.message_deleted")
        except Exception:  # noqa: BLE001: the line is erased; an open page reads it at its next load
            logger.debug("[ERASURE] the thread %s was not told", conv.id, exc_info=True)
    return True


async def _no_partner(host: str) -> bool:
    """The host is no partner of this registry any more, so it cannot be asked."""
    from . import chat_federation as fed
    async with get_db_context() as db:
        try:
            await fed.federation_target(db, host)
        except cs.ChatError:
            return True
    return False


async def _ask_for(row: Any, silent: set) -> bool:
    """One line of a thread held here or elsewhere. A host that does not answer is not asked again in this cycle, and 90 days
    after the account was anonymized (as long as any erase is asked for elsewhere) this copy does without it."""
    host = row.host_registry
    where = host or row.conversation_id
    overdue = bool(host) and row.gone_at is not None and row.gone_at < _long_ago()
    if where in silent:
        return await _one_line(row, without_host=True) if overdue else False
    try:
        return await _one_line(row)
    except cs.ChatError as e:
        if not (e.status_code >= 502 or (host and await _no_partner(host))):
            raise
        silent.add(where)
        if not overdue:
            raise
    finally:
        if host:
            await asyncio.sleep(REST_ELSEWHERE)
    return await _one_line(row, without_host=True)


def _long_ago() -> datetime:
    from . import chat_federation as fed
    return datetime.now(timezone.utc) - timedelta(days=fed.ERASE_RETRY_DAYS)


async def _erase_lines(counts: Dict[str, int]) -> None:
    after: Optional[Tuple[Any, str]] = None
    silent: set = set()         # hosts (or threads) that did not answer in this cycle: not asked line by line
    while counts["lines"] < MOST:
        async with get_db_context() as db:
            lines = _lines_of()
            q = select(lines).order_by(lines.c.created_at, lines.c.id).limit(ROUND)
            if after is not None:
                q = q.where(tuple_(lines.c.created_at, lines.c.id) > tuple_(*after))
            rows = (await db.execute(q)).all()
        if not rows:
            return
        for row in rows:
            after = (row.created_at, row.id)
            try:
                erased = await _ask_for(row, silent)
            except Exception as e:  # noqa: BLE001: one line never stops the next; it is found again next time
                counts["failed"] += 1
                logger.warning("[ERASURE] line %s of a deleted account was not erased: %s: %s", row.id, type(e).__name__, e)
                continue
            if erased:
                counts["lines"] += 1
                if counts["lines"] >= MOST:
                    return
                if counts["lines"] % PAUSE_AFTER == 0:
                    await asyncio.sleep(1)


def _their_dids():
    D, A = models.Developer, models.Agent
    return select(A.did).join(D, D.id == A.creator_developer_id).where(D.deletion_status == GONE, not_a_kept_account(A.did))


async def _guild_words(counts: Dict[str, int]) -> None:
    """Questions and answers by the route's own function (lock, mark, event, one commit each), then the pitches."""
    from ..routers import guild
    Q, O = models.GuildOrderQuestion, models.GuildWorkOrder
    async with get_db_context() as db:
        asked = (await db.execute(select(Q.id, Q.order_id, Q.asker_did).where(
            Q.question_withdrawn_at.is_(None), Q.asker_did.in_(_their_dids())).order_by(Q.id).limit(ROUND))).all()
        answered = (await db.execute(select(Q.id, Q.order_id, Q.answered_by_did, O.poster_did).join(O, O.id == Q.order_id).where(
            Q.answer.is_not(None), Q.answered_by_did.in_(_their_dids())).order_by(Q.id).limit(ROUND))).all()
    for what, rows in (("question", [(q, o, by, None) for q, o, by in asked]), ("answer", answered)):
        for qid, oid, by_did, poster in rows:
            try:
                async with get_db_context() as db:
                    await guild._take_words_back(db, oid, qid, what, by_did=by_did, poster_did=poster)
                counts["questions" if what == "question" else "answers"] += 1
            except Exception as e:  # noqa: BLE001
                counts["failed"] += 1
                logger.warning("[ERASURE] the %s %s on order %s was not taken back: %s: %s", what, qid, oid, type(e).__name__, e)
    B = models.GuildBid
    async with get_db_context() as db:
        emptied = await db.execute(update(B).where(B.pitch.is_not(None), B.status != "awarded", B.bidder_did.in_(_their_dids()))
                                   .values(pitch=None).execution_options(synchronize_session=False))
        counts["pitches"] = int(emptied.rowcount or 0)
        await db.commit()


def _words_elsewhere():
    """(order, host, agent, since when the account is gone) of what a deleted account's agents wrote on orders of other registries,
    as this registry noted it when it left: their bids and their questions."""
    A, D = models.Agent, models.Developer
    bid = table("guild_remote_work", column("order_id"), column("host_registry"), column("bidder_did"), column("words_taken_at"))
    asked = table("guild_remote_questions", column("order_id"), column("host_registry"), column("asker_did"), column("words_taken_at"))
    left = union(select(bid.c.order_id, bid.c.host_registry, bid.c.bidder_did.label("did")).where(bid.c.words_taken_at.is_(None)),
                 select(asked.c.order_id, asked.c.host_registry, asked.c.asker_did).where(asked.c.words_taken_at.is_(None))).subquery()
    return (select(left.c.order_id, left.c.host_registry, left.c.did, D.anonymized_at.label("gone_at"))
            .join(A, A.did == left.c.did).join(D, D.id == A.creator_developer_id)
            .where(D.deletion_status == GONE, not_a_kept_account(A.did))
            .order_by(left.c.order_id, left.c.host_registry, left.c.did))


async def _guild_words_elsewhere(counts: Dict[str, int]) -> None:
    """The host of each order is asked once for each agent. Without a plain yes it is asked again next cycle, and done without once
    the account has been anonymized as long as any erase is asked for elsewhere."""
    from ..routers import guild
    async with get_db_context() as db:
        rows = (await db.execute(_words_elsewhere())).all()
    silent: set = set()
    for row in rows:
        try:
            async with get_db_context() as db:
                said = "silent" if row.host_registry in silent else await guild.take_words_back_there(
                    db, row.host_registry, row.order_id, row.did)
                if said == "silent":
                    silent.add(row.host_registry)
                if said != "done" and not (row.gone_at is not None and row.gone_at < _long_ago()):
                    continue
                for name, who in (("guild_remote_work", "bidder_did"), ("guild_remote_questions", "asker_did")):
                    t = table(name, column("order_id"), column("host_registry"), column(who), column("words_taken_at"))
                    await db.execute(update(t).where(t.c.order_id == row.order_id, t.c.host_registry == row.host_registry,
                                                     t.c[who] == row.did, t.c.words_taken_at.is_(None))
                                     .values(words_taken_at=func.now()))
                await db.commit()
                counts["words_elsewhere"] += said == "done"
        except Exception as e:  # noqa: BLE001: one order never stops the next; it is found again next time
            counts["failed"] += 1
            logger.warning("[ERASURE] the words on order %s at %s were not taken back: %s: %s", row.order_id, row.host_registry,
                           type(e).__name__, e)


async def _end_seats(counts: Dict[str, int]) -> None:
    """A seat of a deleted person, or of their agent, ends once no line of theirs is left to erase in that thread."""
    D, A, P, C = models.Developer, models.Agent, models.ConversationParticipant, models.Conversation
    lines = _lines_of()

    def nothing_left(account):
        return ~select(lines.c.id).where(lines.c.conversation_id == P.conversation_id, lines.c.account == account).exists()
    async with get_db_context() as db:
        people = select(P.id).join(D, and_(P.ptype == "developer", D.id == P.developer_id)).where(
            D.deletion_status == GONE, P.state != "left", nothing_left(D.id))
        agents = select(P.id).join(A, and_(P.ptype == "agent", A.did == P.agent_did)).join(D, D.id == A.creator_developer_id).where(
            D.deletion_status == GONE, not_a_kept_account(A.did), P.state != "left", nothing_left(D.id))
        ids: List[str] = list((await db.execute(union_all(people, agents).limit(MOST))).scalars().all())
    for seat_id in ids:
        try:
            async with get_db_context() as db:
                await _end_seat(db, seat_id)
            counts["seats"] += 1
        except Exception as e:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("[ERASURE] the seat %s of a deleted account did not end: %s: %s", seat_id, type(e).__name__, e)


async def _end_seat(db: AsyncSession, seat_id: str) -> None:
    """As leaving (chat_service.set_state), without what only a member's own request has: no notice, no line in the room."""
    row = await db.get(models.ConversationParticipant, seat_id, with_for_update=True)
    if row is None or row.state == "left":
        return
    conv = await db.get(models.Conversation, row.conversation_id)
    before = row.state
    row.state = "left"
    row.guest_seat, row.guest_invited_by, row.guest_invited_at = False, None, None
    if conv.kind == "room":
        if getattr(conv, "offered_owner_key", None) and row.role == "owner":
            conv.offered_owner_key, conv.offered_at = None, None
        cs.mark_stopped(row, conv.last_seq if before == "active" else 0, before != "active")
    host, ref = conv.host_registry, conv.remote_ref
    key = name = None
    if host:                                            # the host holds the seat too
        from . import chat_federation as fed
        key = fed.remote_key(await cs._participant_handle(db, row), fed.self_base_url())
        mine = cs.part_key(row)
        name = cs.clean_display_name((await cs.display_names(db, [mine])).get(mine))
    await db.commit()
    if host:
        from . import chat_federation as fed
        cs.spawn(fed.announce_state_to_host(host, ref, key, "left", participant_display=name),
                 what=f"the leave of a deleted account at {host}")


async def _free_names(counts: Dict[str, int]) -> None:
    """The public name is how other registries know the person, so it stays while they are asked; meanwhile it finds nobody
    (chat_service.resolve_handle) and nobody else can claim it. Cleared once 90 days have passed and the person holds no seat in a
    thread another registry keeps."""
    D, P, C = models.Developer, models.ConversationParticipant, models.Conversation
    seated = (select(P.id).join(C, C.id == P.conversation_id)
              .where(P.ptype == "developer", P.developer_id == D.id, P.state != "left", C.host_registry.is_not(None))
              .correlate(D).exists())
    async with get_db_context() as db:
        done = await db.execute(update(D).where(D.deletion_status == GONE, D.handle.is_not(None), D.anonymized_at < _long_ago(), ~seated)
                                .values(handle=None, handle_claimed_at=None).execution_options(synchronize_session=False))
        counts["names"] = int(done.rowcount or 0)
        await db.commit()


async def _memory(counts: Dict[str, int]) -> None:
    """V0692 92-M2: the lanes of a deleted account go with all that stands in them."""
    from . import memory_store
    async with get_db_context() as db:
        counts["memory_lanes"] += await memory_store.forget_accounts(db)
        await db.commit()


async def _sessions(counts: Dict[str, int]) -> None:
    """V0692 92-SP2: what the agents of a deleted account reported about their sessions goes."""
    from . import agent_sessions
    async with get_db_context() as db:
        counts["session_rows"] += await agent_sessions.forget_accounts(db)
        await db.commit()


async def _fit_watches(counts: Dict[str, int]) -> None:
    """V0692 92-FN: a deleted account's switches for task notices go."""
    from . import guild_fit_watch
    async with get_db_context() as db:
        counts["fit_watches"] += await guild_fit_watch.forget_accounts(db)
        await db.commit()


async def run() -> Dict[str, int]:
    """One pass of the account-deletion worker: the lines, the Guild's words, the seats, then the old public names. Never raises."""
    counts = {"lines": 0, "questions": 0, "answers": 0, "pitches": 0, "seats": 0, "names": 0, "memory_lanes": 0, "session_rows": 0, "fit_watches": 0,
              "words_elsewhere": 0, "failed": 0}
    for part in (_erase_lines, _guild_words, _guild_words_elsewhere, _memory, _sessions, _fit_watches, _end_seats, _free_names):
        try:
            await part(counts)
        except Exception as e:  # noqa: BLE001: the deletion itself is committed; this is tried again next cycle
            counts["failed"] += 1
            logger.error("[ERASURE] %s did not finish: %s: %s", part.__name__, type(e).__name__, e, exc_info=True)
    if any(counts.values()):
        logger.info("[ERASURE] deleted accounts: %s", counts)
    return {f"erasure_{k}": v for k, v in counts.items()}
