from dataclasses import replace
from io import BytesIO
from pathlib import Path
import struct
import subprocess
import zlib

from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from benchmarks.fixtures import build_pdf
from nodesh_api.services import extraction, ocr, pdf_extraction
from nodesh_api.services.pdf_extraction import visual_reading_order


def workspace(client: TestClient) -> str:
    return f"/api/v1/workspaces/{client.post('/api/v1/workspaces').json()['id']}"


def upload(client: TestClient, base: str, filename: str, content: bytes, media_type: str) -> dict:
    response = client.post(f"{base}/documents", files={"file": (filename, content, media_type)})
    response.raise_for_status()
    return response.json()


def analyze(client: TestClient, base: str) -> dict:
    response = client.post(f"{base}/analyze")
    response.raise_for_status()
    return response.json()


def relationship_evidence(client: TestClient, base: str, graph: dict, predicate: str) -> dict:
    edge = next(edge for edge in graph["relationships"] if edge["relationship_type"] == predicate)
    item, = client.get(f"{base}/relationships/{edge['id']}/evidence").json()
    passage = client.get(f"{base}/documents/{item['document_id']}/passages/{item['passage_id']}")
    assert passage.headers["cache-control"] == "private, no-store"
    assert passage.json()["location"] == item["location"]
    return item


def test_text_search_and_relationships_point_to_the_original_paragraph(client: TestClient) -> None:
    base = workspace(client)
    document = upload(client, base, "Pasted text.txt", b"Overview.\n\nFalcon uses\nHarbor.\n\nNotes.", "text/plain")
    hit = client.get(f"{base}/search", params={"q": "falcon uses harbor"}).json()["results"][0]
    item = relationship_evidence(client, base, analyze(client, base), "uses")
    assert hit["passage_id"] == item["passage_id"]
    assert (item["location"]["paragraph"], item["location"]["line_start"], item["location"]["line_end"]) == (2, 3, 4)
    passage = client.get(f"{base}/documents/{document['id']}/passages/{hit['passage_id']}").json()
    assert passage["text"][item["passage_start"]:item["passage_end"]] == "Falcon uses\nHarbor."


def test_docx_cell_carries_heading_and_section_evidence(client: TestClient) -> None:
    base = workspace(client)
    word = DocxDocument()
    word.add_heading("Architecture", 1)
    word.add_heading("Data storage", 2)
    table = word.add_table(rows=1, cols=2)
    table.cell(0, 1).text = "Falcon uses Harbor."
    word.add_heading("Monitoring", 1)
    word.add_paragraph("Quartz powers Cedar.", style="List Bullet")
    stream = BytesIO()
    word.save(stream)
    document = upload(client, base, "report.docx", stream.getvalue(),
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    graph = analyze(client, base)
    item = relationship_evidence(client, base, graph, "uses")
    loc = item["location"]
    assert (loc["table"], loc["row"], loc["column"]) == (1, 1, 2)
    assert [section["title"] for section in loc["sections"]] == ["Architecture", "Data storage"]
    outline_url = f"{base}/documents/{document['id']}/outline"
    outline = client.get(outline_url).json()
    assert [section["title"] for section in outline] == ["Architecture", "Data storage", "Monitoring"]
    scope = client.get(f"{outline_url}/{outline[0]['id']}").json()
    labels = {node["id"]: node["label"] for node in graph["graph"]["nodes"]}
    assert {labels[identifier] for identifier in scope["concept_ids"]} >= {"falcon", "harbor"}
    assert "quartz" not in {labels[identifier] for identifier in scope["concept_ids"]}
    scoped_types = {edge["relationship_type"] for edge in graph["relationships"] if edge["id"] in scope["relationship_ids"]}
    assert "uses" in scoped_types and "powers" not in scoped_types
    assert relationship_evidence(client, base, graph, "powers")["location"]["list_item"]


def test_csv_keeps_logical_rows_original_fields_and_structured_edges(client: TestClient) -> None:
    base = workspace(client)
    raw = b'Source,Predicate,Target,Duration [ms],Note\nFalcon,uses,Harbor,12,"First line\nSecond line"\nQuartz,validates,Cedar,15,More\n'
    document = upload(client, base, "rows.csv", raw, "text/csv")
    graph = analyze(client, base)
    first = relationship_evidence(client, base, graph, "uses")["location"]
    second = relationship_evidence(client, base, graph, "validates")["location"]
    assert first["row"] == 2 and second["row"] == 3
    assert first["columns"][4]["text"] == "First line\nSecond line"
    assert first["columns"][3]["value"] == "12" and first["columns"][3]["unit"] == "ms"
    assert set(first["spans"][0]["columns"]) == {1, 2, 3}
    assert second["triple"] == {"source": "Quartz", "predicate": "validates", "target": "Cedar"}
    edge = next(edge for edge in graph["relationships"] if edge["relationship_type"] == "uses")
    preview = client.post(f"{base}/shares/preview", json={
        "citations": [{"relationship_id": edge["id"], "document_id": document["id"]}],
    })
    preview.raise_for_status()
    assert preview.json()["citations"][0]["locator"] == "row 2, Source / Predicate / Target"


def test_pdf_bookmarks_preserve_separate_page_identifiers(client: TestClient) -> None:
    base = workspace(client)
    writer = PdfWriter()
    for page in PdfReader(BytesIO(build_pdf(["Falcon uses Harbor.", "Quartz powers Cedar."]))).pages:
        writer.add_page(page)
    parent = writer.add_outline_item("Architecture", 0)
    writer.add_outline_item("Detail", 0, parent=parent)
    writer.add_outline_item("Setup", 0)
    writer.add_outline_item("Monitoring", 1)
    output = BytesIO()
    writer.write(output)
    document = upload(client, base, "guide.pdf", output.getvalue(), "application/pdf")
    item = relationship_evidence(client, base, analyze(client, base), "powers")
    assert item["page_number"] == 2
    assert item["location"]["sections"][0]["title"] == "Monitoring"
    outline = client.get(f"{base}/documents/{document['id']}/outline").json()
    assert [(section["title"], section["page_number"]) for section in outline] == [
        ("Architecture", 1), ("Detail", 1), ("Setup", 1), ("Monitoring", 2),
    ]
    assert outline[1]["path"] == ["Architecture", "Detail"]
    assert len({section["id"] for section in outline}) == 4
    detail = client.get(f"{base}/documents/{document['id']}/outline/{outline[1]['id']}")
    assert detail.json()["relationship_ids"]
    preview = client.get(f"{base}/archive/preview").json()
    archive = client.post(f"{base}/archive", json=preview)
    archive.raise_for_status()
    restored = client.post("/api/v1/workspace-import", json=archive.json())
    restored.raise_for_status()
    restored_base = f"/api/v1/workspaces/{restored.json()['id']}/documents"
    restored_document = client.get(restored_base).json()[0]
    restored_outline = client.get(f"{restored_base}/{restored_document['id']}/outline").json()
    assert [item["title"] for item in restored_outline] == [item["title"] for item in outline]


def png(width=320, height=180) -> bytes:
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff" * width) * height)) + chunk(b"IEND", b""))


def scanned_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_page(PdfReader(BytesIO(build_pdf(["Quartz powers Cedar."]))).pages[0])
    for _ in range(2):
        page = writer.add_blank_page(320, 180)
        image = DecodedStreamObject()
        image.set_data(b"\xff" * (320 * 180))
        image.update(DictionaryObject({
            NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(320), NameObject("/Height"): NumberObject(180),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8),
        }))
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/Scan"): writer._add_object(image)}),
        })
        stream = DecodedStreamObject()
        stream.set_data(b"q 320 0 0 180 0 0 cm /Scan Do Q")
        page.replace_contents(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_mixed_pdf_and_image_ocr_preserve_coordinates_and_coverage(client: TestClient, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(ocr, "which", lambda command: command)

    def run(_self, command, *, stdout):
        calls.append(command[0])
        if command[0] == "pdftoppm":
            assert command[2] == "2"
            Path(command[-1]).with_suffix(".png").write_bytes(png())
        else:
            for word, x in zip(("Falcon", "uses", "Harbor."), (20, 68, 116), strict=True):
                stdout.write(f"5\t1\t1\t1\t1\t1\t{x}\t30\t42\t16\t95\t{word}\n".encode())

    monkeypatch.setattr(ocr.LocalOCR, "_run", run)
    settings = replace(extraction.get_settings(), max_ocr_pages=1)
    monkeypatch.setattr(extraction, "get_settings", lambda: settings)
    base = workspace(client)
    pdf = upload(client, base, "mixed.pdf", scanned_pdf(), "application/pdf")
    assert pdf["page_count"] == 3 and pdf["pages_with_text"] == 2
    assert pdf["ocr_coverage"] == {"attempted": 1, "readable": 1, "skipped": 1, "timed_out": 0, "available": True}
    item = relationship_evidence(client, base, analyze(client, base), "uses")
    assert item["page_number"] == 2 and item["location"]["method"] == "ocr"
    assert item["location"]["regions"][0]["bounds"][0] == 20 / 320
    assert calls == ["pdftoppm", "tesseract"]

    image_workspace = workspace(client)
    image = upload(client, image_workspace, "notes.png", png(), "image/png")
    assert image["pages_with_text"] == 1
    image_item = relationship_evidence(client, image_workspace, analyze(client, image_workspace), "uses")
    assert image_item["page_number"] is None and image_item["location"]["kind"] == "image"
    source = client.get(f"{image_workspace}/documents/{image['id']}/source")
    assert source.content == png() and source.headers["content-type"] == "image/png"


def test_ocr_timeout_and_image_size_report_useful_results(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(ocr, "which", lambda command: command)

    def timeout(_self, command, *, stdout):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(ocr.LocalOCR, "_run", timeout)
    base = workspace(client)
    document = upload(client, base, "notes.png", png(), "image/png")
    assert document["extraction_status"] == "unreadable"
    assert document["ocr_coverage"]["timed_out"] == 1
    large = bytearray(png())
    large[16:24] = struct.pack(">II", 12000, 12000)
    response = client.post(f"{base}/documents", files={"file": ("large.png", bytes(large), "image/png")})
    assert response.status_code == 422 and "pixels" in response.json()["detail"]


def test_pdf_layout_groups_columns_and_retains_numeric_rows() -> None:
    columns = "\n".join(f"{left:<40}{right}" for left, right in (
        ("One left paragraph", "One right paragraph"), ("Two left paragraph", "Two right paragraph"),
        ("Three left paragraph", "Three right paragraph"),
    ))
    text = visual_reading_order(columns)
    assert text is not None and text.index("Three left") < text.index("One right")
    rows = "Name                    Rate\nFalcon                  100\nHarbor                  120\nCedar                   140"
    assert "Falcon | 100\n\nHarbor | 120" in (pdf_extraction.visual_reading_order(rows) or "")
