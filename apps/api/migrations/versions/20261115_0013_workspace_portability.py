"""Add expiring graph snapshots and track archived documents."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0013"
down_revision = "20261115_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("has_original", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.create_table(
        "graph_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_graph_snapshots_workspace_id", "graph_snapshots", ["workspace_id"])
    op.create_index("ix_graph_snapshots_expires_at", "graph_snapshots", ["expires_at"])


def downgrade() -> None:
    op.drop_table("graph_snapshots")
    op.drop_column("documents", "has_original")
