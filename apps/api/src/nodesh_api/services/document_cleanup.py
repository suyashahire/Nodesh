"""Retry deletion of original files after the logical deletion has committed."""

import logging
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nodesh_api.models.document import DocumentCleanup
from nodesh_api.storage import document_storage_path

logger = logging.getLogger(__name__)


def remove_pending_file(session: Session, uploads_directory: Path, storage_key: str) -> None:
    try:
        pending = session.get(DocumentCleanup, storage_key)
        if pending is not None:
            document_storage_path(uploads_directory, pending.workspace_id, pending.storage_key).unlink(missing_ok=True)
            session.execute(delete(DocumentCleanup).where(DocumentCleanup.storage_key == storage_key))
        session.commit()
    except (OSError, ValueError, SQLAlchemyError):
        session.rollback()
        logger.warning("Original document cleanup will retry")


def sweep_pending_files(session: Session, uploads_directory: Path) -> None:
    keys = list(session.scalars(select(DocumentCleanup.storage_key)))
    session.rollback()
    for key in keys:
        remove_pending_file(session, uploads_directory, key)
