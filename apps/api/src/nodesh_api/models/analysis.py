"""Durable analysis jobs and versioned document-local analysis outputs."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from nodesh_api.database import Base
from nodesh_api.models.workspace import utc_now


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        Index("ix_analysis_runs_workspace_created", "workspace_id", "created_at"),
        Index("ix_analysis_runs_queue", "status", "available_at", "lease_until"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("workspaces.id", ondelete="CASCADE"))
    input_revision: Mapped[int] = mapped_column(BigInteger)
    base_graph_revision: Mapped[int] = mapped_column(BigInteger)
    published_revision: Mapped[int | None] = mapped_column(BigInteger)
    engine_version: Mapped[str] = mapped_column(String(32))
    concept_limit: Mapped[int] = mapped_column(Integer)
    uploaded_document_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("documents.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    stage: Mapped[str | None] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_token: Mapped[UUID | None] = mapped_column(Uuid)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(255))
    upload_changes: Mapped[dict | None] = mapped_column(JSON)


class DocumentAnalysisCache(Base):
    __tablename__ = "document_analysis_cache"

    document_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    content_revision: Mapped[int] = mapped_column(Integer)
    parser_version: Mapped[str] = mapped_column(String(32))
    engine_version: Mapped[str] = mapped_column(String(32))
    profile: Mapped[dict] = mapped_column(JSON)
    relationship_key: Mapped[str | None] = mapped_column(String(64))
    observations: Mapped[dict | None] = mapped_column(JSON)
