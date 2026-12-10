from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.fixtures import build_pdf
from nodesh_api.database import get_session
from nodesh_api.services.analysis_queue import claim_next_run
from nodesh_api.services.background_analysis import execute_analysis


def workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def upload(client: TestClient, base: str, name: str, *pages: str) -> str:
    response = client.post(f"{base}/documents", files={"file": (name, build_pdf(pages), "application/pdf")})
    response.raise_for_status()
    return response.json()["id"]


def edit(client: TestClient, base: str, kind: str, target: str, **fields):
    action = {"kind": kind, "target_id": target, **fields}
    preview = client.post(f"{base}/graph/edits/preview", json=action)
    preview.raise_for_status()
    result = client.post(f"{base}/graph/edits", json={**preview.json(), "action": action})
    result.raise_for_status()
    return preview.json(), result.json()


def undo(client: TestClient, base: str):
    history = client.get(f"{base}/graph/edits").json()
    response = client.post(f"{base}/graph/edits/undo", json={**history, "edit_id": history["latest"]["id"]})
    response.raise_for_status()
    return response.json()


def analyze_in_background(client: TestClient, base: str, uploads: Path, document_id: str):
    run = client.post(f"{base}/analyze/runs", params={"uploaded_document_id": document_id}).json()
    factory = contextmanager(client.app.dependency_overrides[get_session])
    with factory() as session:
        claim = claim_next_run(session)
    assert claim is not None
    execute_analysis(claim, factory, uploads)
    assert client.get(f"{base}/analyze/runs/{run['id']}").json()["status"] == "succeeded"


def test_graph_labels_hide_and_undo_survive_new_uploads_and_background_analysis(client: TestClient, tmp_path: Path):
    base = workspace(client)
    first_id = upload(client, base, "first.pdf", "Falcon uses Harbor.")
    initial = client.post(f"{base}/analyze").json()
    falcon = next(concept["id"] for concept in initial["concepts"] if concept["name"] == "falcon")
    _, renamed = edit(client, base, "rename", falcon, value="Flight engine")
    edge = next(edge for edge in initial["graph"]["edges"] if edge["relationship_type"] == "uses")
    _, corrected = edit(client, base, "correct_relationship", edge["id"], value="runs on")
    assert corrected["graph_revision"] > renamed["graph_revision"]
    original = client.get(f"{base}/relationships/{edge['id']}/evidence").json()

    document_id = upload(client, base, "second.pdf", "Falcon uses Harbor.")
    analyze_in_background(client, base, tmp_path / "uploads", document_id)
    graph = client.get(f"{base}/graph").json()
    assert any(node["id"] == falcon and node["label"] == "Flight engine" for node in graph["nodes"])
    assert any(item["id"] == edge["id"] and item["relationship_type"] == "runs_on" for item in graph["edges"])
    evidence = client.get(f"{base}/relationships/{edge['id']}/evidence").json()
    assert len(evidence) == 2 and original[0] in evidence
    renamed_hits = client.get(f"{base}/search", params={"q": "Flight engine"}).json()["results"]
    assert len(renamed_hits) == 2 and all(falcon in hit["concept_ids"] for hit in renamed_hits)
    comparison = client.get(f"{base}/comparison/evidence", params={
        "document_id": [first_id, document_id], "relationship_id": edge["id"],
        "predicate": "runs_on", "q": "What do these reports say about Flight engine?",
    })
    comparison.raise_for_status()
    assert comparison.json()["pairs"][0]["left"]["quote"] == "Falcon uses Harbor."

    edit(client, base, "dismiss", edge["id"])
    assert client.get(f"{base}/relationships/{edge['id']}/evidence").status_code == 404
    edit(client, base, "hide", falcon)
    client.post(f"{base}/analyze").raise_for_status()
    hidden = client.get(f"{base}/graph").json()
    assert all(node["id"] != falcon for node in hidden["nodes"])
    assert all(falcon not in (item["source"], item["target"]) for item in hidden["edges"])
    assert client.get(f"{base}/concepts/{falcon}/dossier").status_code == 404
    matches = client.get(f"{base}/search", params={"q": "Falcon"}).json()["results"]
    assert matches and all(falcon not in hit["concept_ids"] for hit in matches)

    assert undo(client, base)["latest"]["kind"] == "dismiss"
    assert undo(client, base)["latest"]["kind"] == "correct_relationship"
    assert client.get(f"{base}/relationships/{edge['id']}/evidence").json() == evidence
    assert undo(client, base)["latest"]["kind"] == "rename"
    assert any(item["id"] == edge["id"] and item["relationship_type"] == "uses"
               for item in client.get(f"{base}/graph").json()["edges"])
    assert undo(client, base)["latest"] is None


def test_split_keeps_passage_identity_and_stops_false_overlap_and_claim_alignment(client: TestClient, tmp_path: Path):
    base = workspace(client)
    left = upload(client, base, "island.pdf", "Java uses Quartz.", "Island geography includes a harbor.")
    right = upload(client, base, "language.pdf", "Java uses Quartz.", "Compiler tooling runs on a virtual machine.")
    initial = client.post(f"{base}/analyze").json()
    java = next(concept["id"] for concept in initial["concepts"] if concept["name"] == "java")
    edge = next(edge for edge in initial["graph"]["edges"] if edge["source"] == java and edge["relationship_type"] == "uses")
    comparison_params = {"document_id": [left, right]}
    assert client.get(f"{base}/comparison/evidence", params=comparison_params).json()["pairs"]
    mentions = client.get(f"{base}/graph/edits/mentions", params={"concept_id": java}).json()["passages"]
    left_passage = next(passage["passage_id"] for passage in mentions if passage["document_id"] == left)
    right_passage = next(passage["passage_id"] for passage in mentions if passage["document_id"] == right)
    preview, _ = edit(client, base, "split", java, value="Java language", passage_ids=[right_passage])
    assert (preview["mention_count"], preview["document_count"]) == (1, 1)

    for run_analysis in (False, True):
        if run_analysis:
            analyze_in_background(client, base, tmp_path / "uploads", right)
        concepts = {concept["id"]: concept for concept in client.get(f"{base}/concepts").json()}
        sense = next(concept["id"] for concept in concepts.values() if concept["sense_parent_id"] == java)
        assert concepts[java]["source_document_ids"] == [left]
        assert concepts[sense]["source_document_ids"] == [right]
        for identifier, passage in ((java, left_passage), (sense, right_passage)):
            dossier = client.get(f"{base}/concepts/{identifier}/dossier").json()
            assert {item["passage_id"] for item in dossier["excerpts"]} == {passage}
        assert all(item["id"] not in {sense, java}
                   for item in client.get(f"{base}/documents/comparison").json()["shared_concepts"])
        assert client.get(f"{base}/comparison/evidence", params=comparison_params).json()["pairs"] == []
        focused = client.get(f"{base}/comparison/evidence", params={**comparison_params, "concept_id": sense}).json()
        assert focused["documents"][0]["passages"] == []
        assert {item["passage_id"] for item in focused["documents"][1]["passages"]} == {right_passage}
        matches = client.get(f"{base}/search", params={"q": "Java language"}).json()["results"]
        assert {hit["passage_id"] for hit in matches} == {right_passage}
        assert all(sense in hit["concept_ids"] and java not in hit["concept_ids"] for hit in matches)
        for identifier, passage_id in ((java, left_passage), (sense, right_passage)):
            resolved = next(item for item in client.get(f"{base}/graph").json()["edges"]
                            if item["source"] == identifier and item["relationship_type"] == "uses")
            evidence = client.get(f'{base}/relationships/{resolved["id"]}/evidence').json()
            assert {item["passage_id"] for item in evidence} == {passage_id}

    assert undo(client, base)["latest"] is None
    concepts = {concept["id"]: concept for concept in client.get(f"{base}/concepts").json()}
    assert sense not in concepts and set(concepts[java]["source_document_ids"]) == {left, right}
    evidence = client.get(f'{base}/relationships/{edge["id"]}/evidence').json()
    assert {item["passage_id"] for item in evidence} == {left_passage, right_passage}
    assert client.get(f"{base}/comparison/evidence", params=comparison_params).json()["pairs"]
    assert {item["passage_id"] for item in client.get(
        f"{base}/graph/edits/mentions", params={"concept_id": java},
    ).json()["passages"]} == {left_passage, right_passage}


def test_edit_previews_and_undo_cannot_overwrite_newer_revisions(client: TestClient):
    base = workspace(client)
    upload(client, base, "first.pdf", "Falcon uses Harbor.")
    initial = client.post(f"{base}/analyze").json()
    falcon = next(concept["id"] for concept in initial["concepts"] if concept["name"] == "falcon")
    action = {"kind": "rename", "target_id": falcon, "value": "Falcon system"}
    preview = client.post(f"{base}/graph/edits/preview", json=action).json()
    assert client.post(f"{workspace(client)}/graph/edits/preview", json=action).status_code == 404
    upload(client, base, "second.pdf", "Harbor supports Falcon.")
    assert client.post(f"{base}/graph/edits", json={**preview, "action": action}).status_code == 409

    queued = client.post(f"{base}/analyze/runs").json()
    _, renamed = edit(client, base, "rename", falcon, value="Falcon system")
    assert client.get(f"{base}/analyze/runs/{queued['id']}").json()["status"] == "superseded"
    replacement = client.get(f"{base}/analyze/runs/latest").json()
    assert replacement["status"] == "queued" and replacement["input_revision"] == renamed["input_revision"]
    edit(client, base, "hide", falcon)
    assert client.post(f"{base}/graph/edits/undo", json={
        **renamed, "edit_id": renamed["latest"]["id"],
    }).status_code == 409
