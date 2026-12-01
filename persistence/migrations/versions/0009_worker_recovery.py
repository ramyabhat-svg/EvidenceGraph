"""Recover interrupted work and schedule bounded retries."""

import sqlalchemy as sa
from alembic import op

revision = "0009_worker_recovery"
down_revision = "0008_run_completion_time"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "documents", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("documents", sa.Column("available_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE documents SET status = 'queued' WHERE status = 'processing'")


def downgrade() -> None:
    op.drop_column("documents", "available_at")
    op.drop_column("documents", "attempts")
