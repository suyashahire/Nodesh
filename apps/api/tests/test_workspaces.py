from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from nodesh_api.database import get_session
from nodesh_api.models.workspace import Workspace
from nodesh_api.services import workspaces


@pytest.fixture
def lease_clock(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 12, 9, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(workspaces, "datetime", Clock)
    return Clock

def test_create_and_resume_anonymous_workspace(client: TestClient) -> None:
    created = client.post("/api/v1/workspaces")

    assert created.status_code == 201
    payload = created.json()
    assert UUID(payload["id"])
    assert datetime.fromisoformat(payload["created_at"])
    assert datetime.fromisoformat(payload["last_active_at"])

    resumed = client.get(f"/api/v1/workspaces/{payload['id']}")

    assert resumed.status_code == 200
    assert resumed.json()["id"] == payload["id"]


def test_unknown_workspace_cannot_be_resumed(client: TestClient) -> None:
    response = client.get(f"/api/v1/workspaces/{uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Workspace not found"}


def test_deleting_workspace_removes_its_data_and_source_files(
    client: TestClient, tmp_path: Path
) -> None:
    workspace_id = client.post("/api/v1/workspaces").json()["id"]
    uploaded = client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("private.txt", b"private workspace data", "text/plain")},
    )
    assert uploaded.status_code == 201

    deleted = client.delete(f"/api/v1/workspaces/{workspace_id}")

    assert deleted.status_code == 204
    assert client.get(f"/api/v1/workspaces/{workspace_id}").status_code == 404
    assert not (tmp_path / "uploads" / workspace_id).exists()


def test_workspace_stats_returns_counts(client: TestClient) -> None:
    workspace_id = client.post("/api/v1/workspaces").json()["id"]

    # Initial stats
    stats = client.get(f"/api/v1/workspaces/{workspace_id}/stats")
    assert stats.status_code == 200
    assert stats.json() == {
        "document_count": 0,
        "concept_count": 0,
        "relationship_count": 0,
        "total_characters": 0,
    }

    # Upload document
    client.post(
        f"/api/v1/workspaces/{workspace_id}/documents",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )

    stats2 = client.get(f"/api/v1/workspaces/{workspace_id}/stats").json()
    assert stats2["document_count"] == 1
    assert stats2["total_characters"] == len("hello world")


def test_workspace_lease_expires_and_purge_retries(client, tmp_path, monkeypatch, lease_clock):
    created = client.post("/api/v1/workspaces").json()
    workspace = f"/api/v1/workspaces/{created['id']}"
    lease = f"{workspace}/lease"
    first_page, next_page = str(uuid4()), str(uuid4())

    def renew(page, action):
        return client.post(lease, json={"lease_id": page, "action": action})

    def close(page):
        assert client.post(f"{lease}/release", params={"lease_id": page}).status_code == 204

    assert renew(first_page, "resume").status_code == 200
    upload = client.post(f"{workspace}/documents", files={"file": ("notes.txt", b"Sample text.", "text/plain")})
    assert upload.status_code == 201
    close(first_page)
    assert renew(first_page, "heartbeat").status_code == 409
    assert datetime.fromisoformat(client.get(workspace).json()["expires_at"]) == lease_clock.current + timedelta(minutes=2)
    lease_clock.current += timedelta(minutes=1)
    assert renew(next_page, "resume").status_code == 200
    close(first_page)
    assert renew(first_page, "heartbeat").status_code == 409
    assert datetime.fromisoformat(client.get(workspace).json()["expires_at"]) == lease_clock.current + timedelta(minutes=30)
    lease_clock.current += timedelta(minutes=15)
    assert renew(next_page, "heartbeat").status_code == 200
    assert datetime.fromisoformat(client.get(workspace).json()["expires_at"]) == lease_clock.current + timedelta(minutes=30)
    close(next_page)
    lease_clock.current += timedelta(minutes=2)

    for endpoint in ("", "/stats", "/graph", "/concepts", "/documents", "/documents/comparison", "/relationships"):
        assert client.get(workspace + endpoint).status_code == 404
    assert client.post(workspace + "/analyze").status_code == 404
    assert renew(next_page, "resume").status_code == 404

    uploads = tmp_path / "uploads"
    original_delete = workspaces.delete_workspace_storage

    def fail_removal(*_):
        raise OSError("temporary storage error")

    database_session = contextmanager(client.app.dependency_overrides[get_session])
    monkeypatch.setattr(workspaces, "delete_workspace_storage", fail_removal)
    with database_session() as session:
        workspaces.purge_expired_workspaces(session, uploads)
        assert session.get(Workspace, UUID(created["id"])) is not None
        assert (uploads / created["id"]).exists()
    monkeypatch.setattr(workspaces, "delete_workspace_storage", original_delete)
    with database_session() as session:
        workspaces.purge_expired_workspaces(session, uploads)
        assert session.get(Workspace, UUID(created["id"])) is None
    assert not (uploads / created["id"]).exists()


def test_missing_close_uses_lease_deadline_and_existing_workspaces_stay_active(client, lease_clock):
    database_session = contextmanager(client.app.dependency_overrides[get_session])
    with database_session() as session:
        legacy = Workspace()
        session.add(legacy)
        session.commit()
        legacy_id = legacy.id
    created = client.post("/api/v1/workspaces").json()
    lease_clock.current += timedelta(minutes=31)
    assert client.get(f"/api/v1/workspaces/{created['id']}").status_code == 404
    legacy_response = client.get(f"/api/v1/workspaces/{legacy_id}")
    assert legacy_response.status_code == 200
    assert legacy_response.json()["expires_at"] is None

