from uuid import uuid4

from fastapi.testclient import TestClient

from benchmarks.fixtures import build_pdf


def create_workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def upload(client: TestClient, workspace: str, text: str, *, pdf: bool = False) -> str:
    file = ("report.pdf", build_pdf(["Cover.", text]), "application/pdf") if pdf else ("report.txt", text.encode(), "text/plain")
    response = client.post(f"{workspace}/documents", files={"file": file})
    response.raise_for_status()
    return response.json()["id"]


def compare(client: TestClient, workspace: str, left: str, right: str, **filters):
    response = client.get(f"{workspace}/comparison/evidence", params={"document_id": [left, right], **filters})
    response.raise_for_status()
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def test_comparison_aligns_values_only_with_comparable_scope_and_units(client: TestClient) -> None:
    workspace = create_workspace(client)
    left = upload(client, workspace, (
        "Falcon latency was 12 ms in 2025 for the retail cohort.\n"
        "Falcon accuracy was 92% in 2024 for cohort Alpha.\n"
        "Falcon throughput was 80 requests/s.\n"
        "Falcon response time was 2 s in 2025."
    ), pdf=True)
    right = upload(client, workspace, (
        "Falcon latency was 18 milliseconds in 2025 for the retail cohort.\n"
        "Falcon accuracy was 85% in 2025 for cohort Beta.\n"
        "Falcon throughput was 100 requests/s.\n"
        "Falcon response time was 2100 ms in 2025."
    ), pdf=True)

    evidence = compare(client, workspace, left, right, q="Where do these papers disagree on evaluation?", predicate="reports")
    pairs = evidence["pairs"]
    assert [item["kind"] for item in pairs].count("difference") == 1
    assert [item["kind"] for item in pairs].count("related") == 3
    first = pairs[0]
    assert first["kind"] == "difference"
    assert "12 ms" in first["left"]["quote"] and "18 milliseconds" in first["right"]["quote"]
    for excerpt in (first["left"], first["right"]):
        assert excerpt["page_number"] == 2
        response = client.get(f"{workspace}/documents/{excerpt['document_id']}/passages/{excerpt['passage_id']}")
        text = response.json()["text"]
        assert text[excerpt["passage_start"]:excerpt["passage_end"]] == excerpt["quote"]


def test_comparison_preserves_hedges_polarity_and_relationship_direction(client: TestClient) -> None:
    workspace = create_workspace(client)
    left = upload(client, workspace, "Falcon uses Harbor in production. Falcon powers Quartz. Harbor uses Falcon.")
    right = upload(client, workspace, "Falcon may use Harbor in production. Falcon does not use Harbor in production. "
                   "Falcon powers Quartz. Harbor uses Falcon.")
    analysis = client.post(f"{workspace}/analyze")
    analysis.raise_for_status()
    uses = next(item for item in analysis.json()["relationships"] if
                (item["source_name"], item["relationship_type"], item["target_name"]) == ("falcon", "uses", "harbor"))
    pairs = compare(client, workspace, left, right, relationship_id=uses["id"])["pairs"]
    assert [item["kind"] for item in pairs] == ["difference", "qualification"]
    assert "does not" in pairs[0]["right"]["quote"]
    assert "may" in pairs[1]["right"]["quote"]
    assert all("Harbor uses Falcon" not in item["left"]["quote"] for item in pairs)
    unfiltered = compare(client, workspace, left, right)["pairs"]
    assert any(item["kind"] == "agreement" and "Falcon powers Quartz" in item["right"]["quote"] for item in unfiltered)


def test_question_returns_unpaired_passages_and_enforces_workspace_boundaries(client: TestClient) -> None:
    workspace = create_workspace(client)
    left = upload(client, workspace, "Evaluation details appear in the appendix.")
    right = upload(client, workspace, "The benchmark appendix describes trial design.")
    reply = compare(client, workspace, left, right, q="Where do the papers describe evaluation?")
    assert reply["pairs"] == []
    assert [item["document_id"] for item in reply["documents"]] == [left, right]
    assert all(item["passages"] for item in reply["documents"])
    assert all(not item["passages"] for item in compare(client, workspace, left, right, q="quantum")["documents"])

    outside = upload(client, create_workspace(client), "Workspace-only appendix.")
    endpoint = f"{workspace}/comparison/evidence"
    assert client.get(endpoint, params={"document_id": [left, outside]}).status_code == 404
    assert client.get(endpoint, params={"document_id": [left, left]}).status_code == 422
    assert client.get(endpoint, params={"document_id": [left, right], "concept_id": str(uuid4())}).status_code == 404
    assert client.get(endpoint, params={"document_id": [left, right], "relationship_id": str(uuid4())}).status_code == 404


def test_comparison_aligns_approved_aliases_without_rewriting_source_text(client: TestClient) -> None:
    workspace = create_workspace(client)
    left = upload(client, workspace, "Harbor powers Falcon.")
    right = upload(client, workspace, "Harbour does not power Falcon.")
    response = client.post(f"{workspace}/analyze")
    response.raise_for_status()
    concepts = {item["name"]: item["id"] for item in response.json()["concepts"]}
    client.post(f"{workspace}/concepts/merge", json={
        "source_concept_id": concepts["harbour"], "target_concept_id": concepts["harbor"],
    }).raise_for_status()

    findings = compare(client, workspace, left, right, concept_id=concepts["harbor"])["pairs"]
    pair, = findings
    assert pair["kind"] == "difference"
    assert pair["left"]["quote"] == "Harbor powers Falcon."
    assert pair["right"]["quote"] == "Harbour does not power Falcon."


def test_upload_changes_include_only_new_document_contributions(client: TestClient) -> None:
    workspace = create_workspace(client)
    upload(client, workspace, "Falcon uses Harbor.")
    initial = client.post(f"{workspace}/analyze").json()
    existing = next(item for item in initial["relationships"] if item["relationship_type"] == "uses")
    new_doc = upload(client, workspace, "Falcon uses Harbor. Quartz powers Cedar.")
    response = client.post(f"{workspace}/analyze", params={"uploaded_document_id": new_doc})
    response.raise_for_status()
    analyzed = response.json()
    delta = analyzed["upload_changes"]
    assert delta["document_id"] == new_doc
    assert existing["id"] in delta["relationship_ids_with_new_evidence"]
    assert any(item["id"] in delta["new_relationship_ids"] and item["relationship_type"] == "powers"
               for item in analyzed["relationships"])
    labels = {item["id"]: item["name"] for item in analyzed["concepts"]}
    assert {labels[item] for item in delta["new_concept_ids"]} >= {"quartz", "cedar"}
    assert {labels[item] for item in delta["concept_ids_with_new_evidence"]} >= {"falcon", "harbor"}
    retried = client.post(f"{workspace}/analyze", params={"uploaded_document_id": new_doc}).json()["upload_changes"]
    assert all(not retried[key] for key in retried if key != "document_id")
    assert client.post(f"{workspace}/analyze", params={"uploaded_document_id": str(uuid4())}).status_code == 404
