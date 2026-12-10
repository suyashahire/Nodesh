"""Measure the engine with disposable workspaces and labeled synthetic documents."""

import json
from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from docx import Document

from benchmarks.fixtures import build_pdf


@dataclass(frozen=True)
class Case:
    name: str
    filename: str
    media_type: str
    content: bytes
    expected_edge: tuple[str, str, str]
    expected_page: int | None = None
    expected_excerpt: str | None = None
    expected_pages_processed: int | None = None
    forbidden_edge: tuple[str, str, str] | None = None
    expected_alias: tuple[str, str] | None = None


def build_corpus() -> list[Case]:
    docx = Document()
    docx.add_heading("Infrastructure notes")
    docx.add_paragraph("Harbor powers Falcon.")
    docx_data = BytesIO()
    docx.save(docx_data)
    return [
        Case("long-pdf", "long.pdf", "application/pdf",
             build_pdf(["Overview of the handbook."] * 63 + ["Overview. Falcon uses\nHarbor."] + [""] * 6),
             ("falcon", "uses", "harbor"), expected_page=64,
             expected_excerpt="Falcon uses Harbor.", expected_pages_processed=70),
        Case("directed-text", "notes.txt", "text/plain", b"Falcon uses Harbor. Harbor powers Falcon.",
             ("harbor", "powers", "falcon")),
        Case("csv-edge", "edges.csv", "text/csv", b"source,predicate,target\nFalcon,uses,Harbor",
             ("falcon", "uses", "harbor")),
        Case("docx-paragraph", "guide.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             docx_data.getvalue(), ("harbor", "powers", "falcon")),
        Case("negated-text", "notes.txt", "text/plain", b"Falcon does not utilize Harbor.\n\nQuartz uses Topaz.",
             ("quartz", "uses", "topaz"), forbidden_edge=("falcon", "uses", "harbor")),
        Case("technical-terms", "stack.txt", "text/plain", b"C++ uses Node.js.",
             ("C++", "uses", "Node.js")),
        Case("defined-acronym", "notes.txt", "text/plain",
             b"Retrieval Augmented Generation (RAG) uses Harbor. RAG powers Falcon.",
             ("retrieval augmented generation", "powers", "falcon"),
             expected_alias=("retrieval augmented generation", "rag")),
    ]


def run() -> dict:
    with TemporaryDirectory(prefix="nodesh-benchmark-") as directory:
        root = Path(directory)
        os.environ["DATABASE_URL"] = f"sqlite:///{root / 'benchmark.db'}"
        os.environ["UPLOADS_DIR"] = str(root / "uploads")

        from alembic import command
        from alembic.config import Config
        from fastapi.testclient import TestClient
        from nodesh_api.database import engine
        from nodesh_api.main import app

        command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
        results = []
        with TestClient(app) as client:
            for case in build_corpus():
                workspace_id = client.post("/api/v1/workspaces").json()["id"]
                url = f"/api/v1/workspaces/{workspace_id}"
                started = perf_counter()
                uploaded = client.post(
                    f"{url}/documents", files={"file": (case.filename, case.content, case.media_type)}
                )
                uploaded.raise_for_status()
                upload_seconds = perf_counter() - started
                started = perf_counter()
                analyzed = client.post(f"{url}/analyze")
                analyzed.raise_for_status()
                analysis_seconds = perf_counter() - started
                graph = analyzed.json()
                edges = {
                    (r["source_name"], r["relationship_type"], r["target_name"]): r
                    for r in graph["relationships"]
                }
                edge = edges.get(case.expected_edge)
                located = None if case.expected_page is None else False
                highlight_matches = None if case.expected_excerpt is None else False
                if edge and case.expected_page is not None:
                    evidence = client.get(f"{url}/relationships/{edge['id']}/evidence")
                    evidence.raise_for_status()
                    item = next((e for e in evidence.json() if e.get("page_number") == case.expected_page), None)
                    located = item is not None
                    if item and case.expected_excerpt is not None and item["passage_id"]:
                        passage = client.get(f"{url}/documents/{item['document_id']}/passages/{item['passage_id']}")
                        passage.raise_for_status()
                        start, end = item["passage_start"], item["passage_end"]
                        if start is not None and end is not None:
                            excerpt = " ".join(passage.json()["text"][start:end].split())
                            highlight_matches = excerpt == item["snippet"] == case.expected_excerpt
                alias_found = None
                if case.expected_alias:
                    canonical_name, alias = case.expected_alias
                    alias_found = any(
                        concept["name"] == canonical_name and alias in concept.get("aliases", [])
                        for concept in graph["concepts"]
                    )
                pages_processed = uploaded.json().get("pages_processed")
                pages_match = None if case.expected_pages_processed is None else pages_processed == case.expected_pages_processed
                forbidden_found = case.forbidden_edge in edges if case.forbidden_edge else None
                search_found = None
                search_ms = None
                if case.expected_excerpt and case.expected_page:
                    started = perf_counter()
                    response = client.get(f"{url}/search", params={"q": case.expected_excerpt, "limit": 1})
                    response.raise_for_status()
                    search_ms = round((perf_counter() - started) * 1000)
                    hits = response.json()["results"]
                    if hits:
                        hit = hits[0]
                        start, end = hit["match_offsets"][0]
                        matched = " ".join(hit["quote"][start:end].split())
                        search_found = hit["page_number"] == case.expected_page and matched == case.expected_excerpt.rstrip(".")
                    else:
                        search_found = False
                passed = edge is not None and not forbidden_found and False not in (
                    located, highlight_matches, pages_match, alias_found, search_found,
                )
                results.append({
                    "case": case.name,
                    "passed": passed,
                    "expected_edge_found": edge is not None,
                    "expected_page_found": located,
                    "expected_highlight_found": highlight_matches,
                    "forbidden_edge_found": forbidden_found,
                    "expected_alias_found": alias_found,
                    "expected_search_found": search_found,
                    "pages_processed": pages_processed,
                    "concepts": len(graph["concepts"]),
                    "upload_ms": round(upload_seconds * 1000),
                    "analysis_ms": round(analysis_seconds * 1000),
                    "search_ms": search_ms,
                })
        engine.dispose()
        return {"passed": all(case["passed"] for case in results), "cases": results}


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)
