from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.labels import bounded_graph_label
from nodesh_api.main import app
from nodesh_api.operations import SCHEMA_REVISION
from nodesh_api.services.document_cleanup import sweep_pending_files


def workspace(client):
    return "/api/v1/workspaces/" + client.post("/api/v1/workspaces").json()["id"]


def upload(client, base, name, content, media_type, **options):
    response = client.post(f"{base}/documents", files={"file": (name, content, media_type)}, data=options)
    response.raise_for_status()
    return response.json()


def test_upload_queues_atomically_and_replays_the_same_response(client):
    base = workspace(client)
    request = {"request_id": str(uuid4()), "auto_analyze": "true"}
    payload = b"Falcon uses Harbor."
    first = upload(client, base, "notes.txt", payload, "text/plain", **request)
    run = client.get(f"{base}/analyze/runs/latest").json()
    assert run["status"] == "queued" and run["uploaded_document_id"] == first["id"]
    assert upload(client, base, "notes.txt", payload, "text/plain", **request)["id"] == first["id"]
    different = client.post(f"{base}/documents", data=request, files={"file": ("notes.txt", b"A different file.", "text/plain")})
    assert different.status_code == 409
    assert [item["id"] for item in client.get(f"{base}/documents").json()] == [first["id"]]
    assert client.get(f"{base}/analyze/runs/latest").json()["id"] == run["id"]


def test_document_delete_rollback_preserves_original_and_cleanup_retries(client, monkeypatch, tmp_path):
    base = workspace(client)
    doc = upload(client, base, "notes.txt", b"Falcon uses Harbor.", "text/plain")
    url = f"{base}/documents/{doc['id']}"
    commit = Session.commit
    with monkeypatch.context() as patch:
        def fail(_session):
            raise RuntimeError("Synthetic database commit failure")

        patch.setattr(Session, "commit", fail)
        with pytest.raises(RuntimeError, match="Synthetic database commit failure"):
            client.delete(url)
    assert client.get(url).status_code == 200
    assert client.get(f"{url}/source").content == b"Falcon uses Harbor."
    assert Session.commit == commit

    root = tmp_path / "uploads"
    original = next(root.rglob("*.txt"))
    unlink = Path.unlink
    with monkeypatch.context() as patch:
        def fail_if_original(self, *args, **kwargs):
            if self == original:
                raise OSError("Synthetic file cleanup failure")
            return unlink(self, *args, **kwargs)

        patch.setattr(Path, "unlink", fail_if_original)
        assert client.delete(url).status_code == 204
    assert original.exists()
    assert client.get(f"{url}/source").status_code == 404
    sessions = app.dependency_overrides[get_session]()
    try:
        sweep_pending_files(next(sessions), root)
    finally:
        sessions.close()
    assert not original.exists()


def test_pdf_preserves_measurements_and_removes_labeled_page_numbers(client):
    base = workspace(client)
    content = build_pdf([
        f"Tank volume: {volume} litres\nNotes from the field team\nThe tank was inspected\nValves were checked\nPage {page} of 3"
        for page, volume in enumerate((105, 215, 330), 1)
    ])
    doc = upload(client, base, "measurements.pdf", content, "application/pdf")
    result = client.get(f"{base}/documents/{doc['id']}").json()
    assert result["pages_with_text"] == 3 and not result["extraction_truncated"]
    for volume in (105, 215, 330):
        assert f"Tank volume: {volume} litres" in result["extracted_text"]
    assert "Page 1 of 3" not in result["extracted_text"]


def test_csv_header_detection_preserves_ambiguous_data_and_supports_override(client):
    base = workspace(client)
    for mode, expected in (("auto", True), ("none", True), ("header", False)):
        doc = upload(client, base, "roster.csv", b"Anjali,Marketing\nRohan,Engineering\n", "text/csv", csv_header_mode=mode)
        result = client.get(f"{base}/documents/{doc['id']}").json()["extracted_text"]
        assert ("Anjali" in result) is expected
        assert "Rohan" in result


def long_label_round_trip(client):
    base = workspace(client)
    key = "org.acme." + ".".join(["CustomerLedgerReconciliation"] * 7)
    upload(client, base, "identifiers.txt", f"Falcon uses {key}. Falcon depends on {key}.".encode(), "text/plain")
    analysis = client.post(f"{base}/analyze")
    analysis.raise_for_status()
    assert key in {node["label"] for node in analysis.json()["graph"]["nodes"]}
    preview = client.get(f"{base}/archive/preview").json()
    response = client.post(f"{base}/archive", json=preview)
    response.raise_for_status()
    archive = response.json()
    assert archive["version"] == 2
    assert client.post("/api/v1/workspace-import", json={**archive, "version": 1}).status_code == 422
    imported = client.post("/api/v1/workspace-import", json=archive)
    imported.raise_for_status()
    graph = client.get(f"/api/v1/workspaces/{imported.json()['id']}/graph").json()
    assert key in {node["label"] for node in graph["nodes"]}


def test_large_label_archive_round_trip(client):
    long_label_round_trip(client)
    prefix = "a" * 600
    assert len(bounded_graph_label(prefix + "b")) == 512
    assert bounded_graph_label(prefix + "b") != bounded_graph_label(prefix + "c")


def test_swagger_initialization_has_a_nonce_without_changing_api_policy(client):
    docs = client.get("/docs")
    assert docs.status_code == 200
    nonce = re.search(r'<script nonce="([^"]+)">', docs.text)
    assert nonce and f"'nonce-{nonce[1]}'" in docs.headers["content-security-policy"]
    assert "swagger-ui-bundle.js" in docs.text
    assert "'nonce-" not in client.get("/healthz").headers["content-security-policy"]


def run_migration(url, revision, *flags):
    config = Path(__file__).resolve().parents[1] / "alembic.ini"
    return subprocess.run([sys.executable, "-m", "alembic", "-c", str(config), "upgrade", revision, *flags],
                          env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True, check=True)


def test_postgres_percent_encoded_password_compiles_offline():
    result = run_migration("postgresql+psycopg://nodesh:sample%40pass%25word@localhost/nodesh", "head", "--sql")
    assert "ALTER TABLE concepts ALTER COLUMN name TYPE VARCHAR(512)" in result.stdout


@pytest.mark.skipif(os.environ.get("NODESH_TEST_POSTGRES") != "1", reason="requires a disposable PostgreSQL database")
def test_postgres_populated_migration_and_archive_round_trip():
    url = os.environ["DATABASE_URL"]
    engine = create_engine(url, hide_parameters=True)
    run_migration(url, "20261115_0014")
    legacy = uuid4()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO workspaces (id, created_at, last_active_at) VALUES (:id, :now, :now)"),
                           {"id": legacy, "now": datetime.now(timezone.utc)})
    run_migration(url, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == SCHEMA_REVISION
        assert connection.execute(text("SELECT id FROM workspaces WHERE id = :id"), {"id": legacy}).scalar_one() == legacy
    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 200
        long_label_round_trip(client)
    engine.dispose()
