"""Workspace relationship extraction HTTP contract."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.models.document import DocumentPassage
from nodesh_api.models.relationship import ConceptRelationship
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.services.workspaces import advance_workspace_revision
from nodesh_api.schemas.relationship import (
    RelationshipEvidenceRead,
    RelationshipExtractionResult,
    RelationshipRead,
)
from nodesh_api.services.relationships import (
    extract_workspace_relationships,
    list_relationship_evidence,
    list_workspace_relationships,
    resolve_evidence_quote,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/relationships", tags=["relationships"]
)


def serialize_relationship(relationship: ConceptRelationship) -> RelationshipRead:
    return RelationshipRead(
        id=relationship.id,
        source_concept_id=relationship.source_concept_id,
        source_name=relationship.source_concept.label,
        target_concept_id=relationship.target_concept_id,
        target_name=relationship.target_concept.label,
        relationship_type=relationship.predicate,
        document_count=relationship.document_count,
        strength=relationship.strength,
        pmi=relationship.pmi,
        npmi=relationship.npmi,
        created_at=relationship.created_at,
        updated_at=relationship.updated_at,
    )


@router.post("/extract", response_model=RelationshipExtractionResult)
def extract_relationships(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> RelationshipExtractionResult:
    """Rebuild evidence-backed relationships for a workspace."""
    require_workspace_write(session, workspace_id)
    documents_analyzed, relationships = extract_workspace_relationships(session, workspace_id)
    advance_workspace_revision(session, workspace_id, graph_changed=True)
    session.commit()
    return RelationshipExtractionResult(
        documents_analyzed=documents_analyzed,
        relationships=[serialize_relationship(relationship) for relationship in relationships],
    )


@router.get("", response_model=list[RelationshipRead])
def get_relationships(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> list[RelationshipRead]:
    """List resolved concept relationships in a workspace."""
    require_workspace(session, workspace_id)
    return [
        serialize_relationship(relationship)
        for relationship in list_workspace_relationships(session, workspace_id)
    ]


@router.get("/{relationship_id}/evidence", response_model=list[RelationshipEvidenceRead])
def get_evidence(
    workspace_id: UUID, relationship_id: UUID, response: Response,
    session: Session = Depends(get_session),
) -> list[RelationshipEvidenceRead]:
    """Show the source documents that support one resolved relationship."""
    require_workspace(session, workspace_id)
    relationship = session.get(ConceptRelationship, relationship_id)
    evidence = list_relationship_evidence(session, workspace_id, relationship_id)
    if evidence is None or relationship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Relationship not found")
    response.headers["Cache-Control"] = "private, no-store"
    result = []
    for item, document in evidence:
        passage = session.get(DocumentPassage, item.passage_id) if item.passage_id is not None else None
        if passage is not None and passage.document_id != document.id:
            passage = None
        result.append(
            RelationshipEvidenceRead(
                document_id=document.id,
                original_filename=document.original_filename,
                source_occurrences=item.source_occurrences,
                target_occurrences=item.target_occurrences,
                snippet=resolve_evidence_quote(relationship, item, document),
                passage_id=passage.id if passage else None,
                page_number=passage.page_number if passage else None,
                passage_start=item.passage_start if passage else None,
                passage_end=item.passage_end if passage else None,
                location=passage.location if passage else None,
            )
        )
    return result
