"""Evidence-backed extraction of resolved concept relationships with Subject-Predicate-Object (SPO) inference."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations, pairwise
import math
import re
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.services.concept_extraction import (
    WORD_PATTERN,
    extract_context_blocks,
    normalize_word,
    unwrap_soft_newlines,
)
from nodesh_api.services.documents import AnalysisSource, find_excerpt_offsets, load_analysis_sources
from nodesh_api.services.relationship_aggregates import refresh_relationship_aggregates
from nodesh_api.services.senses import SenseScope, load_sense_scope

RelationshipKey = tuple[UUID, UUID, str]
UNASSERTED_PREDICATE = re.compile(
    r"\b(?:not\b(?!\s+only\b)|never\b|no longer\b|may\b|might\b|could\b|would\b|should\b|can\b)|n['’]t\b",
    re.I,
)
CONDITIONAL_CLAUSE = re.compile(r"^\s*(?:if|unless|assuming|suppose|provided that)\b", re.I)
CLAUSE_START = re.compile(r"(?:^\s*|[;:]\s*|\b(?:and|but)\s+)(?:(?:the|a|an)\s+)?$", re.I)
OBJECT_END = re.compile(r"^\s*(?:$|[.,;:!?]|(?:and|but|for|in|on|at|with|during|before|after|to|as|by)\b)", re.I)
OBJECT_ARTICLE = re.compile(r"\s+\b(?:the|a|an)$", re.I)
PASSIVE_AUXILIARY = re.compile(r"^(?:is|are|was|were)\s+", re.I)
DEGREE_PREFIX = re.compile(r"^\s*(?:bachelor|master|doctor|degree|diploma|certificate)\s+(?:of|in)\s+$", re.I)


@dataclass(frozen=True)
class EvidenceMatch:
    quote: str
    passage: DocumentPassage | None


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
            r"\b(?:uses|used|using|utiliz(?:es?|ed|ing)|leverag(?:es?|ed|ing)|relies\s+on|depends\s+on)\b",
            re.I,
        ),
        "uses",
        "normal",
    ),
    (
        re.compile(
            r"\b(?:(?:integrat(?:es?|ed|ing)|connect(?:s|ed|ing)?)(?:\s+(?:with|to))?|interfaces?\s+with|interoperates?\s+with)\b",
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


def asserted_predicate(sentence: str, words: list[re.Match[str]], subject: tuple[int, int],
                       object_: tuple[int, int]) -> tuple[str, str] | None:
    """Recognize a direct assertion at a clause boundary with complete endpoints."""
    left, left_end = subject
    right, right_end = object_
    if left_end >= right:
        return None
    prefix = sentence[:words[left].start()]
    if not OBJECT_END.match(sentence[words[right_end - 1].end():]):
        return None
    between = sentence[words[left_end - 1].end():words[right].start()]
    if UNASSERTED_PREDICATE.search(between):
        return None
    interval = OBJECT_ARTICLE.sub("", " ".join(between.split()))
    if interval.casefold() == "at":
        return ("affiliated_with", "normal") if DEGREE_PREFIX.fullmatch(prefix) else None
    if not CLAUSE_START.search(prefix):
        return None
    for pattern, predicate, direction in SEMANTIC_PREDICATE_RULES:
        phrase = PASSIVE_AUXILIARY.sub("", interval) if direction == "reverse" or predicate in {
            "built_with", "runs_on", "part_of", "affiliated_with", "applied_to", "trained_for", "compared_to",
        } else interval
        if pattern.fullmatch(interval) or (phrase != interval and pattern.fullmatch(phrase)):
            return predicate, direction
    return None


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


def _find_alias_positions(tokens: list[str], forms: list[list[str]]) -> list[tuple[int, int]]:
    return sorted({position for form in forms for position in _find_concept_positions(tokens, form)})


def explicit_relationships(
    passages: list[DocumentPassage], tokenized_concepts: dict[UUID, list[list[str]]], senses: SenseScope | None,
) -> tuple[dict[RelationshipKey, EvidenceMatch], set[UUID]]:
    identities: dict[tuple[str, ...], set[UUID]] = defaultdict(set)
    for concept_id, forms in tokenized_concepts.items():
        for form in forms:
            if form:
                identities[tuple(form)].add(concept_id)

    evidence = {}
    structured = set()
    for passage in passages:
        triple = (passage.location or {}).get("triple")
        if not triple:
            continue
        endpoints = [tuple(normalize_word(word) for word in WORD_PATTERN.findall(triple[key])) for key in ("source", "target")]
        left, right = ({concept_id for concept_id in identities.get(form, set())
                        if senses is None or senses.allows(concept_id, passage.id)} for form in endpoints)
        if len(left) != 1 or len(right) != 1 or left == right:
            continue
        source, target = next(iter(left)), next(iter(right))
        raw_predicate = triple["predicate"]
        interval = passage.text.removeprefix(triple["source"]).removesuffix(triple["target"] + ".").strip()
        predicate, direction = infer_predicate_between(interval)
        if direction != "normal" or predicate == "co_occurs_with" or UNASSERTED_PREDICATE.search(interval):
            predicate = re.sub(r"[^a-z0-9]+", "_", raw_predicate.lower()).strip("_")[:32] or "co_occurs_with"
        if predicate in {"relates_to", "co_occurs_with"}:
            predicate = "co_occurs_with"
            source, target = sorted((source, target))
        evidence.setdefault((source, target, predicate), EvidenceMatch(passage.text, passage))
        structured.add(passage.id)
    return evidence, structured


def find_cooccurring_pairs(
    text: str,
    concepts_by_id: dict[UUID, str],
    max_word_distance: int = 35,
    *,
    passages: list[DocumentPassage] | None = None,
    aliases_by_id: dict[UUID, list[str]] | None = None,
    senses: SenseScope | None = None,
) -> tuple[
    dict[RelationshipKey, EvidenceMatch],
    dict[UUID, int],
    dict[tuple[UUID, UUID], int],
    int,
]:
    """Extract evidence-backed concept relationships with Subject-Predicate-Object (SPO) inference."""
    blocks = (
        [
            (block, passage)
            for passage in passages
            for block in extract_context_blocks(unwrap_soft_newlines(passage.text))
        ]
        if passages else [(block, None) for block in extract_context_blocks(text)]
    )
    concept_blocks: dict[UUID, int] = Counter()
    undirected_pair_blocks: dict[tuple[UUID, UUID], int] = Counter()

    tokenized_concepts = {
        cid: [
            [normalize_word(w) for w in WORD_PATTERN.findall(term)]
            for term in (norm_name, *((aliases_by_id or {}).get(cid, ())))
        ]
        for cid, norm_name in concepts_by_id.items()
    }

    evidence, structured = explicit_relationships(passages or [], tokenized_concepts, senses)
    sentence_cooccurrences: dict[tuple[UUID, UUID], EvidenceMatch] = {}
    block_cooccurrences: dict[tuple[UUID, UUID], EvidenceMatch] = {}

    for block, passage in blocks:
        block_tokens = [normalize_word(w) for w in WORD_PATTERN.findall(block)]
        if not block_tokens:
            continue

        block_positions: dict[UUID, list[tuple[int, int]]] = {}
        for cid, forms in tokenized_concepts.items():
            if senses is not None and not senses.allows(cid, passage.id if passage else None):
                continue
            spans = _find_alias_positions(block_tokens, forms)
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
                block_cooccurrences.setdefault(pair, EvidenceMatch(block, passage))

        if passage is not None and passage.id in structured:
            continue

        # Sentence-level SPO extraction within this block
        sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", block) if s.strip()]
        for sentence in sentences:
            words = list(WORD_PATTERN.finditer(sentence))
            sent_norm_tokens = [normalize_word(word[0]) for word in words]
            if not sent_norm_tokens:
                continue
            conditional = CONDITIONAL_CLAUSE.search(sentence) is not None

            sent_positions: dict[UUID, list[tuple[int, int]]] = {}
            for cid in block_positions:
                forms = tokenized_concepts[cid]
                spans = _find_alias_positions(sent_norm_tokens, forms)
                if spans:
                    sent_positions[cid] = spans

            for cid_a, cid_b in combinations(sent_positions, 2):
                mentions = sorted(
                    [(start, end, cid_a) for start, end in sent_positions[cid_a]]
                    + [(start, end, cid_b) for start, end in sent_positions[cid_b]]
                )
                match = EvidenceMatch(sentence, passage)
                for (left, end, first), (start, right_end, second) in pairwise(mentions):
                    if first == second or abs(start - end) > 25:
                        continue
                    pair = tuple(sorted((first, second)))
                    sentence_cooccurrences.setdefault(pair, match)
                    if not conditional and (assertion := asserted_predicate(sentence, words, (left, end), (start, right_end))):
                        predicate, direction = assertion
                        source, target = (first, second) if direction == "normal" else (second, first)
                        evidence.setdefault((source, target, predicate), match)

    typed_pairs = {tuple(sorted((source, target))) for source, target, _ in evidence}
    for (source, target), match in (block_cooccurrences | sentence_cooccurrences).items():
        if (source, target) not in typed_pairs:
            evidence[(source, target, "co_occurs_with")] = match

    return evidence, concept_blocks, undirected_pair_blocks, len(blocks)


def clean_snippet(text: str) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= 260 else clean[:257] + "..."


def resolve_evidence_quote(relationship: ConceptRelationship, item: RelationshipEvidence, document: Document) -> str:
    """Recover excerpts for older evidence records without a saved quote."""
    if item.snippet is not None:
        return item.snippet
    source, target = relationship.source_concept, relationship.target_concept
    predicate = relationship.relationship_type
    if predicate == "co_occurs_with":
        return extract_relationship_snippet(document.extracted_text, source.name, target.name)
    matches, *_ = find_cooccurring_pairs(
        document.extracted_text, {source.id: source.normalized_name, target.id: target.normalized_name},
    )
    match = matches.get((source.id, target.id, predicate))
    return clean_snippet(match.quote) if match else ""


def list_workspace_relationships(
    session: Session, workspace_id: UUID, *, include_edited_out: bool = False,
) -> list[ConceptRelationship]:
    return list(
        session.scalars(
            select(ConceptRelationship)
            .where(ConceptRelationship.workspace_id == workspace_id, *(() if include_edited_out else (visible_relationship(),)))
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


@dataclass(frozen=True)
class DocumentObservations:
    evidence: dict[RelationshipKey, RelationshipEvidence]
    concept_blocks: dict[UUID, int]
    pair_blocks: dict[tuple[UUID, UUID], int]
    block_count: int

    def to_cache(self) -> dict:
        return {
            "evidence": [
                [str(source), str(target), predicate, item.source_occurrences, item.target_occurrences, item.snippet,
                 str(item.passage_id) if item.passage_id is not None else None, item.passage_start, item.passage_end]
                for (source, target, predicate), item in self.evidence.items()
            ],
            "concept_blocks": {str(concept): count for concept, count in self.concept_blocks.items()},
            "pair_blocks": [[str(source), str(target), count] for (source, target), count in self.pair_blocks.items()],
            "block_count": self.block_count,
        }

    @classmethod
    def from_cache(cls, document_id: UUID, payload: dict) -> "DocumentObservations":
        evidence = {}
        for source, target, predicate, source_count, target_count, snippet, passage, start, end in payload["evidence"]:
            evidence[(UUID(source), UUID(target), predicate)] = RelationshipEvidence(
                document_id=document_id, source_occurrences=source_count, target_occurrences=target_count,
                snippet=snippet, passage_id=UUID(passage) if passage else None, passage_start=start, passage_end=end,
            )
        return cls(evidence, {UUID(concept): count for concept, count in payload["concept_blocks"].items()},
                   {(UUID(source), UUID(target)): count for source, target, count in payload["pair_blocks"]},
                   payload["block_count"])


def observe_document_relationships(
    source: AnalysisSource, links: list[DocumentConcept], names: dict[UUID, str], senses: SenseScope | None = None,
) -> DocumentObservations:
    link_counts = {link.concept_id: link.occurrence_count for link in links}
    if not links:
        return DocumentObservations({}, {}, {}, 0)

    if source.text.strip():
        matches, concept_blocks, pair_blocks, block_count = find_cooccurring_pairs(
            source.text, {link.concept_id: names[link.concept_id] for link in links}, max_word_distance=35,
            passages=source.passages,
            aliases_by_id={link.concept_id: link.aliases for link in links if link.aliases},
            senses=senses,
        )
    else:
        block_count = 1
        concept_blocks = dict.fromkeys(link_counts, 1)
        pair_blocks = dict.fromkeys(combinations(sorted(link_counts), 2), 1)
        matches = {(left, right, "co_occurs_with"): EvidenceMatch("", None) for left, right in pair_blocks}

    evidence_by_key = {}
    for (left, right, predicate), match in matches.items():
        passage_start, passage_end = (
            find_excerpt_offsets(match.passage.text, match.quote) if match.passage else (None, None)
        )
        evidence_by_key[(left, right, predicate)] = RelationshipEvidence(
            document_id=source.document.id, source_occurrences=link_counts[left], target_occurrences=link_counts[right],
            snippet=clean_snippet(match.quote) if match.quote else None,
            passage_id=match.passage.id if match.passage else None, passage_start=passage_start, passage_end=passage_end,
        )
    return DocumentObservations(evidence_by_key, concept_blocks, pair_blocks, block_count)


@dataclass(frozen=True)
class PlannedRelationship:
    key: RelationshipKey
    pmi: float
    npmi: float
    evidence: list[RelationshipEvidence]


def plan_relationships(observations: list[DocumentObservations]) -> list[PlannedRelationship]:
    total_blocks = max(sum(item.block_count for item in observations), 1)
    concept_blocks: Counter[UUID] = Counter()
    pair_blocks: Counter[tuple[UUID, UUID]] = Counter()
    evidence_by_key: dict[RelationshipKey, list[RelationshipEvidence]] = defaultdict(list)
    for observation in observations:
        concept_blocks.update(observation.concept_blocks)
        pair_blocks.update(observation.pair_blocks)
        for key, evidence in observation.evidence.items():
            evidence_by_key[key].append(evidence)

    pair_pmi = {
        (source, target): calculate_pmi(total_blocks, concept_blocks[source], concept_blocks[target], count)
        for (source, target), count in pair_blocks.items()
    }
    generic_node_degree: Counter[UUID] = Counter()

    def evidence_priority(key: RelationshipKey) -> tuple[bool, float, RelationshipKey]:
        source, target, predicate = key
        _, npmi = pair_pmi.get(tuple(sorted((source, target))), (0.0, 0.0))
        return predicate == "co_occurs_with", -npmi, key

    plan = []
    for key in sorted(evidence_by_key, key=evidence_priority):
        source, target, predicate = key
        pmi, npmi = pair_pmi.get(tuple(sorted((source, target))), (0.0, 0.0))
        if predicate == "co_occurs_with":
            if total_blocks >= 4 and npmi < 0.0:
                continue
            if generic_node_degree[source] >= 8 or generic_node_degree[target] >= 8:
                continue
            generic_node_degree.update((source, target))
        plan.append(PlannedRelationship(key, pmi, npmi, evidence_by_key[key]))
    return plan


def apply_relationship_plan(
    session: Session, workspace_id: UUID, plan: list[PlannedRelationship],
) -> list[ConceptRelationship]:
    existing = list_workspace_relationships(session, workspace_id, include_edited_out=True)
    relationships_by_key = {
        (rel.source_concept_id, rel.target_concept_id, rel.relationship_type): rel for rel in existing
    }
    if existing:
        session.execute(delete(RelationshipEvidence).where(
            RelationshipEvidence.relationship_id.in_([rel.id for rel in existing])
        ))
    evidence_rows = []
    for item in plan:
        source, target, predicate = item.key
        relationship = relationships_by_key.get(item.key)
        if relationship is None and predicate == "co_occurs_with":
            relationship = relationships_by_key.get((target, source, predicate))
        if relationship is None:
            relationship = ConceptRelationship(
                id=uuid4(), workspace_id=workspace_id, source_concept_id=source,
                target_concept_id=target, relationship_type=predicate,
            )
            session.add(relationship)
        relationship.source_concept_id = source
        relationship.target_concept_id = target
        relationship.pmi = item.pmi
        relationship.npmi = item.npmi
        for evidence in item.evidence:
            evidence.relationship_id = relationship.id
            evidence_rows.append(evidence)

    session.flush()
    session.add_all(evidence_rows)
    session.flush()
    refresh_relationship_aggregates(session, workspace_id)
    session.flush()
    return list_workspace_relationships(session, workspace_id)


def extract_workspace_relationships(
    session: Session, workspace_id: UUID,
) -> tuple[int, list[ConceptRelationship]]:
    sources = load_analysis_sources(session, workspace_id)
    senses = load_sense_scope(session, workspace_id)
    links_by_doc = defaultdict(list)
    names = {}
    for link, normalized_name in session.execute(
        select(DocumentConcept, Concept.normalized_name).join(Concept)
        .where(Concept.workspace_id == workspace_id)
    ):
        links_by_doc[link.document_id].append(link)
        names[link.concept_id] = normalized_name
    plan = plan_relationships([
        observe_document_relationships(source, links_by_doc[source.document.id], names, senses) for source in sources
    ])
    return len(sources), apply_relationship_plan(session, workspace_id, plan)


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
                return clean_snippet(sentence)

    # 2. Fallback to block-level proximity
    for block in blocks:
        tokens = [normalize_word(w) for w in WORD_PATTERN.findall(block)]
        src_pos = _find_concept_positions(tokens, src_tokens)
        tgt_pos = _find_concept_positions(tokens, tgt_tokens)
        if src_pos and tgt_pos:
            min_dist = min(abs(s[0] - t[0]) for s in src_pos for t in tgt_pos)
            if min_dist <= 35:
                return clean_snippet(block)

    return ""


def list_relationship_evidence(
    session: Session, workspace_id: UUID, relationship_id: UUID
) -> list[tuple[RelationshipEvidence, Document]] | None:
    relationship = session.get(ConceptRelationship, relationship_id)
    if (relationship is None or relationship.workspace_id != workspace_id or relationship.dismissed
            or relationship.document_count == 0 or relationship.source_concept.hidden or relationship.target_concept.hidden):
        return None
    return list(
        session.execute(
            select(RelationshipEvidence, Document)
            .join(Document, Document.id == RelationshipEvidence.document_id)
            .where(RelationshipEvidence.relationship_id == relationship_id)
            .order_by(Document.original_filename)
        )
    )
