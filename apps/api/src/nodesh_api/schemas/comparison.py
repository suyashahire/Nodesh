"""Multi-document comparison API schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from nodesh_api.schemas.concept import ConceptExcerpt


class SharedConceptOverview(BaseModel):
    id: UUID
    name: str
    document_count: int
    total_occurrences: int
    document_ids: list[UUID]
    document_names: list[str]


class DocumentConceptOverview(BaseModel):
    document_id: UUID
    filename: str
    total_concepts: int
    unique_concept_count: int
    unique_concepts: list[str]


class DocumentPairOverlap(BaseModel):
    doc_a_id: UUID
    doc_a_name: str
    doc_b_id: UUID
    doc_b_name: str
    shared_concept_count: int
    jaccard_similarity: float
    shared_concepts: list[str]


class WorkspaceDocumentComparison(BaseModel):
    workspace_id: UUID
    total_documents: int
    documents: list[DocumentConceptOverview]
    shared_concepts: list[SharedConceptOverview]
    pairwise_overlap: list[DocumentPairOverlap]


ComparisonKind = Literal["agreement", "difference", "qualification", "related"]


class EvidencePair(BaseModel):
    kind: ComparisonKind
    reason: str
    left: ConceptExcerpt
    right: ConceptExcerpt


class DocumentEvidence(BaseModel):
    document_id: UUID
    filename: str
    passages: list[ConceptExcerpt]


class EvidenceComparison(BaseModel):
    pairs: list[EvidencePair]
    documents: list[DocumentEvidence]
