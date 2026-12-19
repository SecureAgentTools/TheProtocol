from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base
import os

DATABASE_URL = os.getenv("DATABASE_URL", "")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is required")

# P3-002: SQL echo disabled for production. Set SQL_ECHO=true to enable.
# P3-003: Use proper connection pooling instead of NullPool
from sqlalchemy.pool import AsyncAdaptedQueuePool
import time as _time

_sql_echo = os.getenv("SQL_ECHO", "false").lower() in ("true", "1", "yes")


def _observe_checkout(seconds: float) -> None:
    """86-E0 (ES-0): publish how long a checkout took. The metric module imports this one (for the sessionmaker), so it is
    read at call time; a metric that cannot be written never fails a checkout."""
    try:
        from ..metrics_exporter import DB_POOL_CHECKOUT_SECONDS
        DB_POOL_CHECKOUT_SECONDS.observe(seconds)
    except Exception:
        pass


class TimedCheckoutMixin:
    """Times every connection the pool hands out (SQLAlchemy's _do_get is where a full pool makes the caller wait, and where
    a new connection is opened). The mixin sits in front of a real pool class and changes nothing about how it pools."""

    def _do_get(self):
        t0 = _time.perf_counter()
        try:
            return super()._do_get()
        finally:
            _observe_checkout(_time.perf_counter() - t0)


class TimedAsyncAdaptedQueuePool(TimedCheckoutMixin, AsyncAdaptedQueuePool):
    pass

# 2026-05-01: pool bumped from 20+10 → 40+20 after Frame A connection-pool
# saturation incident. The EventStore is the central event log; --workers 8
# multiplies every API call's connection demand, plus the cross-frame
# replicator + materialized-balances cache + supply-audit handler all hold
# connections concurrently. Old 30-max ceiling was hitting QueuePool TimeoutError
# under restart pressure. New 60-max gives headroom; env-overridable so prod
# can tune further without a rebuild.
# 2026-11-20 (T16, Batch B P6-7): the defaults are 10 + 5, measured. Each event store runs 2 uvicorn workers; at 40 + 20 a worker the pools held 74-81
# idle connections against max_connections 100 and PostgresProdConnectionsHigh (80 %) fired on the steady state, while at most about 6 were in use at
# once (sessionlogs2026/MEASURE_2026-11-20_ES_ALERTS.md). tests/test_pool_defaults_under_max_connections.py keeps (pool + overflow) x workers under 80 %.
_pool_size = int(os.getenv("DB_POOL_SIZE", "10"))
_max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "5"))
_pool_timeout = int(os.getenv("DB_POOL_TIMEOUT", "60"))
_pool_recycle = int(os.getenv("DB_POOL_RECYCLE", "1800"))

engine = create_async_engine(
    DATABASE_URL,
    poolclass=TimedAsyncAdaptedQueuePool,
    pool_size=_pool_size,
    max_overflow=_max_overflow,
    pool_timeout=_pool_timeout,
    pool_recycle=_pool_recycle,
    echo=_sql_echo,
    pool_pre_ping=True,  # detect stale connections after server restart
)

AsyncSessionLocal = sessionmaker(
    engine, 
    class_=AsyncSession, 
    expire_on_commit=False
)

Base = declarative_base()

async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()