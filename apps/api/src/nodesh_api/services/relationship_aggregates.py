"""Refresh relationship counts after source or graph changes."""

from uuid import UUID

from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence


def refresh_relationship_aggregates(session: Session, workspace_id: UUID) -> None:
    split_parents = set(session.scalars(select(Concept.sense_parent_id).where(
        Concept.workspace_id == workspace_id, Concept.sense_parent_id.is_not(None),
    )))
    counts = (
        select(RelationshipEvidence.relationship_id, func.count().label("documents"),
               func.sum(cast(RelationshipEvidence.source_occurrences, BigInteger)
                        * RelationshipEvidence.target_occurrences).label("strength"))
        .join(ConceptRelationship)
        .where(ConceptRelationship.workspace_id == workspace_id)
        .group_by(RelationshipEvidence.relationship_id)
        .subquery()
    )
    results = session.execute(
        select(ConceptRelationship, counts.c.documents, counts.c.strength)
        .outerjoin(counts, counts.c.relationship_id == ConceptRelationship.id)
        .where(ConceptRelationship.workspace_id == workspace_id)
    )
    for edge, documents, strength in results:
        edited = edge.predicate_override or edge.dismissed
        can_return_on_undo = bool(split_parents.intersection((edge.source_concept_id, edge.target_concept_id)))
        if not documents and not edited and not can_return_on_undo:
            session.delete(edge)
            continue
        edge.document_count = documents or 0
        edge.strength = float(strength or 0)
