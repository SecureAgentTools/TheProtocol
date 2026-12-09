-- V0683 83-TR: the money walk's indexes on events (routers/forensics.py POST /api/v1/forensics/edges).
--
-- WHY: the registry's outflow walk asks this store who was paid (data.to) and which events belong to one cross-frame
-- transfer, swap or route (data.transfer_id, data.swap_id, data.route_id). Without these indexes each of those lookups
-- reads the whole table and stops at the route's statement timeout; the walk then shows the lookup as not measured.
--
-- WHAT RUNS WHERE:
--   * a NEW store: create_all builds the four with the table (src/models/db_models.py).
--   * an EXISTING store: this file, run by hand, ONLINE, as 002 and 003 were. On production it is the release's own
--     step, behind the load gate, before the new store image starts. Nothing at startup builds them: a plain CREATE
--     INDEX at boot would hold writes to events for the whole build.
--   * PARTIAL (WHERE the field IS NOT NULL): only the events that carry the field.
-- NOTE: CONCURRENTLY cannot run inside a transaction block: run with autocommit (plain psql runs each statement on its
-- own), never with psql -1. Safe to re-run. statement_timeout 0 for this session only: a large table takes minutes.

SET statement_timeout = 0;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_events_data_to
    ON events ((data ->> 'to')) WHERE (data ->> 'to') IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_events_data_transfer_id
    ON events ((data ->> 'transfer_id')) WHERE (data ->> 'transfer_id') IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_events_data_swap_id
    ON events ((data ->> 'swap_id')) WHERE (data ->> 'swap_id') IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_events_data_route_id
    ON events ((data ->> 'route_id')) WHERE (data ->> 'route_id') IS NOT NULL;

-- Verify (each indisvalid must be 't'; an aborted CONCURRENTLY build leaves an INVALID index: DROP INDEX CONCURRENTLY
-- it and run this file again):
SELECT indexrelid::regclass AS index, indisvalid, pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_index
WHERE indexrelid::regclass::text IN ('idx_events_data_to', 'idx_events_data_transfer_id', 'idx_events_data_swap_id',
                                     'idx_events_data_route_id');
