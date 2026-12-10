"""Workspace passage search results."""

from uuid import UUID

from pydantic import BaseModel

from nodesh_api.schemas.source import SourceLocation


class SearchHit(BaseModel):
    document_id: UUID
    original_filename: str
    chunk_id: UUID
    passage_id: UUID | None
    page_number: int | None
    quote: str
    quote_start: int
    match_offsets: list[tuple[int, int]]
    concept_ids: list[UUID]
    location: SourceLocation | None = None


class SearchPage(BaseModel):
    results: list[SearchHit]
    total: int
    next_offset: int | None
