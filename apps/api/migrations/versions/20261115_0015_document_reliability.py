"""Record upload intent and durable cleanup, and widen graph labels."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0015"
down_revision = "20261115_0014"
branch_labels = None
depends_on = None


def resize_labels(old: int, new: int) -> None:
    if op.get_context().dialect.name == "postgresql":
        for table, columns in (
            ("concepts", ("name", "normalized_name", "display_name")),
            ("concept_aliases", ("normalized_alias",)),
        ):
            for column in columns:
                op.alter_column(table, column, existing_type=sa.String(old), type_=sa.String(new))


def upgrade() -> None:
    op.create_table(
        "document_cleanup",
        sa.Column("storage_key", sa.String(512), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
    )
    op.add_column("documents", sa.Column("upload_request_id", sa.Uuid(), nullable=True))
    op.add_column("documents", sa.Column("upload_fingerprint", sa.String(64), nullable=True))
    op.add_column("documents", sa.Column("csv_header_mode", sa.String(8), nullable=True))
    op.create_index("uq_documents_upload_request", "documents", ["workspace_id", "upload_request_id"], unique=True)
    resize_labels(160, 512)


def downgrade() -> None:
    resize_labels(512, 160)
    op.drop_index("uq_documents_upload_request", table_name="documents")
    op.drop_column("documents", "csv_header_mode")
    op.drop_column("documents", "upload_fingerprint")
    op.drop_column("documents", "upload_request_id")
    op.drop_table("document_cleanup")
