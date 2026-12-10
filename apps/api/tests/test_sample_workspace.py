from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import func, select

from nodesh_api.database import get_session
from nodesh_api.main import app
from nodesh_api.models.workspace import Workspace
from nodesh_api.services import sample

WORKSPACES = "/api/v1/workspaces"


def test_sample_workspace_has_cited_sources_and_an_independent_lease(client: TestClient) -> None:
    existing = f"{WORKSPACES}/{client.post(WORKSPACES).json()['id']}"
    response = client.post(f"{WORKSPACES}/sample")
    assert response.status_code == 201
    assert response.json()["expires_at"]
    workspace = f"{WORKSPACES}/{response.json()['id']}"
    assert workspace != existing
    assert client.post(f"{workspace}/lease", json={"lease_id": str(uuid4()), "action": "resume"}).status_code == 200
    documents = client.get(f"{workspace}/documents").json()
    assert {doc["original_filename"] for doc in documents} == set(sample.SAMPLE_FILES)
    assert all(doc["page_count"] == doc["pages_processed"] == 2 for doc in documents)
    assert client.get(f"{existing}/documents").json() == []

    relationships = client.get(f"{workspace}/relationships").json()
    assert not any(
        (rel["source_name"], rel["relationship_type"], rel["target_name"]) == ("rainwater", "analyzes", "soil moisture")
        for rel in relationships
    )
    assert sum(rel["relationship_type"] != "co_occurs_with" for rel in relationships) >= 2
    relationship = next(rel for rel in relationships if (
        rel["source_name"], rel["relationship_type"], rel["target_name"]
    ) == ("drip irrigation", "improves", "soil moisture"))
    evidence = client.get(f"{workspace}/relationships/{relationship['id']}/evidence").json()
    assert len({item["document_id"] for item in evidence}) == 2
    for item in evidence:
        assert item["snippet"] == "Drip irrigation improves soil moisture."
        assert item["page_number"] == 2
        path = f"/documents/{item['document_id']}"
        passage = client.get(f"{workspace}{path}/passages/{item['passage_id']}").json()
        assert passage["text"][item["passage_start"] : item["passage_end"]] == item["snippet"]
        source = client.get(f"{workspace}{path}/source")
        assert source.status_code == 200
        assert item["snippet"] in PdfReader(BytesIO(source.content)).pages[1].extract_text()
        assert client.get(f"{existing}{path}/source").status_code == 404


def test_sample_failure_removes_workspace_and_uploaded_sources(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    def fail_analysis(*_args, **_kwargs):
        raise RuntimeError("Analysis failed")

    monkeypatch.setattr(sample, "analyze_workspace", fail_analysis)
    with pytest.raises(RuntimeError, match="Analysis failed"):
        client.post(f"{WORKSPACES}/sample")

    assert list((tmp_path / "uploads").iterdir()) == []
    dependency = app.dependency_overrides[get_session]()
    try:
        assert next(dependency).scalar(select(func.count(Workspace.id))) == 0
    finally:
        dependency.close()
