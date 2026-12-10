"""Store source passages, PDF coverage, and evidence coordinates."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0007"
down_revision = "20261115_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("page_count", sa.Integer()))
    op.add_column("documents", sa.Column("pages_processed", sa.Integer()))
    op.add_column("documents", sa.Column("pages_with_text", sa.Integer()))
    op.add_column("documents", sa.Column("extraction_truncated", sa.Boolean()))
    op.create_table(
        "document_passages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_id", "ordinal"),
    )
    with op.batch_alter_table("relationship_evidence") as batch:
        batch.add_column(sa.Column("passage_id", sa.Uuid()))
        batch.add_column(sa.Column("passage_start", sa.Integer()))
        batch.add_column(sa.Column("passage_end", sa.Integer()))
        batch.create_foreign_key(
            "fk_evidence_passage", "document_passages", ["passage_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_relationship_evidence_passage_id", ["passage_id"])


def downgrade() -> None:
    with op.batch_alter_table("relationship_evidence") as batch:
        batch.drop_index("ix_relationship_evidence_passage_id")
        batch.drop_constraint("fk_evidence_passage", type_="foreignkey")
        batch.drop_column("passage_end")
        batch.drop_column("passage_start")
        batch.drop_column("passage_id")
    op.drop_table("document_passages")
    op.drop_column("documents", "extraction_truncated")
    op.drop_column("documents", "pages_with_text")
    op.drop_column("documents", "pages_processed")
    op.drop_column("documents", "page_count")
