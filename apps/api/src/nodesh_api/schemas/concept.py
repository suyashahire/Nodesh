"""Concept API schemas."""

from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nodesh_api.schemas.graph import KnowledgeGraph
from nodesh_api.schemas.source import SourceLocation


class ConceptRead(BaseModel):
    id: UUID
    name: str
    document_count: int
    total_occurrences: int
    tfidf_score: float = 0.0
    source_documents: list[str] = Field(default_factory=list)
    source_document_ids: list[UUID] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    sense_parent_id: UUID | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("created_at", "updated_at")
    @classmethod
    def add_utc_timezone(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class ConceptExtractionResult(BaseModel):
    documents_analyzed: int
    concepts: list[ConceptRead]


class ConceptMergeSuggestion(BaseModel):
    source_concept_id: UUID
    source_name: str
    target_concept_id: UUID
    target_name: str
    similarity: float
    reason: str


class ConceptMergeRequest(BaseModel):
    source_concept_id: UUID
    target_concept_id: UUID


class ConceptMergeResult(BaseModel):
    merged_into_concept_id: UUID
    merged_concept_name: str
    source_occurrences_merged: int
    new_total_occurrences: int
    graph: KnowledgeGraph


class ConceptExcerpt(BaseModel):
    document_id: UUID
    original_filename: str
    quote: str
    passage_id: UUID | None = None
    page_number: int | None = None
    passage_start: int | None = None
    passage_end: int | None = None
    location: SourceLocation | None = None


class ConceptDossier(BaseModel):
    concept_id: UUID
    concept_name: str
    summary: str
    key_sentences: list[str]
    source_documents: list[str]
    excerpts: list[ConceptExcerpt] = Field(default_factory=list)
