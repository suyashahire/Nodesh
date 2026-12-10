from contextlib import contextmanager
from dataclasses import replace
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import delete, update

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.services import extraction


def create_workspace(client: TestClient) -> str:
    response = client.post("/api/v1/workspaces")
    assert response.status_code == 201
    return f"/api/v1/workspaces/{response.json()['id']}"


def upload_pdf(client: TestClient, workspace: str, pages: list[str]):
    pdf = build_pdf(pages)
    response = client.post(
        f"{workspace}/documents", files={"file": ("guide.pdf", pdf, "application/pdf")}
    )
    assert response.status_code == 201
    return response.json(), pdf


def test_long_pdf_evidence_reaches_exact_source_beyond_old_limit(client: TestClient) -> None:
    workspace = create_workspace(client)
    doc, pdf = upload_pdf(
        client, workspace,
        ["General handbook."] * 63 + ["Overview.\nFalcon uses\n   Harbor.\nAdditional context."] + [""] * 6,
    )
    assert (doc["page_count"], doc["pages_processed"], doc["pages_with_text"]) == (70, 70, 64)
    assert doc["extraction_truncated"] is False

    analyzed = client.post(f"{workspace}/analyze")
    assert analyzed.status_code == 200
    relationship = next(
        rel for rel in analyzed.json()["relationships"]
        if (rel["source_name"], rel["relationship_type"], rel["target_name"]) == ("falcon", "uses", "harbor")
    )
    evidence = client.get(f"{workspace}/relationships/{relationship['id']}/evidence").json()[0]
    assert evidence["page_number"] == 64
    assert evidence["snippet"] == "Falcon uses Harbor."
    passage_path = f"/documents/{doc['id']}/passages/{evidence['passage_id']}"
    passage = client.get(workspace + passage_path)
    assert passage.status_code == 200
    assert passage.headers["cache-control"] == "private, no-store"
    text = passage.json()["text"]
    highlighted_text = text[evidence["passage_start"] : evidence["passage_end"]]
    assert "\n" in highlighted_text
    assert " ".join(highlighted_text.split()) == evidence["snippet"]
    assert "Additional context." in text

    source_path = f"/documents/{doc['id']}/source"
    source = client.get(workspace + source_path)
    assert source.content == pdf
    assert source.headers["content-type"] == "application/pdf"
    assert source.headers["cache-control"] == "private, no-store"
    second_workspace = create_workspace(client)
    assert client.get(second_workspace + passage_path).status_code == 404
    assert client.get(second_workspace + source_path).status_code == 404
    assert client.delete(f"{workspace}/documents/{doc['id']}").status_code == 204
    assert client.get(workspace + passage_path).status_code == 404
    assert client.get(workspace + source_path).status_code == 404


def test_reports_pdf_character_and_page_truncation(client: TestClient, monkeypatch) -> None:
    settings = extraction.get_settings()
    monkeypatch.setattr(extraction, "get_settings", lambda: replace(settings, max_pdf_pages=1))
    workspace = create_workspace(client)
    doc, _ = upload_pdf(client, workspace, ["Falcon uses Harbor.", "Harbor powers Falcon."])
    assert doc["pages_processed"] == 1
    assert doc["page_count"] == 2
    assert doc["extraction_truncated"] is True

    monkeypatch.setattr(extraction, "get_settings", lambda: replace(settings, max_extracted_characters=10))
    doc, _ = upload_pdf(client, workspace, ["Falcon uses Harbor."])
    assert doc["pages_processed"] == 1
    assert doc["page_count"] == 1
    assert doc["extracted_characters"] == 10
    assert doc["extraction_truncated"] is True


def test_pdf_analysis_does_not_pair_mentions_on_different_pages(client: TestClient) -> None:
    workspace = create_workspace(client)
    upload_pdf(client, workspace, ["Falcon uses", "Harbor"])
    graph = client.post(f"{workspace}/analyze").json()
    assert {node["name"] for node in graph["concepts"]} == {"falcon", "harbor"}
    assert graph["relationships"] == []


def test_reanalysis_backfills_legacy_pdf_once(client: TestClient) -> None:
    workspace = create_workspace(client)
    doc, _ = upload_pdf(client, workspace, ["Preface.", "Falcon uses Harbor."])
    doc_id = UUID(doc["id"])
    database_session = contextmanager(client.app.dependency_overrides[get_session])
    with database_session() as session:
        session.execute(delete(DocumentPassage).where(DocumentPassage.document_id == doc_id))
        session.execute(update(Document).where(Document.id == doc_id).values(page_count=None, extracted_text="Preface."))
        session.commit()

    seen_passages = []
    for _ in range(2):
        analyzed = client.post(f"{workspace}/analyze").json()
        edge = next(rel for rel in analyzed["relationships"] if rel["relationship_type"] == "uses")
        evidence = client.get(f"{workspace}/relationships/{edge['id']}/evidence").json()[0]
        assert evidence["page_number"] == 2
        seen_passages.append(evidence["passage_id"])
    assert seen_passages[0] == seen_passages[1]
