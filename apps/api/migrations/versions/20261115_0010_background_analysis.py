"""Persist analysis jobs, revisions, and document-local outputs."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0010"
down_revision = "20261115_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("input_revision", "graph_revision"):
        op.add_column("workspaces", sa.Column(name, sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("documents", sa.Column("content_revision", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_revision", sa.BigInteger(), nullable=False),
        sa.Column("base_graph_revision", sa.BigInteger(), nullable=False),
        sa.Column("published_revision", sa.BigInteger()),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column("concept_limit", sa.Integer(), nullable=False),
        sa.Column("uploaded_document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("stage", sa.String(20)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.String(255)),
        sa.Column("upload_changes", sa.JSON()),
    )
    op.create_index("ix_analysis_runs_workspace_created", "analysis_runs", ["workspace_id", "created_at"])
    op.create_index("ix_analysis_runs_queue", "analysis_runs", ["status", "available_at", "lease_until"])
    op.create_table(
        "document_analysis_cache",
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("content_revision", sa.Integer(), nullable=False),
        sa.Column("parser_version", sa.String(32), nullable=False),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column("profile", sa.JSON(), nullable=False),
        sa.Column("relationship_key", sa.String(64)),
        sa.Column("observations", sa.JSON()),
    )


def downgrade() -> None:
    op.drop_table("document_analysis_cache")
    op.drop_table("analysis_runs")
    op.drop_column("documents", "content_revision")
    op.drop_column("workspaces", "graph_revision")
    op.drop_column("workspaces", "input_revision")
