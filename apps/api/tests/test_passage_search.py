from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID

from docx import Document as WordDocument
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.search import SearchChunk, SearchTerm
from nodesh_api.models.workspace import Workspace


def workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def upload(client: TestClient, base: str, name: str, content: bytes, media_type: str = "text/plain") -> str:
    response = client.post(f"{base}/documents", files={"file": (name, content, media_type)})
    response.raise_for_status()
    return response.json()["id"]


def search(client: TestClient, base: str, query: str, **filters):
    response = client.get(f"{base}/search", params={"q": query, **filters})
    response.raise_for_status()
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def highlighted(hit: dict) -> list[str]:
    return [hit["quote"][start:end] for start, end in hit["match_offsets"]]


def test_search_ranks_exact_pdf_page_first_and_preserves_highlight_offsets(client: TestClient) -> None:
    base = workspace(client)
    text_doc = upload(client, base, "a.txt", b"Falcon flies. Harbor is a port. Falcon and Harbor are different.")
    pdf = build_pdf(["Overview."] * 63 + ["Evidence:\nFalcon uses\nHarbor."] + ["Overview."] * 6)
    pdf_doc = upload(client, base, "z.pdf", pdf, "application/pdf")
    client.post(f"{base}/analyze").raise_for_status()

    first = search(client, base, "falcon uses harbor", limit=1)
    assert first["total"] == 2 and first["next_offset"] == 1
    hit = first["results"][0]
    assert (hit["document_id"], hit["page_number"]) == (pdf_doc, 64)
    assert highlighted(hit) == ["Falcon uses\nHarbor"]
    assert hit["concept_ids"]
    path = f"{base}/documents/{pdf_doc}/passages/{hit['passage_id']}"
    text = client.get(path).json()["text"]
    assert text[hit["quote_start"]:hit["quote_start"] + len(hit["quote"])] == hit["quote"]
    assert search(client, base, "falcon uses harbor", limit=1, offset=1)["results"][0]["document_id"] == text_doc
    assert client.get(f"{workspace(client)}/search", params={"q": "falcon", "document_id": pdf_doc}).json()["total"] == 0


def test_search_supported_formats_duplicate_filenames_and_unicode(client: TestClient) -> None:
    base = workspace(client)
    exact = upload(client, base, "notes.txt", "Preface 🌿. C++ powers Cafe\u0301 Search.".encode())
    other = upload(client, base, "notes.txt", b"C++ helps another tool.")
    upload(client, base, "stack.md", b"# Search tools\nC++ powers a parser.", "text/markdown")
    upload(client, base, "stack.csv", b"source,predicate,target\nC++,powers,code", "text/csv")
    word_doc = WordDocument()
    word_doc.add_paragraph("C++ powers a worker.")
    content = BytesIO()
    word_doc.save(content)
    upload(client, base, "stack.docx", content.getvalue(),
           "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert search(client, base, "c++")["total"] == 5
    hits = search(client, base, "C++, powers café search", document_id=[exact, other])["results"]
    assert {hit["document_id"] for hit in hits} == {exact, other}
    assert highlighted(hits[0]) == ["C++ powers Cafe\u0301 Search"]
    assert hits[0]["original_filename"] == hits[1]["original_filename"] == "notes.txt"
    assert search(client, base, "c", document_id=exact)["total"] == 0
    assert search(client, base, "…")["results"] == []


def test_search_uses_newly_approved_aliases_and_returns_graph_concepts(client: TestClient) -> None:
    base = workspace(client)
    canonical = upload(client, base, "canonical.txt", b"Harbor powers Falcon.")
    upload(client, base, "alias.txt", b"Harbour supports Cedar.")
    concepts = {item["name"]: item["id"] for item in client.post(f"{base}/analyze").json()["concepts"]}
    assert search(client, base, "harbour", document_id=canonical)["total"] == 0
    client.post(f"{base}/concepts/merge", json={
        "source_concept_id": concepts["harbour"], "target_concept_id": concepts["harbor"],
    }).raise_for_status()
    hit = search(client, base, "harbour powers", document_id=canonical)["results"][0]
    assert highlighted(hit) == ["Harbor powers"]
    assert concepts["harbor"] in hit["concept_ids"]


def test_legacy_pdf_is_indexed_once_and_search_cannot_read_expired_workspace(client: TestClient) -> None:
    base = workspace(client)
    workspace_id = UUID(base.rsplit("/", 1)[1])
    doc = UUID(upload(client, base, "legacy.pdf", build_pdf(["Preface.", "Falcon uses Harbor."]), "application/pdf"))
    database_session = contextmanager(client.app.dependency_overrides[get_session])
    with database_session() as session:
        session.execute(delete(DocumentPassage).where(DocumentPassage.document_id == doc))
        session.execute(update(Document).where(Document.id == doc).values(page_count=None, search_indexed=False))
        session.commit()

    first = search(client, base, "falcon uses harbor")["results"][0]
    assert first["page_number"] == 2
    assert search(client, base, "falcon uses harbor")["results"][0]["chunk_id"] == first["chunk_id"]
    with database_session() as session:
        session.execute(update(Workspace).where(Workspace.id == workspace_id).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        ))
        session.commit()
    assert client.get(f"{base}/search", params={"q": "falcon"}).status_code == 404


def test_search_deduplicates_chunk_overlap_and_removes_deleted_text(client: TestClient) -> None:
    base = workspace(client)
    doc = upload(client, base, "notes.txt", ("word " * 234 + "cobalt quartz " + "word " * 100).encode())
    assert search(client, base, "cobalt quartz")["total"] == 1
    assert client.delete(f"{base}/documents/{doc}").status_code == 204
    assert search(client, base, "cobalt quartz")["total"] == 0
    database_session = contextmanager(client.app.dependency_overrides[get_session])
    with database_session() as session:
        assert session.scalar(select(func.count()).select_from(SearchChunk)) == 0
        assert session.scalar(select(func.count()).select_from(SearchTerm)) == 0
