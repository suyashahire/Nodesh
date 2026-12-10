"""Publish graph snapshots containing only explicitly selected source excerpts."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.orm import Session, joinedload

from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.models.snapshot import GraphSnapshot
from nodesh_api.models.workspace import Workspace
from nodesh_api.schemas.portability import SnapshotCitation, SnapshotPayload, SnapshotSelection
from nodesh_api.services.graph import build_workspace_graph
from nodesh_api.services.relationships import resolve_evidence_quote
from nodesh_api.services.workspaces import SESSION_LEASE, workspace_is_active


def source_locator(passage: DocumentPassage | None, evidence: RelationshipEvidence) -> str:
    if passage is None:
        return ""
    location = passage.location or {}
    parts = []
    if passage.page_number is not None:
        parts.append(f"page {passage.page_number}")
    sections = [section["title"] for section in location.get("sections", ())]
    if sections:
        parts.append(" › ".join(sections))
    for key in ("paragraph", "table", "row", "column"):
        if location.get(key) is not None:
            parts.append(f"{key} {location[key]}")
    if location.get("kind") == "csv_row" and evidence.passage_start is not None and evidence.passage_end is not None:
        selected_columns = {column for span in location.get("spans", ())
                            if span["start"] < evidence.passage_end and span["end"] > evidence.passage_start
                            for column in span["columns"]}
        labels = [cell.get("header") or f"column {cell['column']}" for cell in location.get("columns", ())
                  if cell["column"] in selected_columns]
        if labels:
            parts.append(" / ".join(labels))
    if location.get("method") == "ocr":
        parts.append("OCR")
    return ", ".join(parts)


def snapshot_payload(session: Session, workspace_id: UUID, selection: SnapshotSelection) -> SnapshotPayload:
    selected = list(dict.fromkeys((item.relationship_id, item.document_id) for item in selection.citations))
    citations = {}
    if selected:
        evidence = session.execute(
            select(RelationshipEvidence, ConceptRelationship, Document, DocumentPassage)
            .join(ConceptRelationship, ConceptRelationship.id == RelationshipEvidence.relationship_id)
            .join(Document, Document.id == RelationshipEvidence.document_id)
            .outerjoin(DocumentPassage, (DocumentPassage.id == RelationshipEvidence.passage_id)
                       & (DocumentPassage.document_id == Document.id))
            .where(ConceptRelationship.workspace_id == workspace_id, Document.workspace_id == workspace_id,
                   visible_relationship(),
                   tuple_(RelationshipEvidence.relationship_id, RelationshipEvidence.document_id).in_(selected))
            .options(joinedload(ConceptRelationship.source_concept), joinedload(ConceptRelationship.target_concept))
        )
        for item, relationship, document, passage in evidence:
            if quote := resolve_evidence_quote(relationship, item, document):
                citations[item.relationship_id, item.document_id] = SnapshotCitation(
                    relationship_id=item.relationship_id, filename=document.original_filename,
                    quote=quote, locator=source_locator(passage, item),
                )
    if len(citations) != len(selected):
        raise ValueError("Some selected citations are no longer available")
    graph = build_workspace_graph(session, workspace_id)
    edge_ids = {edge.id for edge in graph.edges}
    if any(edge_id not in edge_ids for edge_id, _ in selected):
        raise ValueError("The graph changed. Preview it again.")
    return SnapshotPayload(graph=graph, citations=[citations[key] for key in selected])


def payload_digest(payload: SnapshotPayload) -> str:
    return sha256(payload.model_dump_json().encode("utf-8")).hexdigest()


def publish_snapshot(session: Session, workspace_id: UUID, payload: SnapshotPayload) -> GraphSnapshot:
    now = datetime.now(timezone.utc)
    session.execute(delete(GraphSnapshot).where(GraphSnapshot.workspace_id == workspace_id, GraphSnapshot.expires_at <= now))
    count = session.scalar(select(func.count()).select_from(GraphSnapshot).where(GraphSnapshot.workspace_id == workspace_id))
    if count >= 10:
        raise ValueError("Revoke an existing link before creating another")
    snapshot = GraphSnapshot(workspace_id=workspace_id, expires_at=now + SESSION_LEASE, payload=payload.model_dump(mode="json"))
    session.add(snapshot)
    session.flush()
    return snapshot


def read_snapshot(session: Session, identifier: UUID) -> GraphSnapshot | None:
    now = datetime.now(timezone.utc)
    return session.scalar(select(GraphSnapshot).join(Workspace).where(
        GraphSnapshot.id == identifier, GraphSnapshot.expires_at > now, workspace_is_active(now),
    ))
