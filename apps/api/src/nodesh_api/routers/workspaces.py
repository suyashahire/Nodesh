"""Anonymous workspace HTTP contract."""

import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.models.workspace import Workspace
from nodesh_api.schemas.workspace import WorkspaceLeaseRequest, WorkspaceRead, WorkspaceStats
from nodesh_api.services.sample import create_sample_workspace
from nodesh_api.services.workspaces import (
    create_workspace,
    get_active_workspace,
    get_workspace_stats,
    lock_active_workspace,
    mark_workspace_for_deletion,
    purge_expired_workspace,
    release_workspace_lease,
    renew_workspace_lease,
)
from nodesh_api.storage import DocumentUploadError, get_uploads_directory

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])
logger = logging.getLogger(__name__)


def require_workspace(session: Session, workspace_id: UUID) -> Workspace:
    workspace = get_active_workspace(session, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return workspace


def require_workspace_write(session: Session, workspace_id: UUID) -> None:
    if not lock_active_workspace(session, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def create_anonymous_workspace(session: Session = Depends(get_session)) -> WorkspaceRead:
    """Create an anonymous workspace for a new browser session."""
    workspace = create_workspace(session)
    session.commit()
    return workspace


@router.post("/sample", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def open_sample_workspace(
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> WorkspaceRead:
    """Open a fresh anonymous workspace with analyzed sample PDFs."""
    try:
        return create_sample_workspace(session, uploads_directory)
    except DocumentUploadError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Sample workspace is unavailable"
        ) from error


@router.get("/{workspace_id}", response_model=WorkspaceRead)
def get_workspace(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> WorkspaceRead:
    """Read an active workspace and record activity without renewing its lease."""
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    session.commit()
    return workspace


@router.post("/{workspace_id}/lease", response_model=WorkspaceRead)
def renew_lease(
    workspace_id: UUID,
    request: WorkspaceLeaseRequest,
    session: Session = Depends(get_session),
) -> WorkspaceRead:
    workspace = renew_workspace_lease(
        session, workspace_id, request.lease_id, resume=request.action == "resume"
    )
    if workspace is not None:
        return workspace
    workspace = require_workspace(session, workspace_id)
    if workspace.expires_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A newer page renewed this workspace"
        )
    return workspace


@router.post("/{workspace_id}/lease/release", status_code=status.HTTP_204_NO_CONTENT)
def release_lease(
    workspace_id: UUID, lease_id: UUID, session: Session = Depends(get_session)
) -> Response:
    release_workspace_lease(session, workspace_id, lease_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_workspace(
    workspace_id: UUID,
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> Response:
    """Permanently delete a workspace, its graph data, and its stored source files."""
    if not mark_workspace_for_deletion(session, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    try:
        purge_expired_workspace(session, workspace_id, uploads_directory)
    except (OSError, ValueError, SQLAlchemyError) as error:
        logger.exception("Could not immediately remove workspace %s", workspace_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Workspace closed. File removal will be retried.",
        ) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/stats", response_model=WorkspaceStats)
def get_stats(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> WorkspaceStats:
    """Return counts and aggregate character statistics for a workspace."""
    require_workspace(session, workspace_id)
    return get_workspace_stats(session, workspace_id)
