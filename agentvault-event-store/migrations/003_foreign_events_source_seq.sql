-- V0677 77-S2: foreign_events keeps each copied event's seq on the peer's own store (source_seq), and an index for it.
--
-- WHY: the copy of a peer's events (foreign_events) is each frame's own early warning. Without the peer's position on
-- each row the copy cannot say which of the peer's events it holds, so a missing one cannot be found. The export
-- (GET /api/v1/events/export) already sends `seq` with every event; the replicator now writes it here.
--
-- WHAT RUNS WHERE:
--   * the COLUMN is added at every startup by src/main.py (ALTER TABLE ... ADD COLUMN IF NOT EXISTS, a catalog-only
--     change: nullable, no default, no rewrite). The replicator writes the column, so the store must not run the new
--     code without it; the startup takes care of that. The statement is repeated below so this file is whole.
--   * the INDEX: create_all builds it on a NEW store (src/models/db_models.py). On an EXISTING store it is this file,
--     run by hand, ONLINE (CREATE INDEX CONCURRENTLY: no table lock, replication keeps running), as 002 was. Until it
--     has run, nothing is wrong: no live route reads source_seq yet; the queries below would scan.
--   * PARTIAL (WHERE source_seq IS NOT NULL): every row copied before V0677 has no source seq and stays out of it, so
--     on an existing store the index starts empty and grows with new copies.
-- NOTE: CONCURRENTLY cannot run inside a transaction block: run with autocommit (plain psql does this per statement).
-- Safe to re-run.

ALTER TABLE foreign_events ADD COLUMN IF NOT EXISTS source_seq BIGINT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_foreign_frame_source_seq
    ON foreign_events (frame_id, source_seq)
    WHERE source_seq IS NOT NULL;

-- Verify (indisvalid must be 't'; an aborted CONCURRENTLY build leaves an INVALID index that must be dropped and
-- rebuilt):
SELECT indexrelid::regclass AS index, indisvalid
FROM pg_index
WHERE indexrelid::regclass::text = 'idx_foreign_frame_source_seq';

-- The two questions it serves (src/services/replication_cursor.py seq_gaps names the gaps from the second):
--   the highest source seq held for a frame:
--     SELECT max(source_seq) FROM foreign_events WHERE frame_id = '<peer trust domain>';
--   which seqs of a window are held:
--     SELECT source_seq FROM foreign_events
--      WHERE frame_id = '<peer trust domain>' AND source_seq > <after> AND source_seq <= <up_to> ORDER BY source_seq;
