"""Deterministic suggestion-only alias detection and manual concept merging."""

from difflib import SequenceMatcher
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, ConceptAlias, DocumentConcept
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence
from nodesh_api.models.workspace import Workspace
from nodesh_api.schemas.concept import ConceptMergeResult, ConceptMergeSuggestion
from nodesh_api.services.analysis_queue import publish_edit_revision
from nodesh_api.services.concept_aggregates import refresh_concept_aggregates
from nodesh_api.services.graph import build_workspace_graph
from nodesh_api.services.relationship_aggregates import refresh_relationship_aggregates


def find_merge_suggestions(
    session: Session, workspace_id: UUID
) -> list[ConceptMergeSuggestion]:
    """Find potential concept aliases using deterministic string similarity rules."""
    concepts = list(
        session.scalars(
            select(Concept)
            .where(Concept.workspace_id == workspace_id, Concept.document_count > 0,
                   Concept.hidden.is_(False), Concept.sense_parent_id.is_(None))
            .order_by(Concept.name)
        )
    )

    suggestions: list[ConceptMergeSuggestion] = []
    seen_pairs: set[tuple[UUID, UUID]] = set()
    split_parents = set(session.scalars(select(Concept.sense_parent_id).where(
        Concept.workspace_id == workspace_id, Concept.sense_parent_id.is_not(None),
    )))
    edited_endpoints = {identifier for row in session.execute(
        select(ConceptRelationship.source_concept_id, ConceptRelationship.target_concept_id).where(
            ConceptRelationship.workspace_id == workspace_id,
            ConceptRelationship.dismissed.is_(True) | ConceptRelationship.predicate_override.is_not(None),
        )
    ) for identifier in row}
    concepts = [concept for concept in concepts if concept.id not in split_parents]

    for i in range(len(concepts)):
        for j in range(i + 1, len(concepts)):
            ca, cb = concepts[i], concepts[j]

            # Choose canonical target (more occurrences / documents) and alias source
            if (ca.total_occurrences, ca.document_count) >= (
                cb.total_occurrences,
                cb.document_count,
            ):
                target, source = ca, cb
            else:
                target, source = cb, ca

            if source.display_name or source.id in edited_endpoints:
                continue
            pair_key = (source.id, target.id)
            if pair_key in seen_pairs:
                continue

            sa = target.name.lower().strip()
            sb = source.name.lower().strip()

            score = 0.0
            reason = ""

            # Rule 1: Punctuation/hyphen/space variance
            norm_a = re.sub(r"[\s\-_]+", " ", sa)
            norm_b = re.sub(r"[\s\-_]+", " ", sb)
            if norm_a == norm_b:
                score = 0.98
                reason = "Punctuation/hyphen variant"

            tokens_a = set(re.split(r"[\s\-_]+", sa))
            tokens_b = set(re.split(r"[\s\-_]+", sb))

            # Rule 2: Plural / singular stem variant
            if not reason:
                stemmed_a = {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in tokens_a}
                stemmed_b = {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in tokens_b}
                if stemmed_a == stemmed_b:
                    score = 0.95
                    reason = "Plural/singular variant"

            # Rule 3: Sub-phrase / token containment
            if not reason:
                intersection = tokens_a & tokens_b
                union = tokens_a | tokens_b
                jaccard = len(intersection) / len(union) if union else 0.0
                if (tokens_a.issubset(tokens_b) or tokens_b.issubset(tokens_a)) and jaccard >= 0.50:
                    score = round(0.70 + 0.25 * jaccard, 2)
                    reason = f"Sub-phrase containment ({int(jaccard * 100)}%)"

            # Rule 4: String Edit Similarity (difflib)
            if not reason:
                ratio = SequenceMatcher(None, sa, sb).ratio()
                if ratio >= 0.80:
                    score = round(ratio, 2)
                    reason = f"Text similarity ({int(ratio * 100)}%)"

            if score >= 0.80 and reason:
                seen_pairs.add(pair_key)
                suggestions.append(
                    ConceptMergeSuggestion(
                        source_concept_id=source.id,
                        source_name=source.label,
                        target_concept_id=target.id,
                        target_name=target.label,
                        similarity=score,
                        reason=reason,
                    )
                )

    suggestions.sort(key=lambda s: (-s.similarity, s.target_name, s.source_name))
    return suggestions


def merge_concepts(
    session: Session,
    workspace_id: UUID,
    source_concept_id: UUID,
    target_concept_id: UUID,
) -> ConceptMergeResult:
    """Deterministically merge source concept into target concept."""
    if source_concept_id == target_concept_id:
        raise ValueError("Cannot merge a concept into itself")

    source_concept = session.get(Concept, source_concept_id)
    target_concept = session.get(Concept, target_concept_id)

    if source_concept is None or source_concept.workspace_id != workspace_id or not source_concept.document_count or source_concept.hidden:
        raise ValueError("Source concept not found in workspace")
    if target_concept is None or target_concept.workspace_id != workspace_id or not target_concept.document_count or target_concept.hidden:
        raise ValueError("Target concept not found in workspace")
    if source_concept.sense_parent_id or target_concept.sense_parent_id or session.scalar(
        select(Concept.id).where(Concept.workspace_id == workspace_id,
                                 Concept.sense_parent_id.in_((source_concept_id, target_concept_id))).limit(1)
    ):
        raise ValueError("Undo the split before merging these concepts")
    if source_concept.display_name or session.scalar(select(ConceptRelationship.id).where(
        ConceptRelationship.workspace_id == workspace_id,
        (ConceptRelationship.source_concept_id == source_concept_id)
        | (ConceptRelationship.target_concept_id == source_concept_id),
        ConceptRelationship.dismissed.is_(True) | ConceptRelationship.predicate_override.is_not(None),
    ).limit(1)):
        raise ValueError("This merge would remove an edited concept or relationship")

    source_occurrences = source_concept.total_occurrences
    for alias in session.scalars(
        select(ConceptAlias).where(
            ConceptAlias.workspace_id == workspace_id, ConceptAlias.concept_id == source_concept_id
        )
    ):
        alias.concept_id = target_concept_id
    session.add(ConceptAlias(
        workspace_id=workspace_id,
        normalized_alias=source_concept.normalized_name,
        concept_id=target_concept_id,
    ))

    # 1. Reassign DocumentConcept links
    source_doc_links = list(
        session.scalars(
            select(DocumentConcept).where(DocumentConcept.concept_id == source_concept_id)
        )
    )
    for s_link in source_doc_links:
        source_aliases = set(s_link.aliases) | {source_concept.normalized_name}
        t_link = session.get(DocumentConcept, (s_link.document_id, target_concept_id))
        if t_link is not None:
            t_link.occurrence_count += s_link.occurrence_count
            t_link.score = max(t_link.score, s_link.score)
            t_link.tfidf_score = max(t_link.tfidf_score, s_link.tfidf_score)
            t_link.aliases = sorted(set(t_link.aliases) | source_aliases)
            session.delete(s_link)
        else:
            new_link = DocumentConcept(
                document_id=s_link.document_id,
                concept_id=target_concept_id,
                occurrence_count=s_link.occurrence_count,
                score=s_link.score,
                tfidf_score=s_link.tfidf_score,
                aliases=sorted(source_aliases),
            )
            session.delete(s_link)
            session.flush()
            session.add(new_link)

    session.flush()

    # 2. Reassign ConceptRelationships
    rels = list(
        session.scalars(
            select(ConceptRelationship).where(
                ConceptRelationship.workspace_id == workspace_id,
                (ConceptRelationship.source_concept_id == source_concept_id)
                | (ConceptRelationship.target_concept_id == source_concept_id),
            )
        )
    )

    for rel in rels:
        partner_id = (
            rel.target_concept_id
            if rel.source_concept_id == source_concept_id
            else rel.source_concept_id
        )

        if partner_id == target_concept_id:
            session.delete(rel)
            continue

        if rel.source_concept_id == source_concept_id:
            new_src = target_concept_id
            new_tgt = rel.target_concept_id
        else:
            new_src = rel.source_concept_id
            new_tgt = target_concept_id

        reverse_counts = rel.relationship_type == "co_occurs_with" and new_src > new_tgt
        if reverse_counts:
            new_src, new_tgt = new_tgt, new_src

        existing_rel = session.scalar(
            select(ConceptRelationship).where(
                ConceptRelationship.workspace_id == workspace_id,
                ConceptRelationship.source_concept_id == new_src,
                ConceptRelationship.target_concept_id == new_tgt,
                ConceptRelationship.relationship_type == rel.relationship_type,
            )
        )

        evidence_items = list(
            session.scalars(
                select(RelationshipEvidence).where(
                    RelationshipEvidence.relationship_id == rel.id
                )
            )
        )

        if existing_rel is not None:
            for ev in evidence_items:
                directions = (ev.source_occurrences, ev.target_occurrences)
                source_count, target_count = directions[::-1] if reverse_counts else directions
                ex_ev = session.get(RelationshipEvidence, (existing_rel.id, ev.document_id))
                if ex_ev is not None:
                    ex_ev.source_occurrences += source_count
                    ex_ev.target_occurrences += target_count
                    if ev.snippet and (not ex_ev.snippet or (ev.passage_id and not ex_ev.passage_id)):
                        ex_ev.snippet = ev.snippet
                        ex_ev.passage_id = ev.passage_id
                        ex_ev.passage_start = ev.passage_start
                        ex_ev.passage_end = ev.passage_end
                    session.delete(ev)
                else:
                    new_ev = RelationshipEvidence(
                        relationship_id=existing_rel.id,
                        document_id=ev.document_id,
                        source_occurrences=source_count,
                        target_occurrences=target_count,
                        snippet=ev.snippet,
                        passage_id=ev.passage_id,
                        passage_start=ev.passage_start,
                        passage_end=ev.passage_end,
                    )
                    session.delete(ev)
                    session.flush()
                    session.add(new_ev)

            session.delete(rel)
        else:
            rel.source_concept_id = new_src
            rel.target_concept_id = new_tgt
            if reverse_counts:
                for ev in evidence_items:
                    ev.source_occurrences, ev.target_occurrences = ev.target_occurrences, ev.source_occurrences

        session.flush()

    # 3. Delete source concept
    session.delete(source_concept)
    session.flush()

    # 4. Refresh workspace aggregates
    refresh_concept_aggregates(session, workspace_id)
    refresh_relationship_aggregates(session, workspace_id)
    session.flush()

    # 5. Build updated graph & commit
    graph = build_workspace_graph(session, workspace_id)
    publish_edit_revision(session, session.get(Workspace, workspace_id))
    session.commit()

    return ConceptMergeResult(
        merged_into_concept_id=target_concept.id,
        merged_concept_name=target_concept.label,
        source_occurrences_merged=source_occurrences,
        new_total_occurrences=target_concept.total_occurrences,
        graph=graph,
    )
