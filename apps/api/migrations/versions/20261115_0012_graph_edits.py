"""Store workspace edits, overrides, and source mention assignments."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0012"
down_revision = "20261115_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("concept_limit", sa.Integer(), nullable=False, server_default="20"))
    op.add_column("concepts", sa.Column("display_name", sa.String(160)))
    op.add_column("concepts", sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("concepts", sa.Column("sense_parent_id", sa.Uuid()))
    op.create_index("ix_concepts_sense_parent_id", "concepts", ["sense_parent_id"])
    op.add_column("concept_relationships", sa.Column("predicate_override", sa.String(32)))
    op.add_column("concept_relationships", sa.Column("dismissed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "graph_edits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("graph_revision", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("previous", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_graph_edits_workspace_revision", "graph_edits", ["workspace_id", "graph_revision"], unique=True)
    op.create_table(
        "concept_sense_passages",
        sa.Column("passage_id", sa.Uuid(), sa.ForeignKey("document_passages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_concept_id", sa.Uuid(), sa.ForeignKey("concepts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sense_concept_id", sa.Uuid(), sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("spans", sa.JSON(), nullable=False),
    )
    op.create_index("ix_concept_sense_passages_sense_concept_id", "concept_sense_passages", ["sense_concept_id"])


def downgrade() -> None:
    op.drop_table("concept_sense_passages")
    op.drop_table("graph_edits")
    op.drop_column("concept_relationships", "dismissed")
    op.drop_column("concept_relationships", "predicate_override")
    op.drop_index("ix_concepts_sense_parent_id", table_name="concepts")
    op.drop_column("concepts", "sense_parent_id")
    op.drop_column("concepts", "hidden")
    op.drop_column("concepts", "display_name")
    op.drop_column("workspaces", "concept_limit")
