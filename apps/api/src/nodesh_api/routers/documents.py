"""Workspace-scoped document ingestion HTTP contract."""

from hashlib import sha256
import json
from pathlib import Path
from threading import BoundedSemaphore
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nodesh_api.config import get_settings
from nodesh_api.database import get_session
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.schemas.comparison import WorkspaceDocumentComparison
from nodesh_api.schemas.document import DocumentDetail, DocumentPassageRead, DocumentRead, OutlineEntry, SectionEvidence
from nodesh_api.services.analysis_queue import submit_run
from nodesh_api.services.document_cleanup import remove_pending_file
from nodesh_api.services.document_comparison import compare_workspace_documents
from nodesh_api.services.documents import create_document, delete_document, document_source_path, get_document, list_documents
from nodesh_api.services.extraction import CsvHeaderMode, TextExtractionError, extract_document
from nodesh_api.services.ocr import IMAGE_MEDIA_TYPES
from nodesh_api.services.outline import document_outline, section_evidence
from nodesh_api.storage import DocumentUploadError, get_uploads_directory, store_upload

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/documents", tags=["documents"])
extraction_slots = BoundedSemaphore(2)


def available_storage(session: Session, workspace_id: UUID) -> int:
    settings = get_settings()
    count, storage = session.execute(select(func.count(), func.coalesce(func.sum(Document.size_bytes), 0))
                                     .where(Document.workspace_id == workspace_id)).one()
    if count >= settings.max_workspace_documents:
        raise HTTPException(status_code=400, detail=f"Workspace document limit reached (maximum {settings.max_workspace_documents} documents)")
    remaining = settings.max_workspace_storage_bytes - storage
    if remaining <= 0:
        raise HTTPException(status_code=400, detail="Workspace storage quota reached")
    return remaining


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def upload_document(
    workspace_id: UUID,
    file: UploadFile = File(...),
    auto_analyze: bool = Form(False),
    request_id: UUID | None = Form(None),
    csv_header_mode: CsvHeaderMode = Form("auto"),
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> DocumentRead:
    """Store and extract one document in an existing anonymous workspace with strict quota controls."""
    require_workspace(session, workspace_id)
    settings = get_settings()
    def previous_upload() -> Document | None:
        if request_id is None:
            return None
        return session.scalar(select(Document).where(
            Document.workspace_id == workspace_id, Document.upload_request_id == request_id,
        ))

    remaining = available_storage(session, workspace_id) if previous_upload() is None else None
    session.rollback()

    try:
        upload = store_upload(
            file=file,
            workspace_id=workspace_id,
            uploads_directory=uploads_directory,
            max_upload_bytes=settings.max_upload_bytes,
        )
    except DocumentUploadError as error:
        err_msg = str(error)
        if "bytes or smaller" in err_msg:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=err_msg
            ) from error
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=err_msg
        ) from error

    # Check for empty file
    if upload.size_bytes == 0:
        upload.path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This file appears to be empty.",
        )

    mode = csv_header_mode if upload.media_type == "text/csv" else None
    fingerprint = sha256(json.dumps([upload.digest, upload.original_filename, auto_analyze, mode]).encode()).hexdigest()
    committed = False
    try:
        existing = previous_upload()
        session.rollback()
        if existing is None:
            if remaining is not None and upload.size_bytes > remaining:
                raise HTTPException(status_code=400, detail="This file exceeds the remaining workspace storage quota")
            if not extraction_slots.acquire(blocking=False):
                raise HTTPException(503, "Document extraction is busy. Try again shortly.", headers={"Retry-After": "3"})
            try:
                parsed = extract_document(upload.path, upload.media_type, csv_header_mode=mode or "auto")
            finally:
                extraction_slots.release()

        # File parsing and OCR run before taking the workspace write lock.
        require_workspace_write(session, workspace_id)
        if previous := previous_upload():
            if previous.upload_fingerprint != fingerprint:
                raise HTTPException(409, "This upload request was already used for a different file or options")
            session.commit()
            return previous
        if existing is not None:
            raise HTTPException(409, "The original upload was removed. Start a new upload.")
        if upload.size_bytes > available_storage(session, workspace_id):
            raise HTTPException(status_code=400, detail="This file exceeds the remaining workspace storage quota")
        document = create_document(
            session,
            workspace_id=workspace_id,
            upload=upload,
            parsed=parsed,
            request_id=request_id,
            fingerprint=fingerprint if request_id else None,
            csv_header_mode=mode,
        )
        if auto_analyze:
            workspace = require_workspace(session, workspace_id)
            submit_run(session, workspace, workspace.concept_limit, document.id)
        session.commit()
        committed = True
        return document
    except TextExtractionError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    finally:
        if not committed:
            upload.path.unlink(missing_ok=True)


@router.get("/{document_id}/passages/{passage_id}", response_model=DocumentPassageRead)
def get_document_passage(
    workspace_id: UUID, document_id: UUID, passage_id: UUID, response: Response,
    session: Session = Depends(get_session),
) -> DocumentPassageRead:
    require_workspace(session, workspace_id)
    passage = session.scalar(
        select(DocumentPassage).join(Document).where(
            Document.workspace_id == workspace_id,
            DocumentPassage.document_id == document_id,
            DocumentPassage.id == passage_id,
        )
    )
    if passage is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source passage not found")
    response.headers["Cache-Control"] = "private, no-store"
    return passage


@router.get("/{document_id}/source", response_class=FileResponse)
def get_document_source(
    workspace_id: UUID, document_id: UUID, session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> FileResponse:
    require_workspace(session, workspace_id)
    document = get_document(session, workspace_id, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source document not found")
    path = document_source_path(document, uploads_directory)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source document not found")
    return FileResponse(
        path, media_type=document.media_type, filename=document.original_filename,
        content_disposition_type="inline" if document.media_type in IMAGE_MEDIA_TYPES | {"application/pdf"} else "attachment",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{document_id}/outline", response_model=list[OutlineEntry])
def get_document_outline(
    workspace_id: UUID, document_id: UUID, response: Response, session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> list[OutlineEntry]:
    require_workspace(session, workspace_id)
    document = get_document(session, workspace_id, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    response.headers["Cache-Control"] = "private, no-store"
    return document_outline(session, document, uploads_directory)


@router.get("/{document_id}/outline/{section_id}", response_model=SectionEvidence)
def get_section_evidence(
    workspace_id: UUID, document_id: UUID, section_id: str, response: Response, session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> SectionEvidence:
    require_workspace(session, workspace_id)
    document = get_document(session, workspace_id, document_id)
    evidence = section_evidence(session, document, section_id, uploads_directory) if document is not None else None
    if evidence is None:
        raise HTTPException(status_code=404, detail="Source section not found")
    response.headers["Cache-Control"] = "private, no-store"
    return evidence


@router.get("", response_model=list[DocumentRead])
def get_documents(workspace_id: UUID, session: Session = Depends(get_session)) -> list[DocumentRead]:
    """List document metadata for one workspace."""
    require_workspace(session, workspace_id)
    return list_documents(session, workspace_id)


@router.get("/comparison", response_model=WorkspaceDocumentComparison)
def get_documents_comparison(
    workspace_id: UUID, session: Session = Depends(get_session)
) -> WorkspaceDocumentComparison:
    """Return multi-document comparison showing shared and unique concepts and pairwise Jaccard overlap."""
    require_workspace(session, workspace_id)
    return compare_workspace_documents(session, workspace_id)


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document_detail(
    workspace_id: UUID, document_id: UUID, session: Session = Depends(get_session)
) -> DocumentDetail:
    """Return a document's stored extracted text within its owning workspace."""
    require_workspace(session, workspace_id)
    document = get_document(session, workspace_id, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document(
    workspace_id: UUID,
    document_id: UUID,
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> Response:
    """Delete a document, its physical file, and its concept links."""
    require_workspace_write(session, workspace_id)
    document = delete_document(session, workspace_id, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    storage_key, has_original = document.storage_key, document.has_original
    session.commit()
    if has_original:
        remove_pending_file(session, uploads_directory, storage_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
