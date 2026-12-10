"""Retrieve cited passages and align conservatively comparable source claims."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, product
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, ConceptAlias
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.schemas.comparison import ComparisonKind, DocumentEvidence, EvidenceComparison, EvidencePair
from nodesh_api.schemas.concept import ConceptExcerpt
from nodesh_api.services.comparison_claims import MAX_SENTENCE_CHARS, Claim, Term, classify_pair, parse_claim, sentence_spans
from nodesh_api.services.concept_extraction import STOP_WORDS
from nodesh_api.services.documents import passages_by_document
from nodesh_api.services.search import phrase_positions, search_passages, token_values
from nodesh_api.services.senses import SenseScope, load_sense_scope

QUESTION_WORDS = STOP_WORDS | set(
    "where compare comparison document documents paper papers passages sources source file files claim claims "
    "differ differs difference differences disagree disagreement agree agreement agreements disagreements "
    "qualify qualification discuss describe report reported tell about across say says".split()
)
EVALUATION_TERMS = tuple(
    "evaluate evaluates evaluated evaluation benchmark benchmarks accuracy latency throughput precision recall metric response score".split()
)
PASSAGES_PER_DOCUMENT = 6
PAIRS_LIMIT = 12
ClaimKey = tuple[Term, str, Term]


def question_terms(question: str) -> Term:
    tokens = token_values(question)
    terms = tuple(dict.fromkeys(token for token in tokens if token not in QUESTION_WORDS))
    if set(tokens).intersection(EVALUATION_TERMS[:5]):
        return tuple(dict.fromkeys((*terms, *EVALUATION_TERMS)))
    return terms


@dataclass(frozen=True)
class Focus:
    anchors: tuple[tuple[Term, ...], ...]
    aliases: dict[Term, Term]
    topic: Term
    predicate: str | None
    relationship_key: ClaimKey | None
    concept_ids: tuple[UUID, ...]

    def matches(self, text: str, passage_id: UUID | None, senses: SenseScope) -> bool:
        if any(not senses.allows(identifier, passage_id) for identifier in self.concept_ids):
            return False
        if not self.topic and not self.anchors:
            return True
        values = token_values(text)
        if self.topic and not set(self.topic).intersection(values):
            return False
        return all(any(phrase_positions(values, form) for form in forms) for forms in self.anchors)


@dataclass(frozen=True)
class CitedClaim:
    claim: Claim
    excerpt: ConceptExcerpt


def collect_claims(document: Document, passages: list[DocumentPassage], focus: Focus, senses: SenseScope,
                   hidden: set[Term], edited_edges: dict[ClaimKey, str | None]) -> dict[ClaimKey, list[CitedClaim]]:
    by_key: dict[ClaimKey, list[CitedClaim]] = defaultdict(list)
    sources = [(passage, passage.text) for passage in passages] or [(None, document.extracted_text)]
    assignments = defaultdict(list)
    for assignment in senses.by_document.get(document.id, ()):
        assignments[assignment.passage_id].append(assignment)
    for passage, text in sources:
        passage_id = passage.id if passage else None
        aliases = focus.aliases
        if passage_id in assignments:
            aliases = aliases.copy()
            for assignment in assignments[passage_id]:
                source = token_values(assignment.source_name)
                target = ("sense", assignment.sense_id.hex)
                for form, canonical in focus.aliases.items():
                    if canonical == source:
                        aliases[form] = target
                for start, end in assignment.spans:
                    aliases[token_values(text[start:end])] = target
                aliases[source] = target
        for start, end in sentence_spans(text):
            raw = text[start:end]
            quote = raw.strip()
            if not 0 < len(quote) <= MAX_SENTENCE_CHARS or not focus.matches(quote, passage_id, senses):
                continue
            claim = parse_claim(quote, aliases)
            if claim is None or claim.subject in hidden or claim.object in hidden:
                continue
            predicate = edited_edges.get(claim.key, claim.predicate)
            if predicate is None or (focus.predicate and focus.predicate != predicate):
                continue
            if focus.relationship_key is not None and claim.key != focus.relationship_key:
                continue
            variants = by_key[claim.key]
            if len(variants) >= 4 or any(item.claim == claim for item in variants):
                continue
            offset = start + len(raw) - len(raw.lstrip())
            variants.append(CitedClaim(claim, ConceptExcerpt(
                document_id=document.id, original_filename=document.original_filename, quote=quote,
                passage_id=passage.id if passage else None, page_number=passage.page_number if passage else None,
                passage_start=offset, passage_end=offset + len(quote),
                location=passage.location if passage else None,
            )))
    return by_key


def pair_claims(claims_by_document: list[dict[ClaimKey, list[CitedClaim]]], question: str, topic: Term) -> list[EvidencePair]:
    priority: dict[ComparisonKind, int] = {"difference": 0, "qualification": 1, "agreement": 2, "related": 3}
    if set(token_values(question)).intersection({"agree", "agreement", "agreements"}):
        priority["agreement"] = -1

    pairs = []
    for left_claims, right_claims in combinations(claims_by_document, 2):
        for key in sorted(left_claims.keys() & right_claims.keys()):
            seen = set()
            for left, right in product(left_claims[key], right_claims[key]):
                kind, reason = classify_pair(left.claim, right.claim)
                if kind in seen:
                    continue
                seen.add(kind)
                pairs.append(EvidencePair(kind=kind, reason=reason, left=left.excerpt, right=right.excerpt))
    topic_set = set(topic)
    pairs.sort(key=lambda pair: (priority[pair.kind], -len(
        topic_set & set(token_values(pair.left.quote)) & set(token_values(pair.right.quote))
    ) if topic_set else 0))
    return pairs[:PAIRS_LIMIT]


def relationship_excerpts(
    session: Session, workspace_id: UUID, documents: list[Document], focus: Focus,
    concept_id: UUID | None, edge_id: UUID | None, senses: SenseScope,
) -> dict[UUID, list[ConceptExcerpt]]:
    grouped: dict[UUID, list[ConceptExcerpt]] = defaultdict(list)
    if not focus.predicate and edge_id is None:
        return grouped
    names = {document.id: document.original_filename for document in documents}
    statement = (
        select(RelationshipEvidence, DocumentPassage)
        .join(ConceptRelationship, ConceptRelationship.id == RelationshipEvidence.relationship_id)
        .outerjoin(DocumentPassage, (DocumentPassage.id == RelationshipEvidence.passage_id)
                   & (DocumentPassage.document_id == RelationshipEvidence.document_id))
        .where(ConceptRelationship.workspace_id == workspace_id, RelationshipEvidence.document_id.in_(names),
               visible_relationship())
        .order_by(ConceptRelationship.strength.desc(), ConceptRelationship.id)
    )
    if edge_id is not None:
        statement = statement.where(ConceptRelationship.id == edge_id)
    elif focus.predicate:
        statement = statement.where(func.coalesce(
            ConceptRelationship.predicate_override, ConceptRelationship.relationship_type,
        ) == focus.predicate)
    if concept_id is not None:
        statement = statement.where((ConceptRelationship.source_concept_id == concept_id)
                                    | (ConceptRelationship.target_concept_id == concept_id))
    for item, passage in session.execute(statement):
        excerpts = grouped[item.document_id]
        if len(excerpts) < PASSAGES_PER_DOCUMENT and item.snippet and focus.matches(item.snippet, item.passage_id, senses):
            excerpts.append(ConceptExcerpt(
                document_id=item.document_id, original_filename=names[item.document_id], quote=item.snippet,
                page_number=passage.page_number if passage else None, passage_id=passage.id if passage else None,
                passage_start=item.passage_start, passage_end=item.passage_end,
                location=passage.location if passage else None,
            ))
    return grouped


def compare_evidence(
    session: Session, workspace_id: UUID, documents: list[Document], *,
    question: str, concept: Concept | None, relationship: ConceptRelationship | None, predicate: str | None,
) -> EvidenceComparison:
    alias_rows = session.execute(
        select(ConceptAlias.normalized_alias, Concept.normalized_name)
        .join(Concept, Concept.id == ConceptAlias.concept_id)
        .where(ConceptAlias.workspace_id == workspace_id, Concept.workspace_id == workspace_id)
    )
    alias_targets: dict[Term, set[Term]] = defaultdict(set)
    for alias, canonical in alias_rows:
        if (form := token_values(alias)) and (target := token_values(canonical)):
            alias_targets[form].add(target)
    aliases = {form: next(iter(targets)) for form, targets in alias_targets.items() if len(targets) == 1}
    selected = [concept] if concept else []
    relationship_key = None
    if relationship:
        source = token_values(relationship.source_concept.normalized_name)
        target = token_values(relationship.target_concept.normalized_name)
        selected.extend((relationship.source_concept, relationship.target_concept))
        predicate = relationship.predicate
        relationship_key = (source, relationship.relationship_type, target)
    anchors = []
    for item in selected:
        parent = session.get(Concept, item.sense_parent_id) if item.sense_parent_id else item
        if parent is not None:
            anchors.append(token_values(parent.normalized_name))
    forms = tuple((anchor, *(term for term, canonical in aliases.items() if canonical == anchor))
                  for anchor in dict.fromkeys(anchors) if anchor)
    topic = question_terms(question)
    label_forms = {}
    if topic:
        for canonical, label in session.execute(select(Concept.normalized_name, Concept.display_name).where(
            Concept.workspace_id == workspace_id, Concept.hidden.is_(False), Concept.sense_parent_id.is_(None),
            Concept.display_name.is_not(None),
        )):
            label_forms[token_values(label)] = token_values(canonical)
    expanded_topic = tuple(token for alias, canonical in (label_forms | aliases).items()
                           if phrase_positions(topic, alias) for token in canonical)
    focus = Focus(forms, aliases, tuple(dict.fromkeys((*topic, *expanded_topic))), predicate, relationship_key,
                  tuple(item.id for item in selected))
    senses = load_sense_scope(session, workspace_id)
    hidden = {token_values(name) for name in session.scalars(select(Concept.normalized_name).where(
        Concept.workspace_id == workspace_id, Concept.hidden.is_(True),
    ))}
    edited_edges = {}
    for edge in session.scalars(select(ConceptRelationship).where(
        ConceptRelationship.workspace_id == workspace_id,
        ConceptRelationship.dismissed.is_(True) | ConceptRelationship.predicate_override.is_not(None),
    )):
        key = (token_values(edge.source_concept.normalized_name), edge.relationship_type,
               token_values(edge.target_concept.normalized_name))
        edited_edges[key] = None if edge.dismissed else edge.predicate
    source_pages = passages_by_document(session, workspace_id, [document.id for document in documents])
    claims = [collect_claims(document, source_pages.get(document.id, []), focus, senses, hidden, edited_edges)
              for document in documents]
    pairs = pair_claims(claims, question, focus.topic)
    edge_excerpts = relationship_excerpts(
        session, workspace_id, documents, focus, concept.id if concept else None, relationship.id if relationship else None,
        senses,
    )

    results = []
    query = focus.topic or tuple(token for forms in focus.anchors for token in forms[0])
    for document, document_claims in zip(documents, claims, strict=True):
        excerpts = list(edge_excerpts.get(document.id, []))
        if query and not focus.predicate:
            hits = search_passages(session, workspace_id, query, [document.id], 18, 0).results
            for hit in hits:
                if focus.matches(hit.quote, hit.passage_id, senses):
                    start, end = hit.match_offsets[0]
                    excerpts.append(ConceptExcerpt(
                        document_id=hit.document_id, original_filename=hit.original_filename, quote=hit.quote,
                        passage_id=hit.passage_id, page_number=hit.page_number,
                        passage_start=hit.quote_start + start, passage_end=hit.quote_start + end,
                        location=hit.location,
                    ))
        excerpts.extend(item.excerpt for variants in document_claims.values() for item in variants)
        unique = {(excerpt.passage_id, excerpt.page_number, " ".join(excerpt.quote.split())): excerpt for excerpt in excerpts}
        results.append(DocumentEvidence(document_id=document.id, filename=document.original_filename,
                                        passages=list(unique.values())[:PASSAGES_PER_DOCUMENT]))
    return EvidenceComparison(pairs=pairs, documents=results)
