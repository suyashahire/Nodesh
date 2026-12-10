"""Document ingestion and lookup domain services."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import DocumentConcept
from nodesh_api.models.document import Document, DocumentCleanup, DocumentPassage
from nodesh_api.models.graph_edit import ConceptSensePassage
from nodesh_api.models.relationship import RelationshipEvidence
from nodesh_api.schemas.source import PdfBookmark
from nodesh_api.services.concept_aggregates import refresh_concept_aggregates
from nodesh_api.services.extraction import CsvHeaderMode, ParsedDocument, TextExtractionError, extract_document
from nodesh_api.services.pdf_extraction import read_pdf_bookmarks
from nodesh_api.services.relationship_aggregates import refresh_relationship_aggregates
from nodesh_api.services.search import PreparedSearchIndex, replace_search_index
from nodesh_api.services.workspaces import advance_workspace_revision
from nodesh_api.storage import StoredUpload, document_storage_path

SOURCE_VERSION = 1


@dataclass(frozen=True)
class AnalysisSource:
    document: Document
    passages: list[DocumentPassage]
    parsed: ParsedDocument | None = None

    @property
    def text(self) -> str:
        return self.parsed.text if self.parsed is not None else self.document.extracted_text

    @property
    def content_revision(self) -> int:
        return self.document.content_revision + int(self.parsed is not None)


def load_analysis_sources(session: Session, workspace_id: UUID) -> list[AnalysisSource]:
    documents = session.scalars(select(Document).where(Document.workspace_id == workspace_id)
                                .order_by(Document.created_at, Document.id)).all()
    passages = passages_by_document(session, workspace_id)
    return [AnalysisSource(document, passages.get(document.id, [])) for document in documents]


def create_document(
    session: Session, *, workspace_id: UUID, upload: StoredUpload, parsed: ParsedDocument,
    request_id: UUID | None = None, fingerprint: str | None = None, csv_header_mode: CsvHeaderMode | None = None,
) -> Document:
    document = Document(
        workspace_id=workspace_id,
        original_filename=upload.original_filename,
        media_type=upload.media_type,
        storage_key=upload.storage_key,
        size_bytes=upload.size_bytes,
        upload_request_id=request_id,
        upload_fingerprint=fingerprint,
        csv_header_mode=csv_header_mode,
    )
    session.add(document)
    session.flush()
    store_document_extraction(session, document, parsed)
    return document


def make_document_passages(document_id: UUID, parsed: ParsedDocument) -> list[DocumentPassage]:
    return [
        DocumentPassage(id=uuid4(), document_id=document_id, ordinal=passage.page_number or index,
                        page_number=passage.page_number, text=passage.text,
                        location=passage.location.model_dump(exclude_defaults=True))
        for index, passage in enumerate(parsed.passages, 1)
    ]


def store_document_extraction(
    session: Session, document: Document, parsed: ParsedDocument, *,
    passages: list[DocumentPassage] | None = None, search_index: PreparedSearchIndex | None = None,
    advance_revision: bool = True,
) -> None:
    document.extracted_text = parsed.text
    document.extracted_characters = len(parsed.text)
    document.page_count = parsed.page_count
    document.pages_processed = parsed.pages_processed
    document.pages_with_text = len(parsed.passages) if parsed.page_count is not None else None
    document.extraction_truncated = parsed.truncated
    document.ocr_coverage = parsed.ocr_coverage.model_dump() if parsed.ocr_coverage is not None else None
    document.pdf_bookmarks = (
        [bookmark.model_dump() for bookmark in parsed.pdf_bookmarks] if parsed.pdf_bookmarks is not None else None
    )
    document.extraction_status = "unreadable" if not parsed.text.strip() and parsed.page_count is not None else "completed"
    document.source_version = SOURCE_VERSION
    document.content_revision += 1
    if passages is None:
        passages = make_document_passages(document.id, parsed)
    session.execute(delete(DocumentPassage).where(DocumentPassage.document_id == document.id))
    session.add_all(passages)
    session.flush()
    replace_search_index(session, document, passages, prepared=search_index)
    if advance_revision:
        advance_workspace_revision(session, document.workspace_id, input_changed=True)


def document_source_path(document: Document, uploads_directory: Path) -> Path | None:
    if not document.has_original:
        return None
    try:
        path = document_storage_path(uploads_directory, document.workspace_id, document.storage_key)
    except ValueError:
        return None
    return path if path.is_file() else None


def document_pdf_bookmarks(document: Document, uploads_directory: Path) -> list[PdfBookmark] | None:
    if document.media_type != "application/pdf":
        return None
    if document.pdf_bookmarks is not None:
        return [PdfBookmark.model_validate(bookmark) for bookmark in document.pdf_bookmarks]
    path = document_source_path(document, uploads_directory)
    return read_pdf_bookmarks(path) if path is not None else None


def parse_legacy_source(document: Document, uploads_directory: Path) -> ParsedDocument | None:
    missing_pdf_pages = document.media_type == "application/pdf" and document.page_count is None
    if document.source_version >= SOURCE_VERSION and not missing_pdf_pages:
        return None
    path = document_source_path(document, uploads_directory)
    if path is None:
        return None
    try:
        return extract_document(path, document.media_type, csv_header_mode=document.csv_header_mode or "auto")
    except TextExtractionError:
        return None


def backfill_pdf_passages(
    session: Session, workspace_id: UUID, uploads_directory: Path, document_ids: list[UUID] | None = None,
) -> None:
    statement = select(Document).where(
        Document.workspace_id == workspace_id,
        Document.media_type == "application/pdf",
        Document.page_count.is_(None),
    )
    if document_ids is not None:
        statement = statement.where(Document.id.in_(document_ids))
    documents = session.scalars(statement).all()
    for document in documents:
        if (parsed := parse_legacy_source(document, uploads_directory)) is not None:
            store_document_extraction(session, document, parsed)


def backfill_source_locations(session: Session, workspace_id: UUID, uploads_directory: Path) -> None:
    assigned = select(DocumentPassage.document_id).join(ConceptSensePassage, ConceptSensePassage.passage_id == DocumentPassage.id)
    documents = session.scalars(select(Document).where(Document.workspace_id == workspace_id, Document.id.not_in(assigned))).all()
    for document in documents:
        if (parsed := parse_legacy_source(document, uploads_directory)) is not None:
            store_document_extraction(session, document, parsed)


def passages_by_document(
    session: Session, workspace_id: UUID, document_ids: list[UUID] | None = None,
) -> dict[UUID, list[DocumentPassage]]:
    grouped: dict[UUID, list[DocumentPassage]] = defaultdict(list)
    query = select(DocumentPassage).join(Document).where(Document.workspace_id == workspace_id)
    if document_ids is not None:
        query = query.where(DocumentPassage.document_id.in_(document_ids))
    for passage in session.scalars(query.order_by(DocumentPassage.document_id, DocumentPassage.ordinal)):
        grouped[passage.document_id].append(passage)
    return grouped


def find_excerpt_offsets(source_text: str, excerpt: str) -> tuple[int | None, int | None]:
    """Match a bounded quote while retaining the original text offsets."""
    quote = " ".join(excerpt.split())[:260]
    if not quote:
        return None, None
    pattern = r"\s+".join(re.escape(word) for word in quote.split())
    if quote[0].isalnum():
        pattern = r"(?<!\w)" + pattern
    found = re.search(pattern, source_text)
    return found.span() if found else (None, None)


def list_documents(session: Session, workspace_id: UUID) -> list[Document]:
    return list(
        session.scalars(
            select(Document)
            .where(Document.workspace_id == workspace_id)
            .order_by(Document.created_at.desc())
        )
    )


def get_document(session: Session, workspace_id: UUID, document_id: UUID) -> Document | None:
    return session.scalar(
        select(Document).where(
            Document.workspace_id == workspace_id, Document.id == document_id
        )
    )


def delete_document(session: Session, workspace_id: UUID, document_id: UUID) -> Document | None:
    """Delete graph and document records and queue file cleanup in the same transaction."""
    document = get_document(session, workspace_id, document_id)
    if document is None:
        return None
    if document.has_original:
        session.add(DocumentCleanup(storage_key=document.storage_key, workspace_id=workspace_id))

    session.execute(delete(DocumentConcept).where(DocumentConcept.document_id == document_id))
    session.execute(delete(RelationshipEvidence).where(RelationshipEvidence.document_id == document_id))
    session.flush()

    session.delete(document)
    session.flush()

    refresh_concept_aggregates(session, workspace_id)
    session.flush()
    refresh_relationship_aggregates(session, workspace_id)

    advance_workspace_revision(session, workspace_id, input_changed=True, graph_changed=True)
    return document
