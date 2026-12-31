"""The bell's table for a test world that is built from the models.

`notification_feed` has no model; on a registry migration 0139 makes it. `models.Base.metadata.create_all` alone leaves a world
without it, and what writes a bell row in its own transaction fails there. Call `make` inside the same connection, after the models'
tables stand: it runs that migration's own statements.
"""
from __future__ import annotations

import importlib.util
import pathlib

_MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0139_notification_feed.py"


def _upgrade(sync_conn) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location("_bell_migration", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(sync_conn)):
        module.upgrade()


async def make(conn) -> None:
    """The bell's table and its indexes, in this connection's transaction."""
    await conn.run_sync(_upgrade)
