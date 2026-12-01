"""Track project removal without interrupting active transactions."""

import sqlalchemy as sa
from alembic import op

revision = "0011_project_removal"
down_revision = "0010_analysis_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("projects", "deleted_at")
