-- V0683 83-TR: the forensic journal read's index (alembic 0013_forensic_journal_index), built on an EXISTING TEG before
-- the release, as its own step behind the load gate. CONCURRENTLY: writes to the journal go on while it builds. Run it
-- outside a transaction (psql -f, never inside BEGIN; CONCURRENTLY refuses a transaction block):
--   psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -f forensic_journal_index.sql
-- The last statement prints the index and whether it is valid. An interrupted build leaves it INVALID: then
--   DROP INDEX CONCURRENTLY ix_blj_agent_changed;
-- and run this file again. Alembic 0013 at the release finds a valid index and does nothing.
SET statement_timeout = 0;
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_blj_agent_changed ON balance_ledger_journal (agent_id, changed_at);
SELECT c.relname AS index, i.indisvalid AS valid, pg_size_pretty(pg_relation_size(c.oid)) AS size
  FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = 'ix_blj_agent_changed';
