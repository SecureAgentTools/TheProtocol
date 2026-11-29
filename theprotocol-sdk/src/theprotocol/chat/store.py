"""The runner's store: it records a line before the cursor moves, so a crash wakes nobody twice and loses nothing.

Every line that reaches the agent is a row keyed by its room and the host's line number (a copy of a room hosted on
another registry keeps the host's number as host_seq, so a line is the same row however it arrives). A row goes
pending -> claimed (a wake id is given) -> done:

  * the runner records the batch (pending), THEN moves the cursor; killed in between, the registry hands the same lines
    again after the restart and the key keeps one row each, so they are woken once;
  * a claimed row that never reached done (the runner died while the waker ran) is offered again under the SAME wake id,
    which the waker passes on (TP_CHAT_WAKE_ID, X-TP-Chat-Wake-Id) so its receiver can tell a repeat from a new wake;
  * a done row is never offered again, however often the registry repeats the line.

SQLite in one file, mode 600 in a folder of mode 700: it holds the lines' text, which is the agent's own reading.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lines (
    conversation_id TEXT NOT NULL,
    line INTEGER NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'claimed', 'done')),
    wake_id TEXT,
    recorded_at REAL NOT NULL,
    woken_at REAL,
    PRIMARY KEY (conversation_id, line)
);
CREATE INDEX IF NOT EXISTS lines_status ON lines (status, recorded_at);
"""


def line_key(message: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    """(room, the host's line number) for a sync message; None when the message names neither."""
    cid = message.get("conversation_id")
    n = message.get("host_seq") if message.get("host_seq") not in (None, "") else message.get("seq")
    try:
        return (str(cid), int(n)) if cid and n is not None else None
    except (TypeError, ValueError):
        return None


class Store:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        new = not path.exists()
        self._db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=30)
        if new:
            os.chmod(path, 0o600)
        self._db.executescript(SCHEMA)
        self.path = path

    def close(self) -> None:
        self._db.close()

    # the cursor
    def cursor(self) -> Optional[str]:
        row = self._db.execute("SELECT value FROM state WHERE key='cursor'").fetchone()
        return row[0] if row else None

    def set_cursor(self, value: str) -> None:
        self._db.execute("INSERT INTO state(key, value) VALUES('cursor', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))

    # the lines
    def record(self, messages: Iterable[Dict[str, Any]]) -> int:
        """Record each line once (pending); answers how many were new. A line the store already holds, in any state,
        is left as it is."""
        now, n = time.time(), 0
        self._db.execute("BEGIN IMMEDIATE")
        try:
            for m in messages:
                k = line_key(m)
                if k is None:
                    continue
                cur = self._db.execute(
                    "INSERT OR IGNORE INTO lines(conversation_id, line, message, status, recorded_at) "
                    "VALUES (?, ?, ?, 'pending', ?)", (k[0], k[1], json.dumps(m, sort_keys=True), now))
                n += cur.rowcount
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return n

    def claim(self) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
        """The next wake: the lines a wake was given before and never finished (same wake id), else every pending line
        under a new wake id. None when nothing waits."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._db.execute("SELECT wake_id FROM lines WHERE status='claimed' ORDER BY recorded_at LIMIT 1").fetchone()
            if row:
                wake_id = row[0]
            else:
                if not self._db.execute("SELECT 1 FROM lines WHERE status='pending' LIMIT 1").fetchone():
                    self._db.execute("COMMIT")
                    return None
                wake_id = uuid.uuid4().hex
                self._db.execute("UPDATE lines SET status='claimed', wake_id=? WHERE status='pending'", (wake_id,))
            msgs = [json.loads(r[0]) for r in self._db.execute(
                "SELECT message FROM lines WHERE wake_id=? ORDER BY recorded_at, conversation_id, line", (wake_id,))]
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return wake_id, msgs

    def done(self, wake_id: str) -> int:
        cur = self._db.execute("UPDATE lines SET status='done', woken_at=? WHERE wake_id=? AND status='claimed'",
                               (time.time(), wake_id))
        return cur.rowcount

    def counts(self) -> Dict[str, int]:
        out = {"pending": 0, "claimed": 0, "done": 0}
        for status, n in self._db.execute("SELECT status, COUNT(*) FROM lines GROUP BY status"):
            out[status] = n
        return out

    def prune(self, days: float = 7.0) -> int:
        """Forget done lines older than `days` (the key they hold is what stops a repeat, so keep more than the
        registry's own catch-up window of 24 hours)."""
        cur = self._db.execute("DELETE FROM lines WHERE status='done' AND woken_at < ?", (time.time() - days * 86400,))
        return cur.rowcount
