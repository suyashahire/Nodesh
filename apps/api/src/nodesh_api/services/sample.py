"""Seed a sample workspace through the regular extraction and analysis pipeline."""

from importlib.resources import files
from io import BytesIO
import logging
from pathlib import Path

from sqlalchemy.orm import Session
from starlette.datastructures import Headers, UploadFile

from nodesh_api.config import get_settings
from nodesh_api.models.workspace import Workspace
from nodesh_api.services.concepts import analyze_workspace
from nodesh_api.services.documents import create_document
from nodesh_api.services.extraction import extract_document
from nodesh_api.services.relationships import extract_workspace_relationships
from nodesh_api.services.workspaces import advance_workspace_revision, create_workspace
from nodesh_api.storage import DocumentUploadError, delete_workspace_storage, store_upload

logger = logging.getLogger(__name__)
SAMPLE_FILES = ("Community Garden Water Plan.pdf", "Community Garden Field Notes.pdf")


def create_sample_workspace(session: Session, uploads_directory: Path) -> Workspace:
    settings = get_settings()
    if len(SAMPLE_FILES) > settings.max_workspace_documents:
        raise DocumentUploadError("Sample exceeds the workspace document limit")

    workspace = create_workspace(session)
    workspace_id = workspace.id
    documents = files("nodesh_api").joinpath("sample_files")
    storage_remaining = settings.max_workspace_storage_bytes
    try:
        for filename in SAMPLE_FILES:
            with BytesIO(documents.joinpath(filename).read_bytes()) as source:
                upload = store_upload(
                    file=UploadFile(source, filename=filename, headers=Headers({"content-type": "application/pdf"})),
                    workspace_id=workspace_id,
                    uploads_directory=uploads_directory,
                    max_upload_bytes=min(settings.max_upload_bytes, storage_remaining),
                )
            storage_remaining -= upload.size_bytes
            create_document(
                session,
                workspace_id=workspace_id,
                upload=upload,
                parsed=extract_document(upload.path, upload.media_type),
            )
        analyze_workspace(session, workspace_id, limit=10)
        workspace.concept_limit = 10
        extract_workspace_relationships(session, workspace_id)
        advance_workspace_revision(session, workspace_id, graph_changed=True)
        session.commit()
    except Exception:
        session.rollback()
        try:
            delete_workspace_storage(uploads_directory, workspace_id)
        except (OSError, ValueError):
            logger.exception("Could not remove failed sample workspace %s", workspace_id)
        raise
    return workspace
