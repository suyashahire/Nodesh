"""Refresh the concept totals shared by analysis, merges, and document deletion."""

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, ConceptAlias, DocumentConcept, utc_now
from nodesh_api.models.relationship import ConceptRelationship


def refresh_concept_aggregates(session: Session, workspace_id: UUID) -> None:
    session.flush()
    concepts = session.scalars(select(Concept).where(Concept.workspace_id == workspace_id)).all()
    totals = {
        row.concept_id: row
        for row in session.execute(
            select(
                DocumentConcept.concept_id,
                func.count().label("document_count"),
                func.sum(DocumentConcept.occurrence_count).label("occurrences"),
                func.max(DocumentConcept.tfidf_score).label("score"),
            )
            .join(Concept)
            .where(Concept.workspace_id == workspace_id)
            .group_by(DocumentConcept.concept_id)
        )
    }
    protected_ids = set(session.scalars(
        select(ConceptAlias.concept_id).where(ConceptAlias.workspace_id == workspace_id)
    ))
    protected_ids.update(concept.sense_parent_id for concept in concepts if concept.sense_parent_id is not None)
    for left, right in session.execute(select(ConceptRelationship.source_concept_id, ConceptRelationship.target_concept_id)
                                       .where(ConceptRelationship.workspace_id == workspace_id,
                                              or_(ConceptRelationship.dismissed.is_(True), ConceptRelationship.predicate_override.is_not(None)))):
        protected_ids.update((left, right))
    updated_at = utc_now()
    for concept in concepts:
        total = totals.get(concept.id)
        if total is not None:
            values = (total.document_count, total.occurrences, round(total.score, 3))
        elif concept.id in protected_ids or concept.sense_parent_id or concept.hidden or concept.display_name:
            values = (0, 0, 0.0)
        else:
            session.delete(concept)
            continue

        if values != (concept.document_count, concept.total_occurrences, concept.tfidf_score):
            concept.document_count, concept.total_occurrences, concept.tfidf_score = values
            concept.updated_at = updated_at
