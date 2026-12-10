"""Search source passages in an active anonymous workspace."""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.database import get_session
from nodesh_api.models.document import Document
from nodesh_api.routers.workspaces import require_workspace, require_workspace_write
from nodesh_api.schemas.search import SearchPage
from nodesh_api.services.documents import backfill_pdf_passages, passages_by_document
from nodesh_api.services.search import MAX_QUERY_CHARS, replace_search_index, search_passages, token_values
from nodesh_api.storage import get_uploads_directory

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/search", tags=["search"])


def ensure_search_index(
    session: Session, workspace_id: UUID, uploads_directory: Path, document_ids: list[UUID] | None,
) -> None:
    pending = select(Document).where(Document.workspace_id == workspace_id, Document.search_indexed.is_(False))
    if document_ids is not None:
        pending = pending.where(Document.id.in_(document_ids))
    if session.scalar(pending.with_only_columns(Document.id).limit(1)) is None:
        return

    # Release the read transaction before acquiring the workspace write lock.
    session.rollback()
    require_workspace_write(session, workspace_id)
    documents = list(session.scalars(pending))
    ids = [document.id for document in documents]
    backfill_pdf_passages(session, workspace_id, uploads_directory, ids)
    remaining = [document for document in documents if not document.search_indexed]
    passages = passages_by_document(session, workspace_id, [document.id for document in remaining])
    for document in remaining:
        replace_search_index(session, document, passages.get(document.id, []))
    session.commit()
    require_workspace(session, workspace_id)


@router.get("", response_model=SearchPage)
def search_workspace(
    workspace_id: UUID,
    response: Response,
    q: Annotated[str, Query(max_length=MAX_QUERY_CHARS)] = "",
    document_id: Annotated[list[UUID] | None, Query(max_length=25)] = None,
    limit: Annotated[int, Query(ge=1, le=25)] = 10,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_session),
    uploads_directory: Path = Depends(get_uploads_directory),
) -> SearchPage:
    require_workspace(session, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    query = token_values(q)
    if not query:
        return SearchPage(results=[], total=0, next_offset=None)

    ensure_search_index(session, workspace_id, uploads_directory, document_id)
    return search_passages(session, workspace_id, query, document_id, limit, offset)
