"""Index bounded document text chunks for passage search."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0009"
down_revision = "20261115_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("search_indexed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "search_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("passage_id", sa.Uuid(), sa.ForeignKey("document_passages.id", ondelete="CASCADE")),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("source_start", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.UniqueConstraint("document_id", "ordinal"),
    )
    op.create_index("ix_search_chunks_passage_id", "search_chunks", ["passage_id"])
    op.create_table(
        "search_terms",
        sa.Column("chunk_id", sa.Uuid(), sa.ForeignKey("search_chunks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("term", sa.String(512), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("search_terms")
    op.drop_table("search_chunks")
    op.drop_column("documents", "search_indexed")
