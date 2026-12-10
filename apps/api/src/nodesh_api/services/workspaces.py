"""Workspace domain service."""

from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
from uuid import UUID

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nodesh_api.models.analysis import AnalysisRun
from nodesh_api.models.concept import Concept
from nodesh_api.models.document import Document
from nodesh_api.models.relationship import ConceptRelationship, visible_relationship
from nodesh_api.models.snapshot import GraphSnapshot
from nodesh_api.models.workspace import Workspace
from nodesh_api.schemas.workspace import WorkspaceStats
from nodesh_api.storage import delete_workspace_storage

logger = logging.getLogger(__name__)
SESSION_LEASE = timedelta(minutes=30)
CLOSE_GRACE = timedelta(minutes=2)


def create_workspace(session: Session) -> Workspace:
    workspace = Workspace(expires_at=datetime.now(timezone.utc) + SESSION_LEASE)
    session.add(workspace)
    session.flush()
    return workspace


def workspace_is_active(now: datetime):
    return or_(Workspace.expires_at.is_(None), Workspace.expires_at > now)


def get_active_workspace(session: Session, workspace_id: UUID) -> Workspace | None:
    return session.scalar(
        select(Workspace).where(
            Workspace.id == workspace_id, workspace_is_active(datetime.now(timezone.utc))
        )
    )


def lock_active_workspace(session: Session, workspace_id: UUID) -> bool:
    """Serialize workspace writes and cleanup until the caller commits."""
    now = datetime.now(timezone.utc)
    result = session.execute(
        update(Workspace)
        .where(Workspace.id == workspace_id, workspace_is_active(now))
        .values(last_active_at=now)
    )
    return result.rowcount == 1


def advance_workspace_revision(
    session: Session, workspace_id: UUID, *, input_changed: bool = False, graph_changed: bool = False,
    publishing_run: UUID | None = None,
) -> tuple[int, int]:
    """Advance revisions and invalidate outstanding work under the workspace write lock."""
    input_revision, graph_revision = session.execute(
        update(Workspace).where(Workspace.id == workspace_id)
        .values(input_revision=Workspace.input_revision + int(input_changed),
                graph_revision=Workspace.graph_revision + int(graph_changed))
        .returning(Workspace.input_revision, Workspace.graph_revision)
    ).one()
    obsolete = update(AnalysisRun).where(
        AnalysisRun.workspace_id == workspace_id, AnalysisRun.status.in_(("queued", "running")),
    )
    if publishing_run is not None:
        obsolete = obsolete.where(AnalysisRun.id != publishing_run)
    session.execute(obsolete.values(status="superseded", stage=None, finished_at=datetime.now(timezone.utc),
                                    lease_token=None, lease_until=None))
    return input_revision, graph_revision


def renew_workspace_lease(
    session: Session, workspace_id: UUID, lease_id: UUID, *, resume: bool
) -> Workspace | None:
    now = datetime.now(timezone.utc)
    eligible = [
        Workspace.id == workspace_id,
        Workspace.expires_at > now,
    ]
    if not resume:
        eligible.append(Workspace.lease_id == lease_id)
    result = session.execute(
        update(Workspace)
        .where(*eligible)
        .values(lease_id=lease_id, expires_at=now + SESSION_LEASE, last_active_at=now)
    )
    if result.rowcount != 1:
        return None
    workspace = session.get(Workspace, workspace_id)
    session.commit()
    return workspace


def release_workspace_lease(session: Session, workspace_id: UUID, lease_id: UUID) -> None:
    now = datetime.now(timezone.utc)
    deadline = now + CLOSE_GRACE
    session.execute(
        update(Workspace)
        .where(
            Workspace.id == workspace_id,
            Workspace.lease_id == lease_id,
            Workspace.expires_at > now,
        )
        .values(
            expires_at=case((Workspace.expires_at > deadline, deadline), else_=Workspace.expires_at),
            lease_id=None,
        )
    )
    session.commit()


def mark_workspace_for_deletion(session: Session, workspace_id: UUID) -> bool:
    result = session.execute(
        update(Workspace)
        .where(Workspace.id == workspace_id)
        .values(expires_at=datetime.now(timezone.utc), lease_id=None)
    )
    session.commit()
    return result.rowcount == 1


def purge_expired_workspace(
    session: Session, workspace_id: UUID, uploads_directory: Path
) -> bool:
    """Keep the expired database row available for retry if file removal fails."""
    try:
        result = session.execute(
            delete(Workspace).where(
                Workspace.id == workspace_id, Workspace.expires_at <= datetime.now(timezone.utc)
            )
        )
        if result.rowcount == 1:
            delete_workspace_storage(uploads_directory, workspace_id)
        session.commit()
    except (OSError, ValueError, SQLAlchemyError):
        session.rollback()
        raise
    return result.rowcount == 1


def purge_expired_workspaces(session: Session, uploads_directory: Path) -> None:
    session.execute(delete(GraphSnapshot).where(GraphSnapshot.expires_at <= datetime.now(timezone.utc)))
    session.commit()
    expired_ids = list(
        session.scalars(select(Workspace.id).where(Workspace.expires_at <= datetime.now(timezone.utc)))
    )
    session.rollback()
    for workspace_id in expired_ids:
        try:
            purge_expired_workspace(session, workspace_id, uploads_directory)
        except (OSError, ValueError, SQLAlchemyError):
            logger.warning("Could not clean up an expired workspace")


def get_workspace_stats(session: Session, workspace_id: UUID) -> WorkspaceStats:
    """Compute workspace statistics using COUNT queries."""
    document_count = session.scalar(
        select(func.count()).select_from(Document).where(Document.workspace_id == workspace_id)
    ) or 0
    concept_count = session.scalar(
        select(func.count()).select_from(Concept).where(
            Concept.workspace_id == workspace_id, Concept.document_count > 0, Concept.hidden.is_(False)
        )
    ) or 0
    relationship_count = session.scalar(
        select(func.count())
        .select_from(ConceptRelationship)
        .where(ConceptRelationship.workspace_id == workspace_id, visible_relationship())
    ) or 0
    total_characters = session.scalar(
        select(func.coalesce(func.sum(Document.extracted_characters), 0))
        .where(Document.workspace_id == workspace_id)
    ) or 0
    return WorkspaceStats(
        document_count=document_count,
        concept_count=concept_count,
        relationship_count=relationship_count,
        total_characters=total_characters,
    )
