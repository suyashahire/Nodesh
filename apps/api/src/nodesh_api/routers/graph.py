"""Workspace knowledge graph read-model HTTP contract."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.schemas.graph import KnowledgeGraph
from nodesh_api.schemas.graph_edit import ApplyGraphEdit, GraphEditAction, GraphEditPreview, GraphEditState, MentionPage, UndoGraphEdit
from nodesh_api.services.graph import build_workspace_graph
from nodesh_api.services.graph_edits import (
    EditRejected, apply_graph_edit, edit_state, mention_passages, prepare_edit, undo_graph_edit, verify_revision,
)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/graph", tags=["graph"])


@router.get("", response_model=KnowledgeGraph)
def get_knowledge_graph(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> KnowledgeGraph:
    """Return the workspace's resolved concepts as nodes and relationships as edges."""
    require_workspace(session, workspace_id)
    return build_workspace_graph(session, workspace_id)


@router.get("/edits", response_model=GraphEditState)
def get_graph_edits(workspace_id: UUID, response: Response, session: Session = Depends(get_session)) -> GraphEditState:
    workspace = require_workspace(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    return edit_state(session, workspace)


@router.get("/edits/mentions", response_model=MentionPage)
def list_unassigned_mentions(workspace_id: UUID, response: Response, concept_id: UUID,
                             offset: int = Query(0, ge=0, le=100000), limit: int = Query(20, ge=1, le=30),
                             session: Session = Depends(get_session)) -> MentionPage:
    require_workspace(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return mention_passages(session, workspace_id, concept_id, offset, limit)
    except EditRejected as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


@router.post("/edits/preview", response_model=GraphEditPreview)
def preview_graph_edit(workspace_id: UUID, action: GraphEditAction, response: Response,
                       session: Session = Depends(get_session)) -> GraphEditPreview:
    workspace = require_workspace(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return prepare_edit(session, workspace, action).preview
    except EditRejected as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


@router.post("/edits", response_model=GraphEditState)
def create_graph_edit(workspace_id: UUID, body: ApplyGraphEdit, response: Response,
                      session: Session = Depends(get_session)) -> GraphEditState:
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    try:
        verify_revision(workspace, body)
        result = apply_graph_edit(session, workspace, body.action)
    except EditRejected as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    session.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


@router.post("/edits/undo", response_model=GraphEditState)
def undo_latest_graph_edit(workspace_id: UUID, body: UndoGraphEdit, response: Response,
                           session: Session = Depends(get_session)) -> GraphEditState:
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    try:
        verify_revision(workspace, body)
        result = undo_graph_edit(session, workspace, body.edit_id)
    except EditRejected as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    session.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result
