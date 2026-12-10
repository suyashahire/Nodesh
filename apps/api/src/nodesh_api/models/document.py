"""Document persistence model."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from nodesh_api.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Document(Base):
    """A source document and its locally extracted text."""

    __tablename__ = "documents"
    __table_args__ = (Index("uq_documents_upload_request", "workspace_id", "upload_request_id", unique=True),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(127))
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    upload_request_id: Mapped[UUID | None] = mapped_column(Uuid)
    upload_fingerprint: Mapped[str | None] = mapped_column(String(64))
    csv_header_mode: Mapped[str | None] = mapped_column(String(8))
    has_original: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    size_bytes: Mapped[int] = mapped_column(Integer)
    extraction_status: Mapped[str] = mapped_column(String(32), default="completed")
    extracted_characters: Mapped[int] = mapped_column(Integer, default=0)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    page_count: Mapped[int | None] = mapped_column(Integer)
    pages_processed: Mapped[int | None] = mapped_column(Integer)
    pages_with_text: Mapped[int | None] = mapped_column(Integer)
    extraction_truncated: Mapped[bool | None] = mapped_column(Boolean)
    ocr_coverage: Mapped[dict | None] = mapped_column(JSON)
    pdf_bookmarks: Mapped[list[dict] | None] = mapped_column(JSON)
    search_indexed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    content_revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    source_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class DocumentPassage(Base):
    """Source text and its location within a document."""

    __tablename__ = "document_passages"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"),
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    page_number: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    location: Mapped[dict | None] = mapped_column(JSON)


class DocumentCleanup(Base):
    """Files whose database records were successfully removed."""

    __tablename__ = "document_cleanup"

    storage_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid)
