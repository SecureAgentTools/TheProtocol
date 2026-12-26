from sqlalchemy import Column, String, DateTime, Integer, BigInteger, Boolean, Index, UniqueConstraint, Sequence, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from ..database.connection import Base
import uuid
from datetime import datetime, timezone

class EventModel(Base):
    __tablename__ = "events"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type = Column(String(100), nullable=False)
    aggregate_id = Column(String(255), nullable=False)
    aggregate_type = Column(String(50), nullable=False, default="Agent")
    data = Column(JSONB, nullable=False)
    event_metadata = Column(JSONB, default=dict)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    version = Column(Integer, nullable=False)
    source_service = Column(String(50), nullable=False)
    # TITANIUM VAULT D1: Idempotency key for exactly-once event delivery
    # Nullable for backward compat with existing events. Unique where present.
    idempotency_key = Column(String(255), nullable=True, unique=True, index=True)
    # Federation: Track which operator submitted this event (null for origin/internal)
    source_operator_id = Column(String(36), nullable=True)

    # 2026-05-02 (Round 4): monotonic INSERT-time cursor for cross-frame
    # replication. The `timestamp` column is set at event-emit time, which
    # under Kafka-async persistence (EVENTSTORE_HTTP_VIA_KAFKA=true) can
    # land in events table OUT OF ORDER vs other concurrent emissions —
    # a replicator using `timestamp > since` as cursor would skip events
    # whose timestamp predates a watermark that already advanced past them.
    # `seq` is filled by the DB sequence at INSERT time, strictly monotonic
    # in commit order. Replicator queries `seq > since_seq` for race-free
    # exactly-once-eventual replication. Nullable for backwards compat with
    # rows persisted before the migration.
    seq = Column(BigInteger, Sequence("events_seq_seq"), nullable=True, index=True)

    __table_args__ = (
        Index("idx_aggregate_id", "aggregate_id"),
        Index("idx_event_type", "event_type"),
        Index("idx_timestamp", "timestamp"),
        Index("idx_aggregate_timestamp", "aggregate_id", "timestamp"),
        # V0683 83-TR: the money walk's lookups (routers/forensics.py POST /edges): who was paid, and the events of one
        # cross-frame transfer, swap or route. Partial: only the events carrying the field. create_all builds them on a
        # NEW store; an existing store builds them CONCURRENTLY by hand (migrations/004_forensic_edges_indexes.sql).
        *(Index(f"idx_events_data_{f}", text(f"(data ->> '{f}')"), postgresql_where=text(f"(data ->> '{f}') IS NOT NULL"))
          for f in ("to", "transfer_id", "swap_id", "route_id")),
    )


class ForeignEventModel(Base):
    """SF-4: Events replicated from other sovereign frames (read-only audit trail)."""
    __tablename__ = "foreign_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    frame_id = Column(String(255), nullable=False)
    source_event_id = Column(UUID(as_uuid=True), nullable=False)
    event_type = Column(String(100), nullable=False)
    aggregate_id = Column(String(255), nullable=False)
    data = Column(JSONB, nullable=False)
    timestamp = Column(DateTime(timezone=True), nullable=False)
    source_service = Column(String(50), nullable=True)
    idempotency_key = Column(String(255), nullable=True)
    replicated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    # V0677 77-S2: never set True. It would mean "the peer's store signed this event and the signature checked", and the
    # export carries no signature to check (tests/test_replication_never_verified.py).
    verified = Column(Boolean, default=False)
    # V0677 77-S2: the event's seq on the peer's own store (the export's `seq`), so the copy can say which of the peer's
    # positions it holds. Nullable: rows copied before V0677 have none. An existing table gains it at startup (main.py)
    # and its index from migrations/003_foreign_events_source_seq.sql; create_all builds both on a new store.
    source_seq = Column(BigInteger, nullable=True)
    # V0686 86-E1: the order this store inserted the copy in (services/foreign_local_seq.py): the cursor of GET /events/foreign's `since_local_seq`.
    # The sequence's value is drawn by the INSERT itself (the same declaration as events.seq above, so a row built through the ORM is numbered and
    # not written with an explicit NULL), and the database default (nextval of foreign_events_local_seq, added at startup) numbers a writer that
    # names no column; rows copied before V0686 have none. The index is built CONCURRENTLY by hand on an existing store
    # (migrations/005_foreign_events_local_seq.sql).
    local_seq = Column(BigInteger, Sequence("foreign_events_local_seq"), nullable=True)

    __table_args__ = (
        UniqueConstraint("frame_id", "source_event_id", name="uq_foreign_frame_event"),
        Index("idx_foreign_frame_ts", "frame_id", "timestamp"),
        Index("idx_foreign_event_type", "event_type"),
        Index("idx_foreign_aggregate", "aggregate_id"),
        # Serves "the highest source seq held for a frame" and "which seqs of a window are held" (seq_gaps). Partial:
        # the rows copied before V0677 (NULL) stay out of it.
        Index("idx_foreign_frame_source_seq", "frame_id", "source_seq", postgresql_where=text("source_seq IS NOT NULL")),
        # V0686 86-E1: serves "the rows after local_seq N, in order" (GET /events/foreign since_local_seq). Partial: the rows copied before V0686 stay out.
        Index("idx_foreign_local_seq", "local_seq", postgresql_where=text("local_seq IS NOT NULL")),
    )


class CrossFramePeerModel(Base):
    """SF-4 WS3.5 (2026-04-21): dynamic cross-frame peer registry.

    Replaces the static CROSS_FRAME_PEERS env var with a DB-backed list so
    new frames can be registered/suspended at runtime without restarting
    the EventStore container. The replicator supervisor loop re-reads this
    table every cycle and spawns/cancels per-peer polling tasks accordingly.

    The `last_timestamp` watermark is persisted here (moved from an
    in-process dict) so restarts don't re-fetch the last 7 days of events.
    """
    __tablename__ = "cross_frame_peers"

    frame_id = Column(String(255), primary_key=True)
    url = Column(String(500), nullable=False)
    status = Column(String(20), nullable=False, default="active")  # active | suspended | removed
    last_timestamp = Column(DateTime(timezone=True), nullable=True)  # legacy timestamp watermark (kept for display + 2pc fallback)
    # 2026-05-02 (Round 4): monotonic INSERT-time cursor watermark. Pairs
    # with EventModel.seq. Avoids the Kafka-async race where events with
    # timestamp T1 land in events table AFTER an event with timestamp T2 (T2>T1)
    # has already advanced last_timestamp past T1.
    last_seq = Column(BigInteger, nullable=False, server_default="0")
    added_by = Column(String(200), nullable=True)  # actor (admin email / 'env-bootstrap' / etc)
    added_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("idx_cross_frame_peer_status", "status"),
    )


class CrossFrameCopyPointModel(Base):
    """87-ES2: where the copy of one peer's events stops being complete, and by which list it is partial from there.

    Appended when this store starts to copy by `read` (or goes back to `all`), and again when the list changes while it reads: one row each
    time, with the peer's position at that moment (`from_seq`). Nothing updates or deletes a row. A peer with no row has been copied
    completely, as far as the copy goes. The audit page and the nightly skip check read it (services/copy_points.py).
    """
    __tablename__ = "cross_frame_copy_points"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    frame_id = Column(String(255), nullable=False)
    mode = Column(String(8), nullable=False)  # all | read
    from_seq = Column(BigInteger, nullable=False)  # the peer's position when this setting began: events above it are copied by it
    at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    types = Column(JSONB, nullable=True)  # the list under `read`; None under `all`
    types_sha = Column(String(64), nullable=True)  # services/foreign_copy.digest of the list; None under `all`

    __table_args__ = (
        Index("idx_cross_frame_copy_points_frame", "frame_id", "id"),
    )