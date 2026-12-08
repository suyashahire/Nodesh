"""Evidence-backed extraction of resolved concept relationships with Subject-Predicate-Object (SPO) inference."""

from collections import Counter, defaultdict
from itertools import combinations, pairwise
import math
import re
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence
from nodesh_api.services.concept_extraction import (
    WORD_PATTERN,
    extract_context_blocks,
    normalize_word,
)

RelationshipKey = tuple[UUID, UUID, str]


SEMANTIC_PREDICATE_RULES = [
    # Architecture & Construction
    (
        re.compile(
            r"\b(?:built|developed|implemented|created|coded|engineered|constructed)\s+(?:with|using|in|on|via)\b",
            re.I,
        ),
        "built_with",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:powers|drives|serves\s+as\s+(?:the\s+)?backend\s+for|underpins)\b",
            re.I,
        ),
        "powers",
        "normal",
    ),
    (
        re.compile(r"\b(?:powered|driven)\s+by\b", re.I),
        "powers",
        "reverse",
    ),
    # Usage & Integration
    (
        re.compile(
            r"\b(?:uses|using|utiliz(?:es?|ed|ing)|leverag(?:es?|ed|ing)|relies\s+on|depends\s+on)\b",
            re.I,
        ),
        "uses",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:integrat(?:es?|ed|ing)|connect(?:s|ed|ing)?|interfaces?\s+with|interoperates?\s+with)\b",
            re.I,
        ),
        "integrates_with",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:runs\s+on|deploys?\s+(?:on|to)|hosted\s+on|executes?\s+on)\b",
            re.I,
        ),
        "runs_on",
        "normal",
    ),
    # Optimization & Performance
    (
        re.compile(
            r"\b(?:improv(?:es?|ed|ing)|optimiz(?:es?|ed|ing)|enhanc(?:es?|ed|ing)|boost(?:s|ed|ing)?|accelerat(?:es?|ed|ing)|streamlin(?:es?|ed|ing)|maximiz(?:es?|ed|ing))\b",
            re.I,
        ),
        "improves",
        "normal",
    ),
    # Production & Generation
    (
        re.compile(
            r"\b(?:produc(?:es?|ed|ing)|generat(?:es?|ed|ing)|extract(?:s|ed|ing)|yield(?:s|ed|ing)|comput(?:es?|ed|ing)|transform(?:s|ed|ing))\b",
            re.I,
        ),
        "produces",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:is|are|was|were)\s+(?:generated|produced|extracted|computed)\s+by\b",
            re.I,
        ),
        "produces",
        "reverse",
    ),
    # Evaluation & Analysis
    (
        re.compile(
            r"\b(?:analyz(?:es?|ed|ing)|evaluat(?:es?|ed|ing)|benchmark(?:s|ed|ing)?|measur(?:es?|ed|ing)|inspect(?:s|ed|ing))\b",
            re.I,
        ),
        "analyzes",
        "normal",
    ),
    # Comparison
    (
        re.compile(
            r"\b(?:compar(?:ed|ing)\s+(?:to|with)|outperforms?|versus|vs\.?|surpass(?:es|ed)?|better\s+than)\b",
            re.I,
        ),
        "compared_to",
        "normal",
    ),
    # Causality
    (
        re.compile(
            r"\b(?:leads?\s+to|caus(?:es?|ed|ing)|results?\s+in|trigger(?:s|ed|ing))\b",
            re.I,
        ),
        "causes",
        "normal",
    ),
    # Structural / Composition
    (
        re.compile(
            r"\b(?:consists?\s+of|compris(?:es?|ed|ing)|includ(?:es?|ed|ing)|contain(?:s|ed|ing))\b",
            re.I,
        ),
        "consists_of",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:part\s+of|component\s+of|element\s+of|subset\s+of|member\s+of)\b",
            re.I,
        ),
        "part_of",
        "normal",
    ),
    # Domain / Affiliation
    (
        re.compile(
            r"\b(?:graduat(?:ed|ing)?\s+from|studied\s+at|employed\s+(?:at|by)|affiliated\s+with|works?\s+(?:at|for)|at\b)\b",
            re.I,
        ),
        "affiliated_with",
        "normal",
    ),
    # Training & Application
    (
        re.compile(
            r"\b(?:train(?:ed|ing)?\s+(?:on|for)|fine-?tun(?:ed|ing)?\s+(?:on|for)|specializ(?:ed|ing)?\s+(?:in|for)|benchmarked?\s+on)\b",
            re.I,
        ),
        "trained_for",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:applied\s+to|aimed\s+at|tailored\s+(?:to|for)|designed\s+for|detect(?:ing|ion)?|predict(?:ing|ion)?)\b",
            re.I,
        ),
        "applied_to",
        "normal",
    ),
]


def infer_predicate(snippet: str) -> str:
    """Infer a semantic relationship predicate from connective words in snippet."""
    if not snippet:
        return "co_occurs_with"
    for pat, pred, _ in SEMANTIC_PREDICATE_RULES:
        if pat.search(snippet):
            return pred
    return "co_occurs_with"


def infer_predicate_between(interval_text: str, sentence_text: str = "") -> tuple[str, str]:
    """Infer predicate and Subject/Object direction from the interval between two concepts."""
    if interval_text:
        for pat, pred, direction in SEMANTIC_PREDICATE_RULES:
            if pat.search(interval_text):
                return pred, direction
    if sentence_text:
        for pat, pred, direction in SEMANTIC_PREDICATE_RULES:
            if pat.search(sentence_text):
                return pred, direction
    return "co_occurs_with", "normal"


def calculate_pmi(
    total_blocks: int, count_a: int, count_b: int, count_ab: int
) -> tuple[float, float]:
    """Calculate Pointwise Mutual Information (PMI) and Normalized PMI (NPMI)."""
    if total_blocks == 0 or count_ab == 0 or count_a == 0 or count_b == 0:
        return 0.0, 0.0

    p_a = count_a / total_blocks
    p_b = count_b / total_blocks
    p_ab = count_ab / total_blocks

    ratio = p_ab / (p_a * p_b)
    pmi = math.log2(ratio) if ratio > 0 else 0.0

    if p_ab >= 1.0:
        npmi = 1.0
    else:
        denom = -math.log2(p_ab)
        npmi = max(-1.0, min(1.0, pmi / denom)) if denom > 0 else 0.0

    return round(pmi, 3), round(npmi, 3)


def _find_concept_positions(tokens: list[str], concept_tokens: list[str]) -> list[tuple[int, int]]:
    n = len(concept_tokens)
    if n == 0:
        return []
    spans: list[tuple[int, int]] = []
    for i in range(len(tokens) - n + 1):
        if tokens[i : i + n] == concept_tokens:
            spans.append((i, i + n))
    return spans


def find_cooccurring_pairs(
    text: str,
    concepts_by_id: dict[UUID, str],
    max_word_distance: int = 35,
) -> tuple[
    dict[RelationshipKey, str | None],
    dict[UUID, int],
    dict[tuple[UUID, UUID], int],
    int,
]:
    """Extract evidence-backed concept relationships with Subject-Predicate-Object (SPO) inference."""
    blocks = extract_context_blocks(text)
    concept_blocks: dict[UUID, int] = Counter()
    undirected_pair_blocks: dict[tuple[UUID, UUID], int] = Counter()

    tokenized_concepts = {
        cid: [normalize_word(w) for w in WORD_PATTERN.findall(norm_name)]
        for cid, norm_name in concepts_by_id.items()
    }

    evidence: dict[RelationshipKey, str | None] = {}
    sentence_cooccurrences: dict[tuple[UUID, UUID], str] = {}
    block_cooccurrences: dict[tuple[UUID, UUID], str] = {}

    for block in blocks:
        block_tokens = [normalize_word(w) for w in WORD_PATTERN.findall(block)]
        if not block_tokens:
            continue

        block_positions: dict[UUID, list[tuple[int, int]]] = {}
        for cid, c_tokens in tokenized_concepts.items():
            spans = _find_concept_positions(block_tokens, c_tokens)
            if spans:
                block_positions[cid] = spans
                concept_blocks[cid] += 1

        present_cids = list(block_positions.keys())
        if len(present_cids) < 2:
            continue

        for source, target in combinations(present_cids, 2):
            spans_a, spans_b = block_positions[source], block_positions[target]
            if min(abs(a[0] - b[0]) for a in spans_a for b in spans_b) <= max_word_distance:
                pair = tuple(sorted((source, target)))
                undirected_pair_blocks[pair] += 1
                block_cooccurrences.setdefault(pair, _clean_snippet(block))

        # Sentence-level SPO extraction within this block
        sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", block) if s.strip()]
        for sentence in sentences:
            sent_raw_tokens = WORD_PATTERN.findall(sentence)
            sent_norm_tokens = [normalize_word(w) for w in sent_raw_tokens]
            if not sent_norm_tokens:
                continue

            sent_positions: dict[UUID, list[tuple[int, int]]] = {}
            for cid, c_tokens in tokenized_concepts.items():
                spans = _find_concept_positions(sent_norm_tokens, c_tokens)
                if spans:
                    sent_positions[cid] = spans

            for cid_a, cid_b in combinations(sent_positions, 2):
                mentions = sorted(
                    [(start, end, cid_a) for start, end in sent_positions[cid_a]]
                    + [(start, end, cid_b) for start, end in sent_positions[cid_b]]
                )
                snippet = _clean_snippet(sentence)
                for (_, end, first), (start, _, second) in pairwise(mentions):
                    if first == second or abs(start - end) > 25:
                        continue
                    pair = tuple(sorted((first, second)))
                    sentence_cooccurrences.setdefault(pair, snippet)
                    if end > start:
                        continue
                    predicate, direction = infer_predicate_between(" ".join(sent_raw_tokens[end:start]))
                    if predicate != "co_occurs_with":
                        source, target = (first, second) if direction == "normal" else (second, first)
                        evidence.setdefault((source, target, predicate), snippet)

    typed_pairs = {tuple(sorted((source, target))) for source, target, _ in evidence}
    for (source, target), snippet in (block_cooccurrences | sentence_cooccurrences).items():
        if (source, target) not in typed_pairs:
            evidence[(source, target, "co_occurs_with")] = snippet

    return evidence, concept_blocks, undirected_pair_blocks, len(blocks)


def _clean_snippet(text: str) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= 260 else clean[:257] + "..."


def list_workspace_relationships(
    session: Session, workspace_id: UUID
) -> list[ConceptRelationship]:
    return list(
        session.scalars(
            select(ConceptRelationship)
            .where(ConceptRelationship.workspace_id == workspace_id)
            .execution_options(populate_existing=True)
            .options(
                joinedload(ConceptRelationship.source_concept),
                joinedload(ConceptRelationship.target_concept),
            )
            .order_by(
                ConceptRelationship.strength.desc(),
                ConceptRelationship.document_count.desc(),
                ConceptRelationship.source_concept_id,
                ConceptRelationship.target_concept_id,
            )
        )
    )


def extract_workspace_relationships(
    session: Session, workspace_id: UUID
) -> tuple[int, list[ConceptRelationship]]:
    documents = list(
        session.scalars(select(Document).where(Document.workspace_id == workspace_id))
    )
    if not documents:
        session.execute(
            delete(ConceptRelationship).where(ConceptRelationship.workspace_id == workspace_id)
        )
        return 0, []

    existing_relationships = list_workspace_relationships(session, workspace_id)
    relationships_by_key = {
        (rel.source_concept_id, rel.target_concept_id, rel.relationship_type): rel
        for rel in existing_relationships
    }
    relationship_ids = [relationship.id for relationship in existing_relationships]
    if relationship_ids:
        session.execute(
            delete(RelationshipEvidence).where(
                RelationshipEvidence.relationship_id.in_(relationship_ids)
            )
        )
        session.flush()

    total_workspace_blocks = 0
    workspace_concept_blocks: Counter[UUID] = Counter()
    workspace_pair_blocks: dict[tuple[UUID, UUID], int] = Counter()
    evidence_by_key: dict[RelationshipKey, list[RelationshipEvidence]] = defaultdict(list)

    for document in documents:
        concept_links = list(
            session.scalars(
                select(DocumentConcept).where(DocumentConcept.document_id == document.id)
            )
        )
        if not concept_links:
            continue

        concept_ids = [link.concept_id for link in concept_links]
        concepts = list(
            session.scalars(select(Concept).where(Concept.id.in_(concept_ids)))
        )
        concepts_by_id = {c.id: c.normalized_name for c in concepts}
        link_counts = {link.concept_id: link.occurrence_count for link in concept_links}

        if document.extracted_text and document.extracted_text.strip():
            cooccurring, c_blocks, p_blocks, n_blocks = find_cooccurring_pairs(
                document.extracted_text,
                concepts_by_id,
                max_word_distance=35,
            )
            total_workspace_blocks += n_blocks
            for cid, count in c_blocks.items():
                workspace_concept_blocks[cid] += count
            for pair, count in p_blocks.items():
                workspace_pair_blocks[pair] += count

        else:
            total_workspace_blocks += 1
            workspace_concept_blocks.update(concept_ids)
            cooccurring = {}
            for source, target in combinations(sorted(concept_ids), 2):
                workspace_pair_blocks[(source, target)] += 1
                cooccurring[(source, target, "co_occurs_with")] = None

        for (source, target, predicate), snippet in cooccurring.items():
            evidence_by_key[(source, target, predicate)].append(
                RelationshipEvidence(
                    document_id=document.id,
                    source_occurrences=link_counts[source],
                    target_occurrences=link_counts[target],
                    snippet=snippet,
                )
            )

    total_blocks = max(total_workspace_blocks, 1)

    # Compute PMI and NPMI metrics
    pair_pmi: dict[tuple[UUID, UUID], tuple[float, float]] = {}
    for pair in workspace_pair_blocks:
        src, tgt = pair
        pmi, npmi = calculate_pmi(
            total_blocks,
            workspace_concept_blocks[src],
            workspace_concept_blocks[tgt],
            workspace_pair_blocks[pair],
        )
        pair_pmi[pair] = (pmi, npmi)

    # Bound the number of generic edges, while retaining every supporting document.
    generic_node_degree: Counter[UUID] = Counter()

    def evidence_priority(key: RelationshipKey) -> tuple[bool, float, RelationshipKey]:
        source, target, predicate = key
        _, npmi = pair_pmi.get(tuple(sorted((source, target))), (0.0, 0.0))
        return predicate == "co_occurs_with", -npmi, key

    for key in sorted(evidence_by_key, key=evidence_priority):
        source, target, predicate = key
        pmi, npmi = pair_pmi.get(tuple(sorted((source, target))), (0.0, 0.0))

        relationship = relationships_by_key.get(key)
        if predicate == "co_occurs_with":
            if total_blocks >= 4 and npmi < 0.0:
                continue
            if generic_node_degree[source] >= 8 or generic_node_degree[target] >= 8:
                continue
            generic_node_degree.update((source, target))
            if relationship is None:
                # Existing workspaces can have a generic edge stored in reverse order.
                relationship = relationships_by_key.get((target, source, predicate))

        if relationship is None:
            relationship = ConceptRelationship(
                workspace_id=workspace_id,
                source_concept_id=source,
                target_concept_id=target,
                relationship_type=predicate,
            )
            session.add(relationship)

        relationship.source_concept_id = source
        relationship.target_concept_id = target
        relationship.pmi = pmi
        relationship.npmi = npmi
        session.flush()
        for item in evidence_by_key[key]:
            item.relationship_id = relationship.id
            session.add(item)

    session.flush()
    refresh_relationship_aggregates(session, workspace_id)
    session.flush()
    return len(documents), list_workspace_relationships(session, workspace_id)


def extract_relationship_snippet(text: str, source_name: str, target_name: str) -> str:
    """Find a context block or sentence where source and target concepts co-occur and extract a clean snippet."""
    if not text or not text.strip():
        return ""

    src_tokens = [normalize_word(w) for w in WORD_PATTERN.findall(source_name)]
    tgt_tokens = [normalize_word(w) for w in WORD_PATTERN.findall(target_name)]
    if not src_tokens or not tgt_tokens:
        return ""

    blocks = extract_context_blocks(text)

    # 1. Prefer sentence-level match where both appear
    for block in blocks:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", block) if s.strip()]
        for sentence in sentences:
            s_norm = [normalize_word(w) for w in WORD_PATTERN.findall(sentence)]
            if _find_concept_positions(s_norm, src_tokens) and _find_concept_positions(s_norm, tgt_tokens):
                return _clean_snippet(sentence)

    # 2. Fallback to block-level proximity
    for block in blocks:
        tokens = [normalize_word(w) for w in WORD_PATTERN.findall(block)]
        src_pos = _find_concept_positions(tokens, src_tokens)
        tgt_pos = _find_concept_positions(tokens, tgt_tokens)
        if src_pos and tgt_pos:
            min_dist = min(abs(s[0] - t[0]) for s in src_pos for t in tgt_pos)
            if min_dist <= 35:
                return _clean_snippet(block)

    return ""


def list_relationship_evidence(
    session: Session, workspace_id: UUID, relationship_id: UUID
) -> list[tuple[RelationshipEvidence, Document]] | None:
    relationship = session.get(ConceptRelationship, relationship_id)
    if relationship is None or relationship.workspace_id != workspace_id:
        return None
    return list(
        session.execute(
            select(RelationshipEvidence, Document)
            .join(Document, Document.id == RelationshipEvidence.document_id)
            .where(RelationshipEvidence.relationship_id == relationship_id)
            .order_by(Document.original_filename)
        )
    )


def refresh_relationship_aggregates(
    session: Session,
    workspace_id: UUID,
) -> None:
    relationships = list(
        session.scalars(
            select(ConceptRelationship).where(ConceptRelationship.workspace_id == workspace_id)
        )
    )
    for relationship in relationships:
        evidence = list(
            session.scalars(
                select(RelationshipEvidence).where(
                    RelationshipEvidence.relationship_id == relationship.id
                )
            )
        )
        if not evidence:
            session.delete(relationship)
            continue
        document_count = len(evidence)
        strength = float(
            sum(item.source_occurrences * item.target_occurrences for item in evidence)
        )
        if relationship.document_count != document_count:
            relationship.document_count = document_count
        if relationship.strength != strength:
            relationship.strength = strength
