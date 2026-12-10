"""Compare a document's contribution before and after analyzing the workspace."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.schemas.analyze import UploadChanges


@dataclass(frozen=True)
class UploadSnapshot:
    concepts: set[UUID]
    relationships: set[UUID]
    document_concepts: set[UUID]
    document_relationships: set[UUID]


def snapshot_upload(session: Session, workspace_id: UUID, document_id: UUID) -> UploadSnapshot:
    concepts = session.execute(
        select(Concept.id, DocumentConcept.document_id)
        .outerjoin(DocumentConcept, (DocumentConcept.concept_id == Concept.id) & (DocumentConcept.document_id == document_id))
        .where(Concept.workspace_id == workspace_id, Concept.document_count > 0, Concept.hidden.is_(False))
    ).all()
    relationships = session.execute(
        select(ConceptRelationship.id, RelationshipEvidence.document_id)
        .outerjoin(RelationshipEvidence, (RelationshipEvidence.relationship_id == ConceptRelationship.id)
                   & (RelationshipEvidence.document_id == document_id))
        .where(ConceptRelationship.workspace_id == workspace_id, visible_relationship())
    ).all()
    return UploadSnapshot(
        concepts={item for item, _ in concepts}, relationships={item for item, _ in relationships},
        document_concepts={item for item, source in concepts if source is not None},
        document_relationships={item for item, source in relationships if source is not None},
    )


def describe_upload(document_id: UUID, before: UploadSnapshot, after: UploadSnapshot) -> UploadChanges:
    concepts = after.document_concepts - before.document_concepts
    relationships = after.document_relationships - before.document_relationships
    return UploadChanges(
        document_id=document_id,
        new_concept_ids=sorted(concepts - before.concepts),
        new_relationship_ids=sorted(relationships - before.relationships),
        concept_ids_with_new_evidence=sorted(concepts & before.concepts),
        relationship_ids_with_new_evidence=sorted(relationships & before.relationships),
    )
