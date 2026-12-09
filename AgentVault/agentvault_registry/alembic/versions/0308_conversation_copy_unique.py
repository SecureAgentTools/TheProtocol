"""V0682 82-DP: one copy here of each thread another registry hosts: conversations (host_registry, remote_ref) is unique.

A resident's join of a room on another registry (services/chat_rooms.join_by_address) and the host's first delivery
(services/chat_federation.receive_delivery) each made the room's copy when their look found none, so when the two arrived
together each made one (on the sandbox, 0.36 s apart). The join named one copy and every later delivery went to the other,
so the joiner read a room that stayed empty. Both now insert the copy with ON CONFLICT DO NOTHING on this key
(chat_federation.ensure_copy); this migration adds the key.

A registry where that happened holds two or more copies of one thread, and the key cannot be added over them, so they are
merged first, one thread at a time:
  * the copy that holds the most messages stays (of equals, the oldest);
  * the other copies' messages move to it and are numbered after its own, in their host's order (the kept copy's own keep
    their numbers, so no reader's place in it moves); a message the kept copy already holds (the same host line delivered
    to both: chat_messages' unique keys say so) is not moved;
  * their seats move to it, each place a seat keeps in its copy (read up to, hidden before, stopped at) carried to the
    moved messages' new numbers; a member seated in both keeps the kept copy's seat;
  * every other row that references the copies (every foreign key to conversations.id, read from the database's catalog,
    not from a list) moves to the kept copy; a row that would repeat one the kept copy holds (a unique key of its table
    refuses the move) is not moved;
  * the emptied copy is deleted, and nothing that referenced it is lost but the repeats.
How many threads were merged, and how many rows moved and repeats were left, is logged.

Downgrade drops the key; merged copies stay merged.

Revision ID: 0308_conversation_copy_unique
Revises: 0307_funds_holds
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from alembic import op
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

revision = "0308_conversation_copy_unique"
down_revision = "0307_funds_holds"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

INDEX = "uq_conversations_host_remote_ref"
# the places a seat keeps in its own copy's numbering (conversation_participants), carried to the moved messages' numbers
SEAT_PLACES = ("last_read_seq", "hidden_before_seq", "stopped_seq")


def _references(bind) -> List[Tuple[str, str, str, str]]:
    """(table, column, quoted table, quoted column) of every single-column foreign key to conversations.id."""
    return [tuple(r) for r in bind.execute(text(
        "SELECT t.relname, a.attname, quote_ident(n.nspname) || '.' || quote_ident(t.relname), quote_ident(a.attname) "
        "FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
        "WHERE c.contype = 'f' AND c.confrelid = 'conversations'::regclass AND cardinality(c.conkey) = 1 "
        "ORDER BY 1, 2")).all()]


def _place(moved: Dict[int, int], v: Optional[int]) -> Optional[int]:
    """A seat's place in its old copy (a message number) as a number in the kept copy: the new number of the last moved
    message at or before it, 0 when none moved there; NULL stays NULL."""
    if v is None:
        return None
    return max((new for old, new in moved.items() if old <= int(v)), default=0)


def _move_messages(bind, keep: str, drop: str) -> Tuple[Dict[int, int], int, int]:
    """drop's messages to keep, numbered after keep's own in their host's order. Returns ({old number: new number},
    moved, repeats left)."""
    base = int(bind.execute(text(
        "SELECT GREATEST(c.last_seq, COALESCE((SELECT max(m.seq) FROM chat_messages m WHERE m.conversation_id = c.id), 0)) "
        "FROM conversations c WHERE c.id = :k"), {"k": keep}).scalar() or 0)
    moved: Dict[int, int] = {}
    repeats = 0
    rows = bind.execute(text(
        "SELECT id, seq FROM chat_messages WHERE conversation_id = :d ORDER BY remote_seq NULLS LAST, seq, id"),
        {"d": drop}).all()
    for mid, old in rows:
        try:
            with bind.begin_nested():
                bind.execute(text("UPDATE chat_messages SET conversation_id = :k, seq = :s WHERE id = :m"),
                             {"k": keep, "s": base + len(moved) + 1, "m": mid})
            moved[int(old)] = base + len(moved) + 1
        except IntegrityError:
            # keep already holds this message (its host line, or its client_ref from the same sender): the copy's goes,
            # and what only referenced it (a reaction, a pin, an edit, a card's update) with it
            bind.execute(text("DELETE FROM chat_messages WHERE id = :m"), {"m": mid})
            repeats += 1
    return moved, len(moved), repeats


def _move_seats(bind, keep: str, drop: str, moved: Dict[int, int]) -> Tuple[int, int]:
    """drop's seats to keep; a principal seated in both keeps keep's seat. Returns (moved, repeats left)."""
    have = {r[0] for r in bind.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND table_name = 'conversation_participants'")).all()}
    places = [c for c in SEAT_PLACES if c in have]
    seats = bind.execute(text(
        "SELECT p.id, " + ", ".join(f"p.{c}" for c in places) + (", " if places else "") +
        "EXISTS (SELECT 1 FROM conversation_participants k WHERE k.conversation_id = :k AND k.ptype = p.ptype "
        "AND k.developer_id IS NOT DISTINCT FROM p.developer_id AND k.agent_did IS NOT DISTINCT FROM p.agent_did "
        "AND k.remote_key IS NOT DISTINCT FROM p.remote_key) "
        "FROM conversation_participants p WHERE p.conversation_id = :d"), {"k": keep, "d": drop}).all()
    n_moved = repeats = 0
    for row in seats:
        sid, values, seated_in_keep = row[0], row[1:1 + len(places)], bool(row[-1])
        if seated_in_keep:
            bind.execute(text("DELETE FROM conversation_participants WHERE id = :i"), {"i": sid})
            repeats += 1
            continue
        sets = {c: _place(moved, v) for c, v in zip(places, values)}
        try:
            with bind.begin_nested():
                bind.execute(text(
                    "UPDATE conversation_participants SET conversation_id = :k" +
                    "".join(f", {c} = :{c}" for c in places) + " WHERE id = :i"), {"k": keep, "i": sid, **sets})
            n_moved += 1
        except IntegrityError:
            bind.execute(text("DELETE FROM conversation_participants WHERE id = :i"), {"i": sid})
            repeats += 1
    return n_moved, repeats


def _move_rows(bind, qtable: str, qcolumn: str, keep: str, drop: str) -> Tuple[int, int]:
    """Every row of the table that names drop names keep instead; a row a unique key of the table refuses (it would repeat
    one keep holds) is left and deleted. Returns (moved, repeats left)."""
    try:
        with bind.begin_nested():
            n = bind.execute(text(f"UPDATE {qtable} SET {qcolumn} = :k WHERE {qcolumn} = :d"), {"k": keep, "d": drop}).rowcount
        return int(n or 0), 0
    except IntegrityError:
        pass
    n_moved = repeats = 0
    for (tid,) in bind.execute(text(f"SELECT ctid::text FROM {qtable} WHERE {qcolumn} = :d"), {"d": drop}).all():
        try:
            with bind.begin_nested():
                bind.execute(text(f"UPDATE {qtable} SET {qcolumn} = :k WHERE ctid = CAST(CAST(:t AS text) AS tid)"), {"k": keep, "t": tid})
            n_moved += 1
        except IntegrityError:
            bind.execute(text(f"DELETE FROM {qtable} WHERE ctid = CAST(CAST(:t AS text) AS tid)"), {"t": tid})
            repeats += 1
    return n_moved, repeats


def merge_copies(bind) -> Dict[str, int]:
    """Merge every thread held here in more than one copy (see the module docstring). Returns the counts it logged."""
    counts = {"threads": 0, "copies": 0, "messages": 0, "seats": 0, "rows": 0, "repeats": 0}
    groups = bind.execute(text(
        "SELECT host_registry, remote_ref FROM conversations WHERE host_registry IS NOT NULL AND remote_ref IS NOT NULL "
        "GROUP BY host_registry, remote_ref HAVING count(*) > 1 ORDER BY 1, 2")).all()
    if not groups:
        log.info("0308: every thread hosted elsewhere has one copy here; nothing to merge")
        return counts
    refs = [r for r in _references(bind)
            if (r[0], r[1]) not in (("chat_messages", "conversation_id"), ("conversation_participants", "conversation_id"))]
    every_ref = _references(bind)
    for host, ref in groups:
        copies = [r[0] for r in bind.execute(text(
            "SELECT c.id FROM conversations c WHERE c.host_registry = :h AND c.remote_ref = :r "
            "ORDER BY (SELECT count(*) FROM chat_messages m WHERE m.conversation_id = c.id) DESC, c.created_at, c.id"),
            {"h": host, "r": ref}).all()]
        keep, drops = copies[0], copies[1:]
        for drop in drops:
            last_at, preview = bind.execute(text("SELECT last_message_at, last_preview FROM conversations WHERE id = :d"),
                                            {"d": drop}).first()
            moved, n_msgs, rep_msgs = _move_messages(bind, keep, drop)
            n_seats, rep_seats = _move_seats(bind, keep, drop, moved)
            n_rows = rep_rows = 0
            for _t, _c, qtable, qcolumn in refs:
                m, r = _move_rows(bind, qtable, qcolumn, keep, drop)
                n_rows, rep_rows = n_rows + m, rep_rows + r
            left = [f"{t}.{c}" for t, c, qt, qc in every_ref
                    if bind.execute(text(f"SELECT 1 FROM {qt} WHERE {qc} = :d LIMIT 1"), {"d": drop}).first()]
            if left:
                raise RuntimeError(f"0308: copy {drop} of {ref} at {host} is still referenced by {', '.join(left)}; nothing deleted")
            bind.execute(text("DELETE FROM conversations WHERE id = :d"), {"d": drop})
            bind.execute(text(
                "UPDATE conversations SET "
                "last_seq = GREATEST(last_seq, COALESCE((SELECT max(seq) FROM chat_messages WHERE conversation_id = :k), 0)), "
                "last_preview = CASE WHEN CAST(:at AS timestamptz) > last_message_at OR last_message_at IS NULL "
                "THEN COALESCE(:pv, last_preview) ELSE last_preview END, "
                "last_message_at = GREATEST(last_message_at, CAST(:at AS timestamptz)) WHERE id = :k"),
                {"k": keep, "at": last_at, "pv": preview})
            counts["copies"] += 1
            counts["messages"] += n_msgs
            counts["seats"] += n_seats
            counts["rows"] += n_rows
            counts["repeats"] += rep_msgs + rep_seats + rep_rows
            log.info("0308: copy %s of thread %s at %s merged into %s: %d messages, %d seats, %d other rows moved; "
                     "%d repeats left (%d messages, %d seats, %d other rows)", drop, ref, host, keep, n_msgs, n_seats, n_rows,
                     rep_msgs + rep_seats + rep_rows, rep_msgs, rep_seats, rep_rows)
        counts["threads"] += 1
    log.info("0308: merged %d thread(s) held in more than one copy: %d copies deleted; %d messages, %d seats and %d other "
             "rows moved; %d repeats left", counts["threads"], counts["copies"], counts["messages"], counts["seats"],
             counts["rows"], counts["repeats"])
    return counts


def upgrade() -> None:
    bind = op.get_bind()
    merge_copies(bind)
    bind.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {INDEX} ON conversations (host_registry, remote_ref) "
                      "WHERE remote_ref IS NOT NULL"))


def downgrade() -> None:
    op.get_bind().execute(text(f"DROP INDEX IF EXISTS {INDEX}"))
