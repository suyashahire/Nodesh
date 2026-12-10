"""Persist approved concept aliases and per-document surface forms."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0008"
down_revision = "20261115_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "concept_aliases",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("normalized_alias", sa.String(160), primary_key=True),
        sa.Column("concept_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["concept_id"], ["concepts.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_concept_aliases_concept_id", "concept_aliases", ["concept_id"])
    op.add_column(
        "document_concepts", sa.Column("aliases", sa.JSON(), nullable=False, server_default="[]")
    )


def downgrade() -> None:
    op.drop_column("document_concepts", "aliases")
    op.drop_table("concept_aliases")
