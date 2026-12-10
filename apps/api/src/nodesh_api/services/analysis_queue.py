"""Durable job submission, leasing, and cancellation for workspace analysis."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, case, or_, select, update
from sqlalchemy.orm import Session

from nodesh_api.models.analysis import AnalysisRun
from nodesh_api.models.workspace import Workspace
from nodesh_api.services.workspaces import advance_workspace_revision, workspace_is_active

ENGINE_VERSION = "nodesh-analysis-4"
PARSER_VERSION = "nodesh-extraction-2"
MAX_ATTEMPTS = 3
WORK_LEASE = timedelta(seconds=90)
ACTIVE_STATUSES = ("queued", "running")


@dataclass(frozen=True)
class Claim:
    run_id: UUID
    workspace_id: UUID
    token: UUID
    attempts: int


def latest_run(session: Session, workspace_id: UUID) -> AnalysisRun | None:
    return session.scalar(select(AnalysisRun).where(AnalysisRun.workspace_id == workspace_id)
                          .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()).limit(1))


def publish_edit_revision(session: Session, workspace: Workspace) -> tuple[int, int]:
    """Advance the edited graph and carry pending analysis into the new revision."""
    pending = latest_run(session, workspace.id)
    retry = (pending.concept_limit, pending.uploaded_document_id) if pending and pending.status in ACTIVE_STATUSES else None
    revisions = advance_workspace_revision(session, workspace.id, input_changed=True, graph_changed=True)
    if retry:
        session.refresh(workspace)
        submit_run(session, workspace, *retry)
    return revisions


def submit_run(session: Session, workspace: Workspace, limit: int, uploaded_document_id: UUID | None) -> AnalysisRun:
    existing = latest_run(session, workspace.id)
    if existing is not None and (
        existing.input_revision == workspace.input_revision and existing.engine_version == ENGINE_VERSION
        and existing.concept_limit == limit and existing.uploaded_document_id == uploaded_document_id
    ):
        if existing.status in ACTIVE_STATUSES and existing.base_graph_revision == workspace.graph_revision:
            return existing
        if existing.status == "succeeded" and existing.published_revision == workspace.graph_revision:
            return existing

    now = datetime.now(timezone.utc)
    session.execute(update(AnalysisRun).where(
        AnalysisRun.workspace_id == workspace.id, AnalysisRun.status.in_(ACTIVE_STATUSES),
    ).values(status="superseded", lease_token=None, lease_until=None, stage=None, finished_at=now))
    run = AnalysisRun(workspace_id=workspace.id, input_revision=workspace.input_revision,
                      base_graph_revision=workspace.graph_revision, engine_version=ENGINE_VERSION,
                      concept_limit=limit, uploaded_document_id=uploaded_document_id)
    session.add(run)
    session.flush()
    return run


def belongs_to_current_workspace(now: datetime):
    return select(Workspace.id).where(
        Workspace.id == AnalysisRun.workspace_id, workspace_is_active(now),
        Workspace.input_revision == AnalysisRun.input_revision, Workspace.graph_revision == AnalysisRun.base_graph_revision,
    ).exists()


def claim_next_run(session: Session) -> Claim | None:
    now = datetime.now(timezone.utc)
    available = or_(
        and_(AnalysisRun.status == "queued", AnalysisRun.available_at <= now),
        and_(AnalysisRun.status == "running", AnalysisRun.lease_until <= now),
    )
    candidate_id = session.scalar(
        select(AnalysisRun.id).where(available, belongs_to_current_workspace(now))
        .order_by(AnalysisRun.created_at, AnalysisRun.id).limit(1)
    )
    session.rollback()
    if candidate_id is None:
        return None

    token = uuid4()
    exhausted = AnalysisRun.attempts >= MAX_ATTEMPTS
    active_engine = AnalysisRun.engine_version == ENGINE_VERSION
    can_claim = and_(~exhausted, active_engine)
    row = session.execute(update(AnalysisRun).where(
        AnalysisRun.id == candidate_id, available, belongs_to_current_workspace(now),
    ).values(
        status=case((~active_engine, "superseded"), (exhausted, "failed"), else_="running"),
        stage=case((can_claim, "preparing"), else_=None),
        attempts=AnalysisRun.attempts + case((can_claim, 1), else_=0),
        started_at=case((can_claim, now), else_=AnalysisRun.started_at),
        finished_at=case((can_claim, None), else_=now),
        lease_token=case((can_claim, token), else_=None),
        lease_until=case((can_claim, now + WORK_LEASE), else_=None),
        error=case((exhausted, "Analysis could not finish after several attempts."), else_=None),
    ).returning(AnalysisRun.workspace_id, AnalysisRun.status, AnalysisRun.attempts)).one_or_none()
    session.commit()
    if row is None or row.status != "running":
        return None
    return Claim(candidate_id, row.workspace_id, token, row.attempts)


def owned_run(claim: Claim, now: datetime):
    return and_(AnalysisRun.id == claim.run_id, AnalysisRun.lease_token == claim.token,
                AnalysisRun.status == "running", AnalysisRun.lease_until > now)


def renew_claim(session: Session, claim: Claim, *, stage: str | None = None) -> bool:
    now = datetime.now(timezone.utc)
    statement = update(AnalysisRun).where(owned_run(claim, now), belongs_to_current_workspace(now))
    values = {"lease_until": now + WORK_LEASE}
    if stage is not None:
        values["stage"] = stage
    result = session.execute(statement.values(**values))
    session.commit()
    return result.rowcount == 1


def handle_run_failure(session: Session, claim: Claim) -> None:
    now = datetime.now(timezone.utc)
    retry = claim.attempts < MAX_ATTEMPTS
    session.execute(update(AnalysisRun).where(owned_run(claim, now), belongs_to_current_workspace(now)).values(
        status="queued" if retry else "failed", stage=None, lease_token=None, lease_until=None,
        available_at=now + timedelta(seconds=2 ** claim.attempts), finished_at=None if retry else now,
        error=None if retry else "Analysis could not finish after several attempts.",
    ))
    session.commit()


def cancel_run(session: Session, run: AnalysisRun) -> None:
    session.execute(update(AnalysisRun).where(AnalysisRun.id == run.id, AnalysisRun.status.in_(ACTIVE_STATUSES))
                    .values(status="cancelled", finished_at=datetime.now(timezone.utc), stage=None,
                            lease_token=None, lease_until=None))
    session.refresh(run)
