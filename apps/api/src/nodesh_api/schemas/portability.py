"""Versioned editable archives and read-only snapshot contracts."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nodesh_api.labels import GRAPH_LABEL_LIMIT, LEGACY_LABEL_LIMIT
from nodesh_api.schemas.graph import KnowledgeGraph
from nodesh_api.schemas.graph_edit import EditKind, EditRevision
from nodesh_api.schemas.source import OCRCoverage, PdfBookmark, SourceLocation

ARCHIVE_BYTES = 64 * 1024 * 1024
Label = Annotated[str, Field(min_length=1, max_length=GRAPH_LABEL_LIMIT)]
Predicate = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Count = Annotated[int, Field(ge=0, le=2_147_483_647)]


class ArchiveRow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, from_attributes=True)


class ArchiveDocument(ArchiveRow):
    id: UUID
    original_filename: Annotated[str, Field(min_length=1, max_length=255)]
    media_type: Annotated[str, Field(min_length=1, max_length=127)]
    size_bytes: Count
    extraction_status: Annotated[str, Field(max_length=32)]
    extracted_text: str
    page_count: Count | None = None
    pages_processed: Count | None = None
    pages_with_text: Count | None = None
    extraction_truncated: bool | None = None
    ocr_coverage: OCRCoverage | None = None
    pdf_bookmarks: list[PdfBookmark] | None = None


class ArchivePassage(ArchiveRow):
    id: UUID
    document_id: UUID
    ordinal: Count
    page_number: Count | None
    text: str
    location: SourceLocation | None


class ArchiveConcept(ArchiveRow):
    id: UUID
    name: Label
    normalized_name: Label
    display_name: Label | None
    hidden: bool
    sense_parent_id: UUID | None


class ArchiveDocumentConcept(ArchiveRow):
    document_id: UUID
    concept_id: UUID
    occurrence_count: Count
    score: float
    tfidf_score: float
    aliases: list[Label]


class ArchiveAlias(ArchiveRow):
    normalized_alias: Label
    concept_id: UUID


class ArchiveRelationship(ArchiveRow):
    id: UUID
    source_concept_id: UUID
    target_concept_id: UUID
    relationship_type: Annotated[str, Field(min_length=1, max_length=32)]
    predicate_override: Predicate | None
    dismissed: bool
    pmi: float
    npmi: float


class ArchiveEvidence(ArchiveRow):
    relationship_id: UUID
    document_id: UUID
    source_occurrences: Count
    target_occurrences: Count
    snippet: Annotated[str, Field(max_length=260)] | None
    passage_id: UUID | None
    passage_start: Count | None
    passage_end: Count | None


class ArchiveSense(ArchiveRow):
    passage_id: UUID
    source_concept_id: UUID
    sense_concept_id: UUID
    spans: list[tuple[Count, Count]]


class ArchiveEdit(ArchiveRow):
    graph_revision: int = Field(ge=1, le=2_147_483_647)
    kind: EditKind
    target_id: UUID
    label: Annotated[str, Field(max_length=255)]
    previous: dict[str, str | bool | None]


class WorkspaceArchive(ArchiveRow):
    format: Literal["nodesh-workspace"]
    version: Literal[1, 2]
    concept_limit: int = Field(ge=1, le=50)
    documents: list[ArchiveDocument]
    passages: list[ArchivePassage]
    concepts: list[ArchiveConcept]
    observations: list[ArchiveDocumentConcept]
    aliases: list[ArchiveAlias]
    relationships: list[ArchiveRelationship]
    evidence: list[ArchiveEvidence]
    senses: list[ArchiveSense]
    edits: list[ArchiveEdit]

    def needs_version_two(self) -> bool:
        return (any(len(label) > LEGACY_LABEL_LIMIT
                    for item in self.concepts for label in (item.name, item.normalized_name, item.display_name or ""))
                or any(len(item.normalized_alias) > LEGACY_LABEL_LIMIT for item in self.aliases)
                or any(len(label) > LEGACY_LABEL_LIMIT for item in self.observations for label in item.aliases)
                or any(item.kind == "rename" and isinstance(label := item.previous.get("value"), str)
                       and len(label) > LEGACY_LABEL_LIMIT for item in self.edits))

    @model_validator(mode="after")
    def check_version(self):
        if self.version == 1 and self.needs_version_two():
            raise ValueError("Long graph labels require version 2")
        return self


class ArchivePreview(EditRevision):
    documents: int
    passages: int
    concepts: int
    relationships: int
    citations: int
    edits: int


class CitationSelection(BaseModel):
    relationship_id: UUID
    document_id: UUID


class SnapshotSelection(BaseModel):
    citations: list[CitationSelection] = Field(default_factory=list, max_length=50)


class SnapshotCitation(BaseModel):
    relationship_id: UUID
    filename: str
    quote: str
    locator: str


class SnapshotPayload(BaseModel):
    graph: KnowledgeGraph
    citations: list[SnapshotCitation]


class SharedSnapshot(SnapshotPayload):
    expires_at: datetime


class SnapshotPreview(SnapshotPayload):
    digest: str


class PublishSnapshot(SnapshotSelection):
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class SnapshotLink(BaseModel):
    id: UUID
    created_at: datetime
    expires_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ReadSnapshot(BaseModel):
    id: UUID
