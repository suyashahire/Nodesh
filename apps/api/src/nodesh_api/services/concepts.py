"""Persistence and aggregation service for extracted concepts."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nodesh_api.labels import GRAPH_LABEL_LIMIT, bounded_graph_label
from nodesh_api.models.concept import Concept, ConceptAlias, DocumentConcept
from nodesh_api.models.document import Document
from nodesh_api.schemas.concept import ConceptRead
from nodesh_api.services.concept_aggregates import refresh_concept_aggregates
from nodesh_api.services.concept_extraction import (
    ConceptCandidate,
    ConceptProfile,
    WORD_PATTERN,
    build_concept_profile,
    extract_concepts,
    normalize_word,
    term_counts,
    unwrap_soft_newlines,
)
from nodesh_api.services.documents import AnalysisSource, load_analysis_sources
from nodesh_api.services.senses import SenseScope, apply_sense_assignments, load_sense_scope


def list_workspace_concepts(session: Session, workspace_id: UUID) -> list[ConceptRead]:
    concepts = session.scalars(
        select(Concept)
        .where(Concept.workspace_id == workspace_id, Concept.document_count > 0, Concept.hidden.is_(False))
        .order_by(Concept.total_occurrences.desc(), Concept.document_count.desc(), Concept.name)
    ).all()
    sources: dict[UUID, list[tuple[UUID, str]]] = defaultdict(list)
    aliases: dict[UUID, set[str]] = defaultdict(set)
    for concept_id, doc_id, filename, document_aliases in session.execute(
        select(DocumentConcept.concept_id, Document.id, Document.original_filename, DocumentConcept.aliases)
        .join(Document, DocumentConcept.document_id == Document.id)
        .where(Document.workspace_id == workspace_id)
        .order_by(Document.original_filename, Document.id)
    ):
        sources[concept_id].append((doc_id, filename))
        aliases[concept_id].update(document_aliases)

    for concept_id, alias in session.execute(
        select(ConceptAlias.concept_id, ConceptAlias.normalized_alias)
        .where(ConceptAlias.workspace_id == workspace_id)
    ):
        aliases[concept_id].add(alias)

    return [
        ConceptRead(
            id=concept.id,
            name=concept.label,
            document_count=concept.document_count,
            total_occurrences=concept.total_occurrences,
            tfidf_score=concept.tfidf_score,
            source_documents=[filename for _, filename in sources[concept.id]],
            source_document_ids=[doc_id for doc_id, _ in sources[concept.id]],
            aliases=sorted(aliases[concept.id] | ({concept.name} if concept.display_name and concept.display_name != concept.name else set())),
            created_at=concept.created_at,
            updated_at=concept.updated_at,
            sense_parent_id=concept.sense_parent_id,
        )
        for concept in concepts
    ]


@dataclass(frozen=True)
class ConceptPlan:
    new_concepts: list[Concept]
    names: dict[UUID, str]
    links: dict[UUID, list[DocumentConcept]]


def load_concept_inputs(session: Session, workspace_id: UUID) -> tuple[dict[str, UUID], dict[str, str]]:
    identities = {name: identifier for name, identifier in session.execute(
        select(Concept.normalized_name, Concept.id).where(Concept.workspace_id == workspace_id)
    )}
    aliases = {
        alias: key
        for alias, key in session.execute(
            select(ConceptAlias.normalized_alias, Concept.normalized_name)
            .join(Concept, ConceptAlias.concept_id == Concept.id)
            .where(ConceptAlias.workspace_id == workspace_id)
        )
    }
    return identities, aliases


def concept_text(source: AnalysisSource) -> str:
    return "\n\n".join(passage.text for passage in source.passages) or source.text


def plan_concepts(
    workspace_id: UUID, sources: list[AnalysisSource], identities: dict[str, UUID], approved: dict[str, str],
    *, limit: int, profiles: dict[UUID, ConceptProfile] | None = None, senses: SenseScope | None = None,
) -> ConceptPlan:
    texts = {source.document.id: concept_text(source) for source in sources}
    if profiles is None:
        profiles = {doc_id: build_concept_profile(text) for doc_id, text in texts.items()}
    definitions = {doc_id: profile.definitions for doc_id, profile in profiles.items()}
    workspace_definitions: dict[str, set[str]] = defaultdict(set)
    for terms in definitions.values():
        for acronym, expansions in terms.items():
            workspace_definitions[acronym].update(expansions)

    known_terms = set(approved) | set(approved.values()) | {
        term for expansions in workspace_definitions.values() for term in expansions
    }
    structured_terms = {}
    for source in sources:
        structured = set()
        for passage in source.passages:
            if triple := (passage.location or {}).get("triple"):
                for endpoint in (triple["source"], triple["target"]):
                    term = " ".join(normalize_word(word) for word in WORD_PATTERN.findall(endpoint))
                    if term and len(term) <= GRAPH_LABEL_LIMIT and len(term.split()) <= 8:
                        structured.add(term)
        structured_terms[source.document.id] = structured
        known_terms.update(structured)
    max_width = max((len(term.split()) for term in known_terms), default=3)
    frequencies: Counter[str] = Counter()
    corpus_size = 0
    for doc_id, text in texts.items():
        if text.strip():
            terms = term_counts(unwrap_soft_newlines(text), max_width) if max_width > 3 else profiles[doc_id].terms
            frequencies.update(terms.keys())
            corpus_size += 1

    identities = identities.copy()
    plan = ConceptPlan([], {}, {})
    passages = {source.document.id: source.passages for source in sources}
    for doc_id, text in texts.items():
        # A local definition wins over an inferred workspace-wide expansion.
        # Conflicting definitions leave the acronym unresolved in documents without a definition.
        uppercase_terms = set(profiles[doc_id].uppercase_terms)
        resolved = {
            acronym: next(iter(expansions))
            for acronym, expansions in (workspace_definitions | definitions[doc_id]).items()
            if len(expansions) == 1 and acronym in uppercase_terms
        }
        preferred = (
            {term for expansions in definitions[doc_id].values() for term in expansions}
            | set(resolved) | set(resolved.values()) | set(approved) | set(approved.values()) | structured_terms[doc_id]
        )
        candidates = extract_concepts(
            text, limit=None, use_tfidf=True, document_frequencies=frequencies, corpus_size=corpus_size,
            preferred_terms=preferred, profile=profiles[doc_id],
        )
        grouped: dict[str, list[ConceptCandidate]] = defaultdict(list)
        for candidate in candidates:
            key = candidate.normalized_name
            expanded = resolved.get(key, key)
            canonical = approved.get(bounded_graph_label(key), approved.get(bounded_graph_label(expanded), expanded))
            grouped[canonical].append(candidate)

        links = plan.links[doc_id] = []
        for key, matches in list(grouped.items())[:limit]:
            stored_key = bounded_graph_label(key)
            concept_id = identities.get(key) or identities.get(stored_key)
            if concept_id is None:
                canonical_name = next((match.name for match in matches if match.normalized_name == key), key)
                concept_id = identities[stored_key] = uuid4()
                plan.new_concepts.append(Concept(id=concept_id, workspace_id=workspace_id, normalized_name=stored_key,
                                                 name=bounded_graph_label(canonical_name)))
            plan.names[concept_id] = key
            links.append(DocumentConcept(
                document_id=doc_id,
                concept_id=concept_id,
                occurrence_count=sum(match.occurrence_count for match in matches),
                score=max(match.score for match in matches),
                tfidf_score=max(match.tfidf_score for match in matches),
                aliases=sorted({bounded_graph_label(match.normalized_name) for match in matches if match.normalized_name != key}),
            ))
        if senses:
            apply_sense_assignments(doc_id, passages[doc_id], links, plan.names, senses)
    return plan


def apply_concept_plan(session: Session, workspace_id: UUID, plan: ConceptPlan) -> None:
    session.execute(delete(DocumentConcept).where(
        DocumentConcept.document_id.in_(select(Document.id).where(Document.workspace_id == workspace_id))
    ))
    session.add_all(plan.new_concepts)
    session.flush()
    session.add_all(link for links in plan.links.values() for link in links)
    refresh_concept_aggregates(session, workspace_id)
    session.flush()


def analyze_workspace(
    session: Session, workspace_id: UUID, *, limit: int = 20,
) -> tuple[int, list[ConceptRead]]:
    sources = load_analysis_sources(session, workspace_id)
    identities, aliases = load_concept_inputs(session, workspace_id)
    plan = plan_concepts(workspace_id, sources, identities, aliases, limit=limit,
                         senses=load_sense_scope(session, workspace_id))
    apply_concept_plan(session, workspace_id, plan)
    return len(sources), list_workspace_concepts(session, workspace_id)
