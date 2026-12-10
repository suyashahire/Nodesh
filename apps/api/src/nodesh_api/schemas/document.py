"""Document API schemas."""

from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_serializer

from nodesh_api.schemas.source import OCRCoverage, SourceLocation, SourceSection


class DocumentRead(BaseModel):
    id: UUID
    workspace_id: UUID
    original_filename: str
    media_type: str
    size_bytes: int
    has_original: bool = True
    extraction_status: str
    extracted_characters: int
    page_count: int | None = None
    pages_processed: int | None = None
    pages_with_text: int | None = None
    extraction_truncated: bool | None = None
    ocr_coverage: OCRCoverage | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("created_at", when_used="json")
    def serialize_created_at(self, created_at: datetime) -> datetime:
        return created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at.astimezone(timezone.utc)


class DocumentDetail(DocumentRead):
    extracted_text: str


class DocumentPassageRead(BaseModel):
    id: UUID
    document_id: UUID
    page_number: int | None
    text: str
    location: SourceLocation | None = None

    model_config = ConfigDict(from_attributes=True)


class OutlineEntry(SourceSection):
    path: list[str]
    passage_id: UUID | None
    page_number: int | None = None


class SectionEvidence(BaseModel):
    concept_ids: list[UUID]
    relationship_ids: list[UUID]
