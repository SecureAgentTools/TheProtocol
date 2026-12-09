"""Payment tokens already used, kept in a SQLite file (V0683 83-PB): PaymentVerifier(seen_store=...).

The registry keeps a consumed payment token valid when it is verified again, so a retry of the same delivery works;
an agent that bills per call remembers the tokens it has served, and refuses one it has seen (reject_reused_tokens).
In memory that holds for one process until it restarts. This store keeps the memory in a file: it holds across
restarts, and across processes that share the file.

Only a SHA-256 of each key is written (the token's id, or the token itself when the registry names no id), with the time
it was first used. Rows older than keep_days are deleted, at most once an hour: a payment token lives an hour at most,
so the default of 30 days is far longer than a token can be used again.
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional, Union

TABLE = "tp_payment_tokens_used"
PRUNE_EVERY_S = 3600.0


class SqliteSeenTokens:
    """claim(key): True the first time a key is claimed, False every time after."""

    def __init__(self, path: Union[str, Path], *, keep_days: float = 30.0, clock=time.time) -> None:
        if keep_days <= 0:
            raise ValueError("keep_days must be more than 0")
        self.path = Path(path)
        self.keep_s = float(keep_days) * 86400.0
        self._clock = clock
        self._lock = threading.Lock()
        self._pruned_at: Optional[float] = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), timeout=10.0, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA busy_timeout = 10000")
        self._db.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (key_sha256 TEXT PRIMARY KEY, first_used_at REAL NOT NULL)")

    @staticmethod
    def _digest(key: str) -> str:
        return hashlib.sha256(str(key).encode("utf-8")).hexdigest()

    def claim(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            cur = self._db.execute(f"INSERT OR IGNORE INTO {TABLE} (key_sha256, first_used_at) VALUES (?, ?)",
                                   (self._digest(key), now))
            fresh = cur.rowcount == 1
            if self._pruned_at is None or now - self._pruned_at >= PRUNE_EVERY_S:
                self._db.execute(f"DELETE FROM {TABLE} WHERE first_used_at < ?", (now - self.keep_s,))
                self._pruned_at = now
        return fresh

    def seen(self, key: str) -> bool:
        with self._lock:
            row = self._db.execute(f"SELECT 1 FROM {TABLE} WHERE key_sha256 = ?", (self._digest(key),)).fetchone()
        return row is not None

    def close(self) -> None:
        with self._lock:
            self._db.close()
