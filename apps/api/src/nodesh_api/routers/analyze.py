"""Workspace unified analysis HTTP contract."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.routers.relationships import serialize_relationship
from nodesh_api.routers.workspaces import require_workspace_write
from nodesh_api.schemas.analyze import AnalysisResult
from nodesh_api.services.concepts import analyze_workspace
from nodesh_api.services.graph import build_workspace_graph
from nodesh_api.services.relationships import extract_workspace_relationships

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/analyze", tags=["analyze"]
)


@router.post("", response_model=AnalysisResult)
def analyze_workspace_pipeline(
    workspace_id: UUID,
    limit: int = Query(20, ge=1, le=50),
    session: Session = Depends(get_session),
) -> AnalysisResult:
    """Run the complete analysis pipeline in one request: concepts, relationships, and graph."""
    require_workspace_write(session, workspace_id)
    documents_analyzed, concepts = analyze_workspace(session, workspace_id, limit=limit)
    _, relationships = extract_workspace_relationships(session, workspace_id)
    graph = build_workspace_graph(session, workspace_id)
    session.commit()
    return AnalysisResult(
        documents_analyzed=documents_analyzed,
        concepts=concepts,
        relationships=[serialize_relationship(rel) for rel in relationships],
        graph=graph,
    )
