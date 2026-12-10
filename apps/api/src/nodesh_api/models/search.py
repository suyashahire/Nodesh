"""Passage search chunks and their inverted token index."""

from uuid import UUID, uuid4

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from nodesh_api.database import Base


class SearchChunk(Base):
    __tablename__ = "search_chunks"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("documents.id", ondelete="CASCADE"))
    passage_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("document_passages.id", ondelete="CASCADE"), index=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    source_start: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class SearchTerm(Base):
    __tablename__ = "search_terms"

    chunk_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("search_chunks.id", ondelete="CASCADE"), primary_key=True)
    term: Mapped[str] = mapped_column(String(512), primary_key=True)
