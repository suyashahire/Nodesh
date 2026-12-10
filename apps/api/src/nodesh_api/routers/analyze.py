"""Workspace unified analysis HTTP contract."""

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.models.analysis import AnalysisRun
from nodesh_api.models.workspace import Workspace
from nodesh_api.routers.relationships import serialize_relationship
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.schemas.analyze import AnalysisResult, AnalysisRunRead
from nodesh_api.services.analysis_queue import cancel_run, latest_run, submit_run
from nodesh_api.services.concepts import analyze_workspace
from nodesh_api.services.documents import backfill_source_locations, get_document
from nodesh_api.services.graph import build_workspace_graph
from nodesh_api.services.relationships import extract_workspace_relationships
from nodesh_api.services.upload_changes import describe_upload, snapshot_upload
from nodesh_api.services.workspaces import advance_workspace_revision
from nodesh_api.storage import get_uploads_directory

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/analyze", tags=["analyze"]
)


@router.post("", response_model=AnalysisResult)
def analyze_workspace_pipeline(
    workspace_id: UUID,
    limit: int = Query(20, ge=1, le=50),
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
    uploaded_document_id: UUID | None = None,
) -> AnalysisResult:
    """Run the complete analysis pipeline in one request: concepts, relationships, and graph."""
    require_workspace_write(session, workspace_id)
    before = None
    if uploaded_document_id is not None:
        if get_document(session, workspace_id, uploaded_document_id) is None:
            raise HTTPException(status_code=404, detail="Document not found")
        before = snapshot_upload(session, workspace_id, uploaded_document_id)
    backfill_source_locations(session, workspace_id, uploads_directory)
    documents_analyzed, concepts = analyze_workspace(session, workspace_id, limit=limit)
    require_workspace(session, workspace_id).concept_limit = limit
    _, relationships = extract_workspace_relationships(session, workspace_id)
    graph = build_workspace_graph(session, workspace_id)
    result = AnalysisResult(
        documents_analyzed=documents_analyzed,
        concepts=concepts,
        relationships=[serialize_relationship(rel) for rel in relationships],
        graph=graph,
    )
    if uploaded_document_id is not None and before is not None:
        result.upload_changes = describe_upload(
            uploaded_document_id, before, snapshot_upload(session, workspace_id, uploaded_document_id),
        )
    advance_workspace_revision(session, workspace_id, graph_changed=True)
    session.commit()
    return result


def read_run(run: AnalysisRun, workspace: Workspace) -> AnalysisRunRead:
    current = run.input_revision == workspace.input_revision and run.published_revision == workspace.graph_revision
    return AnalysisRunRead(
        id=run.id, input_revision=run.input_revision, published_revision=run.published_revision,
        engine_version=run.engine_version, status=run.status, stage=run.stage, attempts=run.attempts,
        created_at=run.created_at, started_at=run.started_at, finished_at=run.finished_at, error=run.error,
        uploaded_document_id=run.uploaded_document_id, upload_changes=run.upload_changes if current else None,
    )


def require_run(session: Session, workspace_id: UUID, run_id: UUID) -> AnalysisRun:
    run = session.get(AnalysisRun, run_id)
    if run is None or run.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Analysis run not found")
    return run


@router.post("/runs", response_model=AnalysisRunRead, status_code=202)
def submit_analysis(
    workspace_id: UUID, response: Response, limit: int = Query(20, ge=1, le=50),
    session: Session = Depends(get_session), uploaded_document_id: UUID | None = None,
) -> AnalysisRunRead:
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    if uploaded_document_id is not None and get_document(session, workspace_id, uploaded_document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    run = submit_run(session, workspace, limit, uploaded_document_id)
    result = read_run(run, workspace)
    session.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


@router.get("/runs/latest", response_model=AnalysisRunRead | None)
def get_latest_analysis(
    workspace_id: UUID, response: Response, session: Session = Depends(get_session),
) -> AnalysisRunRead | None:
    workspace = require_workspace(session, workspace_id)
    run = latest_run(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    if run is None or run.input_revision != workspace.input_revision:
        return None
    if run.status == "succeeded" and run.published_revision != workspace.graph_revision:
        return None
    return read_run(run, workspace)


@router.get("/runs/{run_id}", response_model=AnalysisRunRead)
def get_analysis(
    workspace_id: UUID, run_id: UUID, response: Response, session: Session = Depends(get_session),
) -> AnalysisRunRead:
    workspace = require_workspace(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    return read_run(require_run(session, workspace_id, run_id), workspace)


@router.post("/runs/{run_id}/cancel", response_model=AnalysisRunRead)
def cancel_analysis(
    workspace_id: UUID, run_id: UUID, response: Response, session: Session = Depends(get_session),
) -> AnalysisRunRead:
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    run = require_run(session, workspace_id, run_id)
    cancel_run(session, run)
    result = read_run(run, workspace)
    session.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result
