"""0346: the time a question gets once the person opens it (V0689 89-LI)

One nullable column on liability_challenges. NULL: the question's time runs, as every question's did. A number: the question was
asked while nobody was at a desk or phone, waits unopened, and gets that many seconds from the moment a person opens it.

Revision ID: 0346_challenge_open_seconds
Revises: 0345_step_notices
"""
from alembic import op
import sqlalchemy as sa

revision = "0346_challenge_open_seconds"
down_revision = "0345_step_notices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("liability_challenges", sa.Column("open_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("liability_challenges", "open_seconds")
