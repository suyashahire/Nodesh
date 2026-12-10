"""Unified analysis API schema."""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, field_validator

from nodesh_api.schemas.concept import ConceptRead
from nodesh_api.schemas.graph import KnowledgeGraph
from nodesh_api.schemas.relationship import RelationshipRead


class UploadChanges(BaseModel):
    document_id: UUID
    new_concept_ids: list[UUID]
    new_relationship_ids: list[UUID]
    concept_ids_with_new_evidence: list[UUID]
    relationship_ids_with_new_evidence: list[UUID]


class AnalysisResult(BaseModel):
    documents_analyzed: int
    concepts: list[ConceptRead]
    relationships: list[RelationshipRead]
    graph: KnowledgeGraph
    upload_changes: UploadChanges | None = None


class AnalysisRunRead(BaseModel):
    id: UUID
    input_revision: int
    published_revision: int | None
    engine_version: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "superseded"]
    stage: Literal["preparing", "ranking", "publishing"] | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    uploaded_document_id: UUID | None
    upload_changes: UploadChanges | None

    @field_validator("created_at", "started_at", "finished_at")
    @classmethod
    def use_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
