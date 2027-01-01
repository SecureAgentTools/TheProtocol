"""V0692 92-M3: the words of each memory entry, for the search (design 3.4). One new table and one new column with a default.

Revision ID: 0369_memory_words
Revises: 0368_agent_sessions
"""
from alembic import op

revision = "0369_memory_words"
down_revision = "0368_agent_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE memory_entries ADD COLUMN IF NOT EXISTS word_count INTEGER NOT NULL DEFAULT 0")
    op.execute("""CREATE TABLE IF NOT EXISTS memory_words (entry_id BIGINT NOT NULL REFERENCES memory_entries(id) ON DELETE CASCADE,
        word VARCHAR(80) NOT NULL, lane_id VARCHAR(40) NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (entry_id, word))""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_memory_words_lane ON memory_words (lane_id, word)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_words")
    op.execute("ALTER TABLE memory_entries DROP COLUMN IF EXISTS word_count")
