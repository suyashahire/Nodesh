"""Workspace edit history and confirmed assignments of source mentions."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from nodesh_api.database import Base
from nodesh_api.models.workspace import utc_now


class GraphEdit(Base):
    __tablename__ = "graph_edits"
    __table_args__ = (Index("ix_graph_edits_workspace_revision", "workspace_id", "graph_revision", unique=True),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("workspaces.id", ondelete="CASCADE"))
    graph_revision: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(24))
    target_id: Mapped[UUID] = mapped_column(Uuid)
    label: Mapped[str] = mapped_column(String(255))
    previous: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConceptSensePassage(Base):
    __tablename__ = "concept_sense_passages"

    passage_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("document_passages.id", ondelete="CASCADE"), primary_key=True)
    source_concept_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("concepts.id", ondelete="CASCADE"), primary_key=True)
    sense_concept_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("concepts.id", ondelete="CASCADE"), index=True)
    spans: Mapped[list[list[int]]] = mapped_column(JSON)
