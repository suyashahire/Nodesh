"""Workspace-scoped comparison and cross-document evidence retrieval."""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.models.concept import Concept
from nodesh_api.models.document import Document
from nodesh_api.models.relationship import ConceptRelationship, visible_relationship
from nodesh_api.routers.search import ensure_search_index
from nodesh_api.routers.workspaces import require_workspace
from nodesh_api.schemas.comparison import EvidenceComparison
from nodesh_api.services.evidence_comparison import compare_evidence
from nodesh_api.storage import get_uploads_directory

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/comparison", tags=["comparison"])


@router.get("/evidence", response_model=EvidenceComparison)
def compare_document_evidence(
    workspace_id: UUID,
    response: Response,
    document_id: Annotated[list[UUID], Query(min_length=2, max_length=4)],
    q: Annotated[str, Query(max_length=160)] = "",
    concept_id: UUID | None = None,
    relationship_id: UUID | None = None,
    predicate: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> EvidenceComparison:
    require_workspace(session, workspace_id)
    if len(set(document_id)) != len(document_id):
        raise HTTPException(status_code=422, detail="Select distinct documents")
    docs_query = select(Document).where(Document.workspace_id == workspace_id, Document.id.in_(document_id))
    if len(session.scalars(docs_query.with_only_columns(Document.id)).all()) != len(document_id):
        raise HTTPException(status_code=404, detail="Document not found")
    ensure_search_index(session, workspace_id, uploads_directory, document_id)
    documents = {document.id: document for document in session.scalars(docs_query)}
    if len(documents) != len(document_id):
        raise HTTPException(status_code=404, detail="Document not found")

    concept = None
    if concept_id is not None:
        concept = session.scalar(select(Concept).where(
            Concept.workspace_id == workspace_id, Concept.id == concept_id,
            Concept.hidden.is_(False), Concept.document_count > 0,
        ))
        if concept is None:
            raise HTTPException(status_code=404, detail="Concept not found")
    relationship = None
    if relationship_id is not None:
        relationship = session.scalar(select(ConceptRelationship).where(
            ConceptRelationship.workspace_id == workspace_id, ConceptRelationship.id == relationship_id,
            visible_relationship(),
        ))
        if relationship is None:
            raise HTTPException(status_code=404, detail="Relationship not found")
        if predicate and predicate != relationship.predicate:
            raise HTTPException(status_code=422, detail="Predicate does not match the selected relationship")

    response.headers["Cache-Control"] = "private, no-store"
    return compare_evidence(session, workspace_id, [documents[identifier] for identifier in document_id],
                            question=q, concept=concept, relationship=relationship, predicate=predicate)
