"""Resolve source sections and the workspace graph evidence within them."""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.schemas.document import OutlineEntry, SectionEvidence
from nodesh_api.services.concept_extraction import term_counts, unwrap_soft_newlines
from nodesh_api.services.documents import document_pdf_bookmarks
from nodesh_api.services.senses import load_sense_scope

OUTLINE_FORMATS = {
    "application/pdf", "text/markdown", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def document_outline(session: Session, document: Document, uploads_directory: Path) -> list[OutlineEntry]:
    if document.media_type not in OUTLINE_FORMATS:
        return []
    rows = session.execute(select(DocumentPassage.id, DocumentPassage.page_number, DocumentPassage.location)
                           .where(DocumentPassage.document_id == document.id).order_by(DocumentPassage.ordinal)).all()
    if (bookmarks := document_pdf_bookmarks(document, uploads_directory)) is not None:
        passage_ids = {page: passage_id for passage_id, page, _ in rows}
        return [OutlineEntry(**bookmark.sections[-1].model_dump(),
                             path=[section.title for section in bookmark.sections],
                             passage_id=passage_ids.get(bookmark.page_number),
                             page_number=bookmark.page_number)
                for bookmark in bookmarks]
    outline = {}
    for passage_id, page_number, location in rows:
        path: list[str] = []
        for section in (location or {}).get("sections", []):
            path.append(section["title"])
            if section["id"] not in outline:
                outline[section["id"]] = OutlineEntry(**section, path=path.copy(), passage_id=passage_id, page_number=page_number)
    return list(outline.values())


def section_evidence(session: Session, document: Document, section_id: str,
                     uploads_directory: Path) -> SectionEvidence | None:
    if document.media_type not in OUTLINE_FORMATS:
        return None
    statement = select(DocumentPassage).where(DocumentPassage.document_id == document.id)
    if (bookmarks := document_pdf_bookmarks(document, uploads_directory)) is None:
        passages = [passage for passage in session.scalars(statement)
                    if any(section["id"] == section_id for section in (passage.location or {}).get("sections", []))]
        if not passages:
            return None
    else:
        index = next((i for i, bookmark in enumerate(bookmarks) if bookmark.sections[-1].id == section_id), None)
        if index is None:
            return None
        bookmark = bookmarks[index]
        start = bookmark.page_number
        end = next((following.page_number for following in bookmarks[index + 1:]
                    if len(following.sections) <= len(bookmark.sections) and following.page_number >= start), None)
        statement = statement.where(DocumentPassage.page_number >= start)
        if end is not None:
            # Multiple bookmarks on one page share that page's evidence.
            statement = statement.where(DocumentPassage.page_number < max(start + 1, end))
        passages = session.scalars(statement).all()
        if not passages:
            return SectionEvidence(concept_ids=[], relationship_ids=[])

    concepts = session.execute(select(DocumentConcept.concept_id, Concept.normalized_name, DocumentConcept.aliases)
                               .join(Concept).where(DocumentConcept.document_id == document.id,
                                                   Concept.workspace_id == document.workspace_id, Concept.hidden.is_(False))).all()
    forms = {form for _, name, aliases in concepts for form in (name, *aliases)}
    width = min(12, max((len(form.split()) for form in forms), default=1))
    senses = load_sense_scope(session, document.workspace_id)
    identifiers = set()
    for passage in passages:
        present = term_counts(unwrap_soft_newlines(passage.text), width)
        identifiers.update(concept_id for concept_id, name, aliases in concepts
                           if senses.allows(concept_id, passage.id) and any(form in present for form in (name, *aliases)))
    edges = session.execute(
        select(ConceptRelationship.id, ConceptRelationship.source_concept_id, ConceptRelationship.target_concept_id)
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == ConceptRelationship.id)
        .where(ConceptRelationship.workspace_id == document.workspace_id, RelationshipEvidence.document_id == document.id,
               RelationshipEvidence.passage_id.in_([passage.id for passage in passages]), visible_relationship())
    ).all()
    identifiers.update(endpoint for _, source, target in edges for endpoint in (source, target))
    return SectionEvidence(concept_ids=sorted(identifiers), relationship_ids=sorted({edge_id for edge_id, *_ in edges}))
