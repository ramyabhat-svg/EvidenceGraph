"""Track explicit reruns and failures."""

import sqlalchemy as sa
from alembic import op

revision = "0010_analysis_history"
down_revision = "0009_worker_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("requested_run_id", sa.Uuid()))
    op.add_column(
        "analysis_runs",
        sa.Column("status", sa.String(16), nullable=False, server_default="complete"),
    )
    op.add_column("analysis_runs", sa.Column("error_code", sa.String(64)))


def downgrade() -> None:
    op.drop_column("analysis_runs", "error_code")
    op.drop_column("analysis_runs", "status")
    op.drop_column("documents", "requested_run_id")
