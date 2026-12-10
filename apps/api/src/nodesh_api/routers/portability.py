"""Workspace archives and scoped, revocable graph sharing."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nodesh_api.database import get_session
from nodesh_api.models.snapshot import GraphSnapshot
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.schemas.graph_edit import EditRevision
from nodesh_api.schemas.portability import (
    ARCHIVE_BYTES, ArchivePreview, PublishSnapshot, ReadSnapshot, SharedSnapshot, SnapshotLink,
    SnapshotPayload, SnapshotPreview, SnapshotSelection, WorkspaceArchive,
)
from nodesh_api.schemas.workspace import WorkspaceRead
from nodesh_api.services.archives import export_archive, preview_archive, restore_archive
from nodesh_api.services.graph_edits import EditRejected, verify_revision
from nodesh_api.services.snapshots import payload_digest, publish_snapshot, read_snapshot, snapshot_payload
from nodesh_api.storage import get_uploads_directory

router = APIRouter(prefix="/api/v1", tags=["portability"])
PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
ARCHIVE_TYPE = "application/vnd.nodesh.workspace+json"
ARCHIVE_TOO_LARGE = "The archive exceeds the 64 MiB file limit"


@router.get("/workspaces/{workspace_id}/archive/preview", response_model=ArchivePreview)
def get_archive_preview(workspace_id: UUID, response: Response, session: Session = Depends(get_session)) -> ArchivePreview:
    response.headers.update(PRIVATE)
    return preview_archive(session, require_workspace(session, workspace_id))


@router.post("/workspaces/{workspace_id}/archive")
def download_archive(workspace_id: UUID, revision: EditRevision, session: Session = Depends(get_session),
                     uploads_directory: Path = Depends(get_uploads_directory)) -> Response:
    require_workspace_write(session, workspace_id)
    workspace = require_workspace(session, workspace_id)
    try:
        verify_revision(workspace, revision)
    except EditRejected as error:
        raise HTTPException(error.status, str(error)) from error
    archive = export_archive(session, workspace, uploads_directory).model_dump_json().encode("utf-8")
    if len(archive) > ARCHIVE_BYTES:
        raise HTTPException(413, ARCHIVE_TOO_LARGE)
    session.commit()
    return Response(archive, media_type=ARCHIVE_TYPE,
                    headers={**PRIVATE, "Content-Disposition": 'attachment; filename="nodesh-workspace.nodesh.json"'})


def import_archive(contents: bytearray, session: Session) -> WorkspaceRead:
    try:
        data = WorkspaceArchive.model_validate_json(contents)
        workspace = restore_archive(session, data)
        result = WorkspaceRead.model_validate(workspace)
        session.commit()
        return result
    except (ValidationError, ValueError, KeyError, DataError, IntegrityError, OverflowError) as error:
        session.rollback()
        raise HTTPException(422, "Choose a valid Nodesh workspace archive (version 1 or 2) within workspace limits") from error


@router.post("/workspace-import", status_code=status.HTTP_201_CREATED, response_model=WorkspaceRead)
async def reopen_archive(request: Request, response: Response, session: Session = Depends(get_session)) -> WorkspaceRead:
    if request.headers.get("content-type", "").split(";")[0].strip() not in {ARCHIVE_TYPE, "application/json"}:
        raise HTTPException(415, "Select a Nodesh JSON workspace archive")
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError:
        length = 0
    if length > ARCHIVE_BYTES:
        raise HTTPException(413, ARCHIVE_TOO_LARGE)
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > ARCHIVE_BYTES:
            raise HTTPException(413, ARCHIVE_TOO_LARGE)
        contents.extend(chunk)
    response.headers.update(PRIVATE)
    return await run_in_threadpool(import_archive, contents, session)


@router.post("/workspaces/{workspace_id}/shares/preview", response_model=SnapshotPreview)
def preview_share(workspace_id: UUID, selection: SnapshotSelection, response: Response,
                  session: Session = Depends(get_session)) -> SnapshotPreview:
    require_workspace(session, workspace_id)
    try:
        payload = snapshot_payload(session, workspace_id, selection)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    response.headers.update(PRIVATE)
    return SnapshotPreview(**payload.model_dump(), digest=payload_digest(payload))


@router.post("/workspaces/{workspace_id}/shares", response_model=SnapshotLink, status_code=status.HTTP_201_CREATED)
def create_share(workspace_id: UUID, selection: PublishSnapshot, response: Response,
                 session: Session = Depends(get_session)) -> SnapshotLink:
    require_workspace_write(session, workspace_id)
    try:
        payload = snapshot_payload(session, workspace_id, selection)
        if payload_digest(payload) != selection.digest:
            raise ValueError("The graph changed. Preview it again.")
        snapshot = publish_snapshot(session, workspace_id, payload)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    session.commit()
    response.headers.update(PRIVATE)
    return snapshot


@router.get("/workspaces/{workspace_id}/shares", response_model=list[SnapshotLink])
def list_shares(workspace_id: UUID, response: Response, session: Session = Depends(get_session)) -> list[SnapshotLink]:
    require_workspace(session, workspace_id)
    response.headers.update(PRIVATE)
    return list(session.scalars(select(GraphSnapshot).where(
        GraphSnapshot.workspace_id == workspace_id, GraphSnapshot.expires_at > datetime.now(timezone.utc),
    ).order_by(GraphSnapshot.created_at.desc())))


@router.delete("/workspaces/{workspace_id}/shares/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share(workspace_id: UUID, snapshot_id: UUID, session: Session = Depends(get_session)) -> Response:
    require_workspace_write(session, workspace_id)
    result = session.execute(delete(GraphSnapshot).where(GraphSnapshot.workspace_id == workspace_id, GraphSnapshot.id == snapshot_id))
    if not result.rowcount:
        raise HTTPException(404, "Share link unavailable")
    session.commit()
    return Response(status_code=204, headers=PRIVATE)


@router.post("/shared/read", response_model=SharedSnapshot)
def read_shared_graph(body: ReadSnapshot, response: Response, session: Session = Depends(get_session)) -> SharedSnapshot:
    response.headers.update(PRIVATE)
    snapshot = read_snapshot(session, body.id)
    if snapshot is None:
        raise HTTPException(404, "Share link unavailable", headers=PRIVATE)
    expires_at = snapshot.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return SharedSnapshot(**SnapshotPayload.model_validate(snapshot.payload).model_dump(), expires_at=expires_at)
