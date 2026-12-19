-- V0686 86-E1: foreign_events gets its own insert order (local_seq), so the reactors' poller can follow the copy with a cursor.
--
-- WHY: the copy keeps the peer's seq (source_seq) and the time it was copied, and neither is an order of insertion on THIS store. A cursor over the
-- event timestamp moves only on an event of the reactor's own type and skips an event that arrives late. local_seq is drawn from
-- foreign_events_local_seq at INSERT; GET /api/v1/events/foreign?since_local_seq=N answers the rows after N up to the settled value of that
-- sequence (src/services/settled_bound.py).
--
-- WHAT RUNS WHERE:
--   * the SEQUENCE, the COLUMN and its DEFAULT are added at every startup by src/main.py (src/services/foreign_local_seq.py): catalog-only changes,
--     no table rewrite (the column is added NULLable with no default, and the default is set after, so existing rows stay NULL), and only when
--     the catalog says one is missing. The statements are repeated below so this file is whole.
--   * the INDEX: create_all builds it on a NEW store (src/models/db_models.py). On an EXISTING store it is this file, run by hand, ONLINE
--     (CREATE INDEX CONCURRENTLY: no table lock, replication keeps running), as 003 was. UNLIKE 003, a live route reads it: until the index is
--     valid the route answers 409 `index_missing` and scans nothing, and the registries' poller leaves the reactors on their own polls.
--   * PARTIAL (WHERE local_seq IS NOT NULL): every row copied before V0686 has no local_seq and stays out of it, so on an existing store the index
--     starts empty and grows with new copies; the build is quick because nothing is indexed, but it reads the table once.
-- NOTE: CONCURRENTLY cannot run inside a transaction block: run with autocommit (plain psql does this per statement). Safe to re-run.

CREATE SEQUENCE IF NOT EXISTS foreign_events_local_seq;
ALTER TABLE foreign_events ADD COLUMN IF NOT EXISTS local_seq BIGINT NULL;
ALTER TABLE foreign_events ALTER COLUMN local_seq SET DEFAULT nextval('foreign_events_local_seq');

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_foreign_local_seq
    ON foreign_events (local_seq)
    WHERE local_seq IS NOT NULL;

-- Verify (indisvalid must be 't'; an aborted CONCURRENTLY build leaves an INVALID index that must be dropped and rebuilt):
SELECT indexrelid::regclass AS index, indisvalid
FROM pg_index
WHERE indexrelid::regclass::text = 'idx_foreign_local_seq';

-- Rollback (the readers fall back to their own polls; nothing else reads the column):
--   DROP INDEX CONCURRENTLY IF EXISTS idx_foreign_local_seq;
--   ALTER TABLE foreign_events ALTER COLUMN local_seq DROP DEFAULT;      -- optional; the column and the sequence may stay
