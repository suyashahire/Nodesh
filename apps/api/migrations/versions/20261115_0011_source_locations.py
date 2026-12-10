"""Persist source locators and OCR coverage for workspace documents."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0011"
down_revision = "20261115_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_passages", sa.Column("location", sa.JSON()))
    op.add_column("documents", sa.Column("ocr_coverage", sa.JSON()))
    op.add_column("documents", sa.Column("source_version", sa.Integer(), server_default="0", nullable=False))


def downgrade() -> None:
    op.drop_column("documents", "source_version")
    op.drop_column("documents", "ocr_coverage")
    op.drop_column("document_passages", "location")
