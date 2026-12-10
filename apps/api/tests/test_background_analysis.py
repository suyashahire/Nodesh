from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, update

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.models.analysis import AnalysisRun, DocumentAnalysisCache
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.workspace import Workspace
from nodesh_api.services import background_analysis
from nodesh_api.services.analysis_queue import MAX_ATTEMPTS, claim_next_run
from nodesh_api.services.background_analysis import execute_analysis, load_inputs, prepare_analysis, publish_analysis
from nodesh_api.services.workspaces import purge_expired_workspace


def create_workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def upload(client: TestClient, base: str, text: str, *, pdf: bool = False) -> str:
    file = ("note.pdf", build_pdf(["Overview.", text]), "application/pdf") if pdf else ("note.txt", text.encode(), "text/plain")
    response = client.post(f"{base}/documents", files={"file": file})
    response.raise_for_status()
    return response.json()["id"]


def submit(client: TestClient, base: str, document_id: str | None = None) -> dict:
    params = {"uploaded_document_id": document_id} if document_id else {}
    response = client.post(f"{base}/analyze/runs", params=params)
    assert response.status_code == 202
    return response.json()


def take_job(session_factory):
    with session_factory() as session:
        claim = claim_next_run(session)
    assert claim is not None
    return claim


def status(client: TestClient, base: str, run_id: str) -> dict:
    response = client.get(f"{base}/analyze/runs/{run_id}")
    response.raise_for_status()
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


@pytest.mark.parametrize("started", [False, True])
def test_merge_requeues_pending_upload_analysis(client: TestClient, tmp_path: Path, started: bool) -> None:
    base = create_workspace(client)
    factory = contextmanager(client.app.dependency_overrides[get_session])
    upload(client, base, "Falcon uses Harbor.")
    initial = client.post(f"{base}/analyze").json()
    concepts = {item["name"]: item["id"] for item in initial["concepts"]}
    document_id = upload(client, base, "Quartz powers Cedar.")
    pending = submit(client, base, document_id)
    if started:
        take_job(factory)

    merge = client.post(f"{base}/concepts/merge", json={
        "source_concept_id": concepts["falcon"], "target_concept_id": concepts["harbor"],
    })
    merge.raise_for_status()
    assert status(client, base, pending["id"])["status"] == "superseded"
    replacement = client.get(f"{base}/analyze/runs/latest").json()
    assert replacement["id"] != pending["id"]
    assert replacement["input_revision"] > pending["input_revision"]
    assert replacement["uploaded_document_id"] == document_id

    execute_analysis(take_job(factory), factory, tmp_path / "uploads")
    published = status(client, base, replacement["id"])
    assert published["status"] == "succeeded"
    assert published["upload_changes"]["document_id"] == document_id
    assert {item["label"] for item in client.get(f"{base}/graph").json()["nodes"]} == {"harbor", "quartz", "cedar"}


def test_job_coalesces_publishes_atomically_and_reuses_unchanged_sources(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = create_workspace(client)
    factory = contextmanager(client.app.dependency_overrides[get_session])
    first_doc = upload(client, base, "Falcon uses Harbor.", pdf=True)
    run = submit(client, base, first_doc)
    assert run["status"] == "queued"
    assert submit(client, base, first_doc)["id"] == run["id"]
    first_claim = take_job(factory)
    assert status(client, base, run["id"])["stage"] == "preparing"
    assert client.get(f"{base}/graph").json() == {"nodes": [], "edges": []}
    execute_analysis(first_claim, factory, tmp_path / "uploads")
    first = status(client, base, run["id"])
    assert first["status"] == "succeeded" and first["published_revision"] == 1
    assert first["upload_changes"]["new_relationship_ids"]
    assert submit(client, base, first_doc)["id"] == first["id"]
    graph = client.get(f"{base}/graph").json()
    assert any(edge["relationship_type"] == "uses" for edge in graph["edges"])

    built = []
    observed = []
    build_profile = background_analysis.build_concept_profile
    observe_relationships = background_analysis.observe_document_relationships

    def record_profile(text):
        built.append(text)
        return build_profile(text)

    def record_observation(source, links, names):
        observed.append(str(source.document.id))
        return observe_relationships(source, links, names)

    monkeypatch.setattr(background_analysis, "build_concept_profile", record_profile)
    monkeypatch.setattr(background_analysis, "observe_document_relationships", record_observation)
    second_doc = upload(client, base, "Quartz powers Cedar.")
    later = submit(client, base, second_doc)
    assert later["input_revision"] > first["input_revision"]
    assert client.get(f"{base}/graph").json() == graph
    execute_analysis(take_job(factory), factory, tmp_path / "uploads")
    finished = status(client, base, later["id"])
    assert finished["status"] == "succeeded" and finished["published_revision"] == 2
    assert client.get(f"{base}/analyze/runs/latest").json()["id"] == later["id"]
    assert built == ["Quartz powers Cedar."]
    assert observed == [second_doc]
    assert {node["label"] for node in client.get(f"{base}/graph").json()["nodes"]} >= {"falcon", "harbor", "quartz", "cedar"}
    assert client.get(f"{create_workspace(client)}/analyze/runs/{run['id']}").status_code == 404


@pytest.mark.parametrize("interruption", ["cancel", "delete", "merge", "expire", "sync"])
def test_staged_work_cannot_overwrite_a_changed_workspace(
    client: TestClient, tmp_path: Path, interruption: str,
) -> None:
    base = create_workspace(client)
    workspace_id = UUID(base.rsplit("/", 1)[1])
    factory = contextmanager(client.app.dependency_overrides[get_session])
    document_id = upload(client, base, "Falcon uses Harbor.")
    initial = client.post(f"{base}/analyze").json()
    if interruption == "expire":
        published = submit(client, base)
        execute_analysis(take_job(factory), factory, tmp_path / "uploads")
        assert status(client, base, published["id"])["status"] == "succeeded"
    run = submit(client, base, document_id)
    claim = take_job(factory)
    with factory() as session:
        inputs = load_inputs(session, claim)
    assert inputs is not None
    staged = prepare_analysis(claim.workspace_id, inputs, tmp_path / "uploads", lambda _stage: True)
    assert staged is not None

    if interruption == "cancel":
        assert client.post(f"{base}/analyze/runs/{run['id']}/cancel").json()["status"] == "cancelled"
    elif interruption == "delete":
        assert client.delete(f"{base}/documents/{document_id}").status_code == 204
    elif interruption == "merge":
        concepts = {item["name"]: item["id"] for item in initial["concepts"]}
        client.post(f"{base}/concepts/merge", json={"source_concept_id": concepts["falcon"],
                                                 "target_concept_id": concepts["harbor"]}).raise_for_status()
    elif interruption == "expire":
        with factory() as session:
            session.execute(update(Workspace).where(Workspace.id == workspace_id).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ))
            session.commit()
        assert client.get(f"{base}/analyze/runs/{run['id']}").status_code == 404
    else:
        client.post(f"{base}/analyze").raise_for_status()

    with factory() as session:
        assert not publish_analysis(session, claim, staged)
    if interruption == "expire":
        with factory() as session:
            assert session.scalar(select(func.count()).select_from(DocumentAnalysisCache)) == 1
            assert purge_expired_workspace(session, workspace_id, tmp_path / "uploads")
            assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 0
            assert session.scalar(select(func.count()).select_from(DocumentAnalysisCache)) == 0
    elif interruption != "cancel":
        assert status(client, base, run["id"])["status"] == "superseded"


def test_a_worker_can_reclaim_an_expired_lease_and_bounds_attempts(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = create_workspace(client)
    factory = contextmanager(client.app.dependency_overrides[get_session])
    upload(client, base, "Falcon uses Harbor.")
    run = submit(client, base)
    first = take_job(factory)
    with factory() as session:
        session.get(AnalysisRun, first.run_id).lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    second = take_job(factory)
    assert second.run_id == first.run_id and second.token != first.token and second.attempts == 2
    execute_analysis(first, factory, tmp_path / "uploads")
    assert status(client, base, run["id"])["status"] == "running"

    def fail(*_args):
        raise RuntimeError("Worker stopped during analysis")

    monkeypatch.setattr(background_analysis, "prepare_analysis", fail)
    execute_analysis(second, factory, tmp_path / "uploads")
    assert status(client, base, run["id"])["status"] == "queued"
    with factory() as session:
        session.get(AnalysisRun, first.run_id).available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    final_claim = take_job(factory)
    assert final_claim.attempts == MAX_ATTEMPTS
    execute_analysis(final_claim, factory, tmp_path / "uploads")
    assert status(client, base, run["id"])["status"] == "failed"
    assert submit(client, base)["id"] != run["id"]


def test_background_job_backfills_legacy_pdf_and_cites_the_published_passage(client: TestClient, tmp_path: Path) -> None:
    base = create_workspace(client)
    factory = contextmanager(client.app.dependency_overrides[get_session])
    doc_id = upload(client, base, "Falcon uses Harbor.", pdf=True)
    with factory() as session:
        document = session.get(Document, UUID(doc_id))
        document.page_count = None
        for passage in session.scalars(select(DocumentPassage).where(DocumentPassage.document_id == document.id)):
            session.delete(passage)
        session.commit()
    run = submit(client, base, doc_id)
    execute_analysis(take_job(factory), factory, tmp_path / "uploads")
    assert status(client, base, run["id"])["status"] == "succeeded"
    edge = next(edge for edge in client.get(f"{base}/graph").json()["edges"] if edge["relationship_type"] == "uses")
    item, = client.get(f"{base}/relationships/{edge['id']}/evidence").json()
    assert item["page_number"] == 2
    assert client.get(f"{base}/documents/{doc_id}/passages/{item['passage_id']}").status_code == 200
