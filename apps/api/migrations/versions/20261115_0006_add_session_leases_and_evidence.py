"""Add session leases and relationship evidence snippets."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0006"
down_revision = "20261115_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("workspaces", sa.Column("lease_id", sa.Uuid()))
    op.create_index("ix_workspaces_expires_at", "workspaces", ["expires_at"])
    op.add_column("relationship_evidence", sa.Column("snippet", sa.String(260)))


def downgrade() -> None:
    op.drop_column("relationship_evidence", "snippet")
    op.drop_index("ix_workspaces_expires_at", table_name="workspaces")
    op.drop_column("workspaces", "lease_id")
    op.drop_column("workspaces", "expires_at")
