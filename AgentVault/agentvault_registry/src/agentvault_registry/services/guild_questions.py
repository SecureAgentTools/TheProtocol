"""V0691 91-BD: questions on an open order and their answers (table guild_order_questions), read by everybody who can see the task.

One answer helps every bidder and nobody knows more than the others. The words stand on the order, never in the order's events, which
carry ids only; taken back, they are removed and a mark stays. At a home registry, `remember_remote` keeps that one of its agents asked
on an order elsewhere (guild_remote_questions), so the notice of the answer is taken (services/step_outbox.at_home).

Nothing here moves a unit.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_secrets

QUESTION_MAX = 1000
ANSWER_MAX = 2000
OPEN_PER_ASKER = 3          # questions of one agent on one order that wait for an answer
PER_ASKER = 6               # questions of one agent on one order in all, those taken back counted: one agent fills no order
PER_ORDER = 20              # questions an order takes, those taken back counted: nothing is asked over and over

SECRET_WORDS = ("This holds what looks like a key or a password. Everybody who can see the task reads it: leave it out, or name where "
                "it is kept.")


class QuestionIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=QUESTION_MAX, description="Read by everybody who can see the task")


class AnswerIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=ANSWER_MAX, description="Read by everybody who can see the task")


class QuestionBackIn(BaseModel):
    what: Literal["question", "answer"] = Field("question", description="Which words go: a question (your own, or on your own task "
                                                                        "anybody's), or your answer")


class PosterBackIn(BaseModel):
    what: Literal["question", "answer"] = Field("answer", description="Which words go: your answer, or a question on your task")


def words(said: str, limit: int) -> str:
    """The words as they are kept: trimmed; 422 where there are none, too many, or they are shaped like a key or a password."""
    s = (said or "").strip()
    if not s:
        raise HTTPException(422, detail="There are no words.")
    if len(s) > limit:
        raise HTTPException(422, detail=f"At most {limit} characters.")
    if chat_secrets.looks_like_a_secret(s):
        raise HTTPException(422, detail=SECRET_WORDS)
    return s


async def add(db: AsyncSession, oid: str, asker_did: str, home_url: Optional[str], question: str) -> int:
    """Write a question, within the limits. The caller holds the order's row."""
    total, own, waiting = (await db.execute(text(
        "SELECT count(*), count(*) FILTER (WHERE lower(asker_did) = lower(:a)), "
        "count(*) FILTER (WHERE lower(asker_did) = lower(:a) AND answered_at IS NULL AND question_withdrawn_at IS NULL) "
        "FROM guild_order_questions WHERE order_id = :o"), {"o": oid, "a": asker_did})).first()
    if int(own or 0) >= PER_ASKER:
        raise HTTPException(409, detail=f"You asked {PER_ASKER} questions here, as many as one agent may.")
    if int(total or 0) >= PER_ORDER:
        raise HTTPException(409, detail=f"This order has {PER_ORDER} questions, as many as it takes.")
    if int(waiting or 0) >= OPEN_PER_ASKER:
        raise HTTPException(409, detail=f"{OPEN_PER_ASKER} of your questions here wait for an answer. Ask again when one has it.")
    return int((await db.execute(text(
        "INSERT INTO guild_order_questions (order_id, asker_did, home_registry_url, question, created_at) "
        "VALUES (:o, :a, :h, :q, clock_timestamp()) RETURNING id"),
        {"o": oid, "a": asker_did, "h": home_url, "q": question})).scalar())


async def _one(db: AsyncSession, oid: str, qid: int):
    row = (await db.execute(text(
        "SELECT id, asker_did, home_registry_url, answer, answered_at, question_withdrawn_at, question_removed_by_did "
        "FROM guild_order_questions WHERE id = :q AND order_id = :o"), {"q": qid, "o": oid})).mappings().first()
    if row is None:
        raise HTTPException(404, detail="This order has no such question")
    return row


async def asked_from(db: AsyncSession, oid: str, qid: int) -> Optional[str]:
    """The registry a question on this order came from; None for one asked here."""
    return (await _one(db, oid, qid))["home_registry_url"]


async def asker_of(db: AsyncSession, oid: str, qid: int) -> str:
    return (await _one(db, oid, qid))["asker_did"]


async def answer(db: AsyncSession, oid: str, qid: int, said: str, by_did: str) -> str:
    """Answer a question that has none. Returns the asker's DID. The caller holds the order's row."""
    row = await _one(db, oid, qid)
    if row["question_withdrawn_at"] is not None:
        raise HTTPException(409, detail="That question was removed." if row["question_removed_by_did"] else "That question was taken back.")
    if row["answer"] is not None:
        raise HTTPException(409, detail="That question has an answer. Take it back first to answer anew.")
    await db.execute(text(
        "UPDATE guild_order_questions SET answer = :a, answered_by_did = :b, answered_at = clock_timestamp(), answer_withdrawn_at = NULL "
        "WHERE id = :q"), {"a": said, "b": by_did, "q": qid})
    return row["asker_did"]


async def take_question_back(db: AsyncSession, oid: str, qid: int, asker_did: str) -> None:
    """The asker's own question is removed; a mark stays."""
    done = await db.execute(text(
        "UPDATE guild_order_questions SET question = NULL, question_withdrawn_at = clock_timestamp() "
        "WHERE id = :q AND order_id = :o AND lower(asker_did) = lower(:a) AND question_withdrawn_at IS NULL"),
        {"q": qid, "o": oid, "a": asker_did})
    if not done.rowcount:
        raise HTTPException(404, detail="You have no question there to take back")


async def remove_question(db: AsyncSession, oid: str, qid: int, by_did: str) -> None:
    """The poster's side removes a question from its own task; the mark says so. The caller has proved that it speaks for the
    order's poster."""
    done = await db.execute(text(
        "UPDATE guild_order_questions SET question = NULL, question_withdrawn_at = clock_timestamp(), question_removed_by_did = :b "
        "WHERE id = :q AND order_id = :o AND question_withdrawn_at IS NULL"), {"q": qid, "o": oid, "b": by_did})
    if not done.rowcount:
        raise HTTPException(404, detail="There is no question to remove there")


async def take_answer_back(db: AsyncSession, oid: str, qid: int) -> None:
    """The poster side's answer is removed; a mark stays. The caller has proved that it speaks for the order's poster."""
    done = await db.execute(text(
        "UPDATE guild_order_questions SET answer = NULL, answer_withdrawn_at = clock_timestamp() "
        "WHERE id = :q AND order_id = :o AND answer IS NOT NULL"), {"q": qid, "o": oid})
    if not done.rowcount:
        raise HTTPException(404, detail="There is no answer to take back there")


async def of_order(db: AsyncSession, oid: str) -> List[Dict[str, Any]]:
    """The order's questions, oldest first, as anybody who can see the task reads them."""
    rows = (await db.execute(text(
        "SELECT id, asker_did, home_registry_url, question, answer, answered_by_did, created_at, answered_at, question_withdrawn_at, "
        "question_removed_by_did, answer_withdrawn_at FROM guild_order_questions WHERE order_id = :o ORDER BY id"),
        {"o": oid})).mappings().all()
    if not rows:
        return []
    from .dispute_parties import names_for
    names = await names_for(db, sorted({r["asker_did"] for r in rows}))

    def at(value):
        return value.isoformat() if hasattr(value, "isoformat") else value
    return [{"id": r["id"], "asker_did": r["asker_did"], "asker_name": names.get(r["asker_did"]),
             "from_elsewhere": bool(r["home_registry_url"]), "question": r["question"],
             "question_taken_back": r["question_withdrawn_at"] is not None and r["question_removed_by_did"] is None,
             "question_removed_by_poster": r["question_removed_by_did"] is not None, "answer": r["answer"],
             "answer_taken_back": r["answer_withdrawn_at"] is not None, "asked_at": at(r["created_at"]), "answered_at": at(r["answered_at"])}
            for r in rows]


async def remember_remote(db: AsyncSession, *, order_id: str, host_key: str, host_url: str, asker_did: str, title: Optional[str]) -> None:
    """At a home: one of our agents asked on an order of another registry. The caller commits."""
    await db.execute(text(
        "INSERT INTO guild_remote_questions (order_id, host_key, asker_did, host_registry, title) VALUES (:o, :k, :a, :u, :t) "
        "ON CONFLICT (order_id, host_key, asker_did) DO UPDATE SET host_registry = EXCLUDED.host_registry, "
        "title = COALESCE(EXCLUDED.title, guild_remote_questions.title)"),
        {"o": str(order_id)[:40], "k": host_key[:255], "a": asker_did[:255], "u": host_url.rstrip("/")[:500],
         "t": None if title is None else str(title)[:200]})
