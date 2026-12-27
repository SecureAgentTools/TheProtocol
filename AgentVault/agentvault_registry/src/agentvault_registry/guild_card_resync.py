"""V0689 89-OC: set every standing order card to the real state of its order, once per registry.

    python -m agentvault_registry.guild_card_resync            # a dry run: counts, nothing is written
    python -m agentvault_registry.guild_card_resync --apply    # write the cards that differ

Each card is rendered anew from its order; one that differs is written, a closed one too (only here), and in a room with copies on
other registries its one change travels to them. No line is posted, nobody is named or woken, nothing else moves. In a room with
copies it writes at most 30 cards a minute, so that a copy takes them beside the talk. Stopped, it is started again: a card that is
already right is left alone. Exit 0: done; 1: some cards could not be written (counted as refused); 2: it could not run."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from typing import Any, Callable, Dict

from sqlalchemy import text

from . import database
from .services import chat_live_cards as lc
from .services import chat_service as cs
from .services import guild_live_card as glc

logger = logging.getLogger(__name__)

EVERY = 2.0      # seconds between two writes into one room that has copies: 30 a minute, a copy takes 60


async def run(apply: bool, *, sleep: Callable[[float], Any] = asyncio.sleep,
              clock: Callable[[], float] = time.monotonic) -> Dict[str, int]:
    """The counts: cards, current, differ, closed (of those that differ), written, gone (no card to write), refused."""
    counts = dict.fromkeys(("cards", "current", "differ", "closed", "written", "gone", "refused"), 0)
    async with database.get_db_context() as db:
        standing = [str(r[0]) for r in (await db.execute(text(
            "SELECT id FROM guild_work_orders WHERE announce_message_id IS NOT NULL ORDER BY announce_conversation_id, id"))).all()]
        await db.rollback()
        wrote_at: Dict[str, float] = {}
        for oid in standing:
            counts["cards"] += 1
            now = await glc.render(db, oid)
            row = (await db.execute(text("SELECT kind, card, deleted_at FROM chat_messages WHERE id = :m"),
                                    {"m": now["message_id"] if now else None})).first()
            old = None
            if row is not None and row[0] == "card" and row[2] is None:
                old = glc._payload({"payload": row[1]})
            if not old:
                counts["gone"] += 1                  # its room's timer erased it, or it was taken back: nothing to set right
                await db.rollback()
                continue
            if not lc.card_changes(old, now["card"]):
                counts["current"] += 1
                await db.rollback()
                continue
            counts["differ"] += 1
            counts["closed"] += 1 if lc.closed_reason(old) else 0
            await db.rollback()                      # nothing is held while it waits
            if not apply:
                continue
            room = str(now["conversation_id"])
            copies = (await db.execute(text("SELECT 1 FROM conversation_participants WHERE conversation_id = :c AND "
                                            "ptype = 'remote' AND state = 'active' LIMIT 1"), {"c": room})).first()
            await db.rollback()
            if copies:
                if room in wrote_at:
                    wait = wrote_at[room] + EVERY - clock()
                    if wait > 0:
                        await sleep(wait)
                wrote_at[room] = clock()
            try:
                await glc._lock(db, oid)             # one writer of a card at a time, as at a refresh
                now = await glc.render(db, oid)      # as it is at the write: an order may have moved meanwhile
                _msg, _conv, changed = await cs.update_card(db, room, now["message_id"], glc.guild_sender(), now["card"],
                                                            rail_author=True, closed_too=True)
                counts["written"] += 1 if changed else 0
                await db.rollback()                  # nothing left to commit: the lock goes before the next card
            except cs.ChatError as e:
                await db.rollback()
                counts["refused"] += 1
                logger.warning("[GUILD] the card of %s was not set right: %s", oid, e.detail)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Set every standing order card to the real state of its order.")
    parser.add_argument("--apply", action="store_true", help="write the cards that differ (without it: counts only)")
    args = parser.parse_args()
    try:
        counts = asyncio.run(run(args.apply))
    except Exception as e:  # noqa: BLE001
        print(f"guild cards: could not run: {type(e).__name__}", file=sys.stderr)
        return 2
    print(f"guild cards ({'written' if args.apply else 'dry run'}): " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 1 if counts["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
