"""Export versioned workspace records and restore them with fresh identifiers."""

from collections import defaultdict
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nodesh_api.config import get_settings
from nodesh_api.labels import GRAPH_LABEL_LIMIT, bounded_graph_label
from nodesh_api.models.concept import Concept, ConceptAlias, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.graph_edit import ConceptSensePassage, GraphEdit
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence
from nodesh_api.models.workspace import Workspace
from nodesh_api.schemas.portability import (
    ArchiveAlias, ArchiveConcept, ArchiveDocument, ArchiveDocumentConcept, ArchiveEdit,
    ArchiveEvidence, ArchivePassage, ArchivePreview, ArchiveRelationship, ArchiveSense, WorkspaceArchive,
)
from nodesh_api.services.concept_aggregates import refresh_concept_aggregates
from nodesh_api.services.documents import SOURCE_VERSION, document_pdf_bookmarks
from nodesh_api.services.relationship_aggregates import refresh_relationship_aggregates
from nodesh_api.services.workspaces import create_workspace


def archive_queries(workspace_id: UUID):
    documents = select(Document.id).where(Document.workspace_id == workspace_id)
    passages = select(DocumentPassage.id).where(DocumentPassage.document_id.in_(documents))
    relationships = select(ConceptRelationship.id).where(ConceptRelationship.workspace_id == workspace_id)
    return {
        "documents": (ArchiveDocument, select(Document).where(Document.id.in_(documents)).order_by(Document.created_at, Document.id)),
        "passages": (ArchivePassage, select(DocumentPassage).where(DocumentPassage.id.in_(passages))),
        "concepts": (ArchiveConcept, select(Concept).where(Concept.workspace_id == workspace_id)),
        "observations": (ArchiveDocumentConcept, select(DocumentConcept).where(DocumentConcept.document_id.in_(documents))),
        "aliases": (ArchiveAlias, select(ConceptAlias).where(ConceptAlias.workspace_id == workspace_id)),
        "relationships": (ArchiveRelationship, select(ConceptRelationship).where(ConceptRelationship.id.in_(relationships))),
        "evidence": (ArchiveEvidence, select(RelationshipEvidence).where(RelationshipEvidence.relationship_id.in_(relationships))),
        "senses": (ArchiveSense, select(ConceptSensePassage).where(ConceptSensePassage.passage_id.in_(passages))),
        "edits": (ArchiveEdit, select(GraphEdit).where(GraphEdit.workspace_id == workspace_id, GraphEdit.undone_at.is_(None))
                  .order_by(GraphEdit.graph_revision)),
    }


def preview_archive(session: Session, workspace: Workspace) -> ArchivePreview:
    queries = archive_queries(workspace.id)
    counts = {key: session.scalar(select(func.count()).select_from(queries[key][1].order_by(None).subquery()))
              for key in ("documents", "passages", "concepts", "relationships", "evidence", "edits")}
    counts["citations"] = counts.pop("evidence")
    return ArchivePreview(input_revision=workspace.input_revision, graph_revision=workspace.graph_revision, **counts)


def export_archive(session: Session, workspace: Workspace, uploads_directory: Path) -> WorkspaceArchive:
    records = {}
    for key, (schema, statement) in archive_queries(workspace.id).items():
        records[key] = []
        for row in session.scalars(statement):
            fields = {name: getattr(row, name) for name in schema.model_fields}
            # Older SQLite builds could store labels beyond the declared column width.
            for field in ("name", "normalized_name", "display_name", "normalized_alias"):
                if (value := fields.get(field)) is not None:
                    fields[field] = bounded_graph_label(value)
            if "aliases" in fields:
                fields["aliases"] = [bounded_graph_label(label) for label in fields["aliases"]]
            if key == "edits" and row.kind == "rename" and isinstance(previous := row.previous.get("value"), str):
                fields["previous"] = {**row.previous, "value": bounded_graph_label(previous)}
            record = schema.model_validate(fields)
            if isinstance(record, ArchiveDocument) and record.pdf_bookmarks is None:
                record.pdf_bookmarks = document_pdf_bookmarks(row, uploads_directory)
            records[key].append(record)
    archive = WorkspaceArchive(format="nodesh-workspace", version=2, concept_limit=workspace.concept_limit, **records)
    if not archive.needs_version_two():
        archive.version = 1
    return archive


def remap_ids(rows) -> dict[UUID, UUID]:
    mapped = {row.id: uuid4() for row in rows}
    if len(mapped) != len(rows):
        raise ValueError("Duplicate record identifiers")
    return mapped


def validate_offsets(start: int | None, end: int | None, text: str | None) -> None:
    if (start is not None or end is not None) and (
        text is None or start is None or end is None or not 0 <= start < end <= len(text)
    ):
        raise ValueError("Invalid source offsets")


def archived_location(row: ArchivePassage) -> dict | None:
    if row.location is not None:
        return {**row.location.model_dump(mode="json"), "original_available": False}
    if row.page_number is not None:
        return {"kind": "pdf", "original_available": False}
    return None


def restore_archive(session: Session, data: WorkspaceArchive) -> Workspace:
    settings = get_settings()
    if len(data.documents) > settings.max_workspace_documents or sum(
        doc.size_bytes for doc in data.documents
    ) > settings.max_workspace_storage_bytes:
        raise ValueError("The archive exceeds workspace storage limits")
    docs = remap_ids(data.documents)
    concepts = remap_ids(data.concepts)
    passages = remap_ids(data.passages)
    edges = remap_ids(data.relationships)
    passage_records = {item.id: item for item in data.passages}
    concept_records = {item.id: item for item in data.concepts}
    passage_sizes: dict[UUID, int] = defaultdict(int)
    for item in data.passages:
        passage_sizes[item.document_id] += len(item.text)
    if any(max(len(item.extracted_text), passage_sizes[item.id]) > settings.max_extracted_characters for item in data.documents):
        raise ValueError("The archive contains a document over the extracted text limit")
    for item in data.concepts:
        if item.sense_parent_id and (
            item.sense_parent_id == item.id or concept_records[item.sense_parent_id].sense_parent_id is not None
        ):
            raise ValueError("Invalid concept split")

    workspace = create_workspace(session)
    workspace.concept_limit = data.concept_limit
    for doc in data.documents:
        identifier = docs[doc.id]
        session.add(Document(**doc.model_dump(mode="json", exclude={"id"}), id=identifier,
                             workspace_id=workspace.id, storage_key=f"{workspace.id}/{identifier}.archive",
                             has_original=False, extracted_characters=len(doc.extracted_text), source_version=SOURCE_VERSION))
    for item in data.concepts:
        fields = item.model_dump(exclude={"id", "sense_parent_id"})
        session.add(Concept(**fields, id=concepts[item.id], workspace_id=workspace.id,
                            sense_parent_id=concepts[item.sense_parent_id] if item.sense_parent_id else None))
    session.flush()

    for item in data.passages:
        session.add(DocumentPassage(id=passages[item.id], document_id=docs[item.document_id],
                                    ordinal=item.ordinal, page_number=item.page_number, text=item.text,
                                    location=archived_location(item)))
    for item in data.relationships:
        if item.source_concept_id == item.target_concept_id:
            raise ValueError("A connection needs two concepts")
        fields = item.model_dump(exclude={"id", "source_concept_id", "target_concept_id"})
        session.add(ConceptRelationship(**fields, id=edges[item.id], workspace_id=workspace.id,
                                        source_concept_id=concepts[item.source_concept_id],
                                        target_concept_id=concepts[item.target_concept_id]))
    session.flush()

    for item in data.observations:
        session.add(DocumentConcept(**item.model_dump(exclude={"document_id", "concept_id"}),
                                    document_id=docs[item.document_id], concept_id=concepts[item.concept_id]))
    for item in data.aliases:
        session.add(ConceptAlias(workspace_id=workspace.id, normalized_alias=item.normalized_alias,
                                 concept_id=concepts[item.concept_id]))
    for item in data.evidence:
        source = passage_records[item.passage_id] if item.passage_id else None
        if source and source.document_id != item.document_id:
            raise ValueError("A citation refers to a different document")
        validate_offsets(item.passage_start, item.passage_end, source.text if source else None)
        fields = item.model_dump(exclude={"relationship_id", "document_id", "passage_id"})
        session.add(RelationshipEvidence(**fields, relationship_id=edges[item.relationship_id],
                                         document_id=docs[item.document_id],
                                         passage_id=passages[item.passage_id] if item.passage_id else None))
    for item in data.senses:
        if concept_records[item.sense_concept_id].sense_parent_id != item.source_concept_id or not item.spans:
            raise ValueError("Invalid mention assignment")
        for start, end in item.spans:
            validate_offsets(start, end, passage_records[item.passage_id].text)
        session.add(ConceptSensePassage(passage_id=passages[item.passage_id], source_concept_id=concepts[item.source_concept_id],
                                        sense_concept_id=concepts[item.sense_concept_id], spans=item.spans))
    for item in data.edits:
        targets = edges if item.kind in {"dismiss", "correct_relationship"} else concepts
        if item.kind == "split":
            child = UUID(str(item.previous["sense_id"]))
            if concept_records[child].sense_parent_id != item.target_id:
                raise ValueError("Invalid split edit history")
            previous = {"sense_id": str(concepts[child])}
        else:
            value = item.previous["value"]
            if item.kind in {"hide", "dismiss"}:
                if not isinstance(value, bool):
                    raise ValueError("Invalid visibility edit history")
            elif value is not None and (
                not isinstance(value, str) or len(value) > (32 if item.kind == "correct_relationship" else GRAPH_LABEL_LIMIT)
            ):
                raise ValueError("Invalid label edit history")
            previous = {"value": value}
        session.add(GraphEdit(workspace_id=workspace.id, graph_revision=item.graph_revision, kind=item.kind,
                              target_id=targets[item.target_id], label=item.label, previous=previous))
    workspace.input_revision = 1
    workspace.graph_revision = max((item.graph_revision for item in data.edits), default=0) + 1
    refresh_concept_aggregates(session, workspace.id)
    session.flush()
    refresh_relationship_aggregates(session, workspace.id)
    session.flush()
    return workspace
