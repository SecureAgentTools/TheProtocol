"""The audit log's table for a test world that is built from the models.

`security_audit_logs` has a declarative base of its own (security_oauth/audit_logger.py); on a registry the migrations make it. So
`models.Base.metadata.create_all` alone leaves a world without it, and an act that keeps its words there (services/act_words.py) fails
on the missing table. Call this inside the same connection, after the schema was made anew.
"""
from __future__ import annotations

from sqlalchemy import text


async def make(conn) -> None:
    """The audit log's table and its type of events, in this connection's transaction."""
    from agentvault_registry.security_oauth import audit_logger as al
    values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
    await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
    await conn.run_sync(al.Base.metadata.create_all)
