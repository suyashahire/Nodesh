from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import update

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.models.relationship import RelationshipEvidence
from nodesh_api.routers import portability


def new_workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def analyzed_sources(client: TestClient, base: str):
    documents = []
    for filename, pages in [
        ("Island.pdf", ["Island ecology.", "Java uses Quartz."]),
        ("Compiler.pdf", ["Language tooling.", "Java uses Quartz."]),
    ]:
        response = client.post(f"{base}/documents", files={"file": (filename, build_pdf(pages), "application/pdf")})
        response.raise_for_status()
        documents.append(response.json()["id"])
    response = client.post(f"{base}/analyze")
    response.raise_for_status()
    return documents, response.json()["graph"]


def apply(client: TestClient, base: str, action: dict):
    preview = client.post(f"{base}/graph/edits/preview", json=action)
    preview.raise_for_status()
    client.post(f"{base}/graph/edits", json={**preview.json(), "action": action}).raise_for_status()


def test_archive_reopens_after_workspace_deletion_and_remaps_edits_and_passages(client: TestClient):
    base = new_workspace(client)
    documents, graph = analyzed_sources(client, base)
    java = next(node["id"] for node in graph["nodes"] if node["label"] == "java")
    mentions = client.get(f"{base}/graph/edits/mentions", params={"concept_id": java}).json()["passages"]
    passage = next(item["passage_id"] for item in mentions if item["document_id"] == documents[1])
    apply(client, base, {"kind": "split", "target_id": java, "value": "Java language", "passage_ids": [passage]})
    apply(client, base, {"kind": "rename", "target_id": java, "value": "Java island"})
    preview = client.get(f"{base}/archive/preview")
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.json()["edits"] == 2
    archive = client.post(f"{base}/archive", json=preview.json())
    archive.raise_for_status()
    assert archive.headers["content-disposition"].endswith('nodesh-workspace.nodesh.json"')
    assert "storage_key" not in archive.text and "lease_id" not in archive.text
    assert client.delete(base).status_code == 204
    assert client.get(f"{base}/graph").status_code == 404

    opened = client.post("/api/v1/workspace-import", content=archive.content, headers={"content-type": "application/json"})
    assert opened.status_code == 201, opened.text
    fresh = f"/api/v1/workspaces/{opened.json()['id']}"
    assert fresh != base and opened.json()["expires_at"]
    result = client.get(f"{fresh}/graph").json()
    assert {"Java language", "Java island"} <= {node["label"] for node in result["nodes"]}
    assert java not in {node["id"] for node in result["nodes"]}
    restored_docs = client.get(f"{fresh}/documents").json()
    assert {doc["id"] for doc in restored_docs}.isdisjoint(documents)
    assert all(not doc["has_original"] for doc in restored_docs)
    source_doc = next(item for item in restored_docs if item["original_filename"] == "Compiler.pdf")
    assert client.get(f"{fresh}/documents/{source_doc['id']}/source").status_code == 404
    matches = client.get(f"{fresh}/search", params={"q": "Java language"}).json()["results"]
    match = next(item for item in matches if item["document_id"] == source_doc["id"])
    assert match["passage_id"] != passage
    source = client.get(f"{fresh}/documents/{source_doc['id']}/passages/{match['passage_id']}").json()
    assert source["page_number"] == 2 and "Java uses Quartz." in source["text"]
    assert source["location"]["original_available"] is False
    client.post(f"{fresh}/analyze").raise_for_status()
    for kind in ("rename", "split"):
        history = client.get(f"{fresh}/graph/edits").json()
        assert history["latest"]["kind"] == kind
        client.post(f"{fresh}/graph/edits/undo", json={**history, "edit_id": history["latest"]["id"]}).raise_for_status()
    labels = {node["label"] for node in client.get(f"{fresh}/graph").json()["nodes"]}
    assert "java" in labels and "Java language" not in labels


def test_archive_rejects_stale_preview_unrecognized_version_and_broken_references(client: TestClient):
    base = new_workspace(client)
    _, graph = analyzed_sources(client, base)
    preview = client.get(f"{base}/archive/preview").json()
    apply(client, base, {"kind": "rename", "target_id": graph["nodes"][0]["id"], "value": "A new label"})
    assert client.post(f"{base}/archive", json=preview).status_code == 409
    archive = client.post(f"{base}/archive", json=client.get(f"{base}/archive/preview").json()).json()

    assert client.post("/api/v1/workspace-import", json={**archive, "version": 3}).status_code == 422
    archive["evidence"][0]["document_id"] = str(uuid4())
    assert client.post("/api/v1/workspace-import", json=archive).status_code == 422


def test_archive_above_generic_body_limit_round_trips_and_enforces_its_own_limit(client: TestClient, monkeypatch):
    base = new_workspace(client)
    for index in range(3):
        client.post(f"{base}/documents", files={
            "file": (f"notes-{index}.txt", b"Falcon uses Harbor. " * 13_000, "text/plain"),
        }).raise_for_status()
    preview = client.get(f"{base}/archive/preview").json()
    archive = client.post(f"{base}/archive", json=preview)
    archive.raise_for_status()
    assert 1024**2 < len(archive.content) < portability.ARCHIVE_BYTES
    headers = {"content-type": portability.ARCHIVE_TYPE}
    restored = client.post("/api/v1/workspace-import", content=archive.content, headers=headers)
    assert restored.status_code == 201, restored.text
    assert len(client.get(f"/api/v1/workspaces/{restored.json()['id']}/documents").json()) == 3

    monkeypatch.setattr(portability, "ARCHIVE_BYTES", len(archive.content) - 1)
    for body in (archive.content, iter((archive.content[:1024], archive.content[1024:]))):
        rejected = client.post("/api/v1/workspace-import", content=body, headers=headers)
        assert rejected.status_code == 413
        assert rejected.json()["detail"] == portability.ARCHIVE_TOO_LARGE


def test_legacy_quote_shown_in_inspector_can_be_selected_in_share_preview(client: TestClient):
    base = new_workspace(client)
    documents, graph = analyzed_sources(client, base)
    edge = next(item for item in graph["edges"] if item["relationship_type"] == "uses")
    dependency = client.app.dependency_overrides[get_session]()
    try:
        session = next(dependency)
        session.execute(update(RelationshipEvidence).where(
            RelationshipEvidence.relationship_id == UUID(edge["id"]),
            RelationshipEvidence.document_id == UUID(documents[0]),
        ).values(snippet=None, passage_id=None, passage_start=None, passage_end=None))
        session.commit()
    finally:
        dependency.close()
    evidence = client.get(f"{base}/relationships/{edge['id']}/evidence").json()
    quote = next(item["snippet"] for item in evidence if item["document_id"] == documents[0])
    assert quote == "Java uses Quartz."
    selection = {"citations": [{"relationship_id": edge["id"], "document_id": documents[0]}]}
    preview = client.post(f"{base}/shares/preview", json=selection)
    preview.raise_for_status()
    assert preview.json()["citations"][0]["quote"] == quote
    published = client.post(f"{base}/shares", json={**selection, "digest": preview.json()["digest"]})
    published.raise_for_status()
    shared = client.post("/api/v1/shared/read", json={"id": published.json()["id"]})
    assert shared.json()["citations"] == preview.json()["citations"]


def test_shares_match_preview_hide_unselected_sources_and_expire_or_revoke(client: TestClient):
    base = new_workspace(client)
    documents, graph = analyzed_sources(client, base)
    edge = next(edge for edge in graph["edges"] if edge["relationship_type"] == "uses")
    citations = [{"relationship_id": edge["id"], "document_id": documents[0]}]

    def preview():
        response = client.post(f"{base}/shares/preview", json={"citations": citations})
        response.raise_for_status()
        return response.json()

    def publish(checked):
        return client.post(f"{base}/shares", json={"citations": citations, "digest": checked["digest"]})

    stale = preview()
    apply(client, base, {"kind": "rename", "target_id": edge["source"], "value": "Java platform"})
    assert publish(stale).status_code == 409
    checked = preview()
    response = publish(checked)
    response.raise_for_status()
    identifier = response.json()["id"]
    public = client.post("/api/v1/shared/read", json={"id": identifier})
    assert public.headers["cache-control"] == "private, no-store"
    assert {key: public.json()[key] for key in ("graph", "citations")} == {key: checked[key] for key in ("graph", "citations")}
    assert public.json()["expires_at"].endswith("Z")
    assert public.json()["citations"] == [{
        "relationship_id": edge["id"], "filename": "Island.pdf", "quote": "Java uses Quartz.", "locator": "page 2",
    }]
    assert "Compiler.pdf" not in public.text and all(item not in public.text for item in documents)
    apply(client, base, {"kind": "hide", "target_id": edge["source"]})
    assert client.post("/api/v1/shared/read", json={"id": identifier}).json() == public.json()
    assert client.delete(f"{new_workspace(client)}/shares/{identifier}").status_code == 404
    assert client.delete(f"{base}/shares/{identifier}").status_code == 204
    assert client.post("/api/v1/shared/read", json={"id": identifier}).status_code == 404

    citations.clear()
    another = publish(preview()).json()["id"]
    assert client.delete(base).status_code == 204
    assert client.post("/api/v1/shared/read", json={"id": another}).status_code == 404
