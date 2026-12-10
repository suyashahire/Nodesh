"""Classical TextRank extractive summarization service (Zero-ML, PageRank graph algorithm)."""

import math
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.config import get_settings
from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document
from nodesh_api.schemas.concept import ConceptDossier, ConceptExcerpt
from nodesh_api.services.concept_extraction import STOP_WORDS, WORD_PATTERN, normalize_word, unwrap_soft_newlines
from nodesh_api.services.documents import find_excerpt_offsets, passages_by_document
from nodesh_api.services.senses import load_sense_scope


def _is_header_noise(sentence: str) -> bool:
    s_low = sentence.lower()
    if any(k in s_low for k in ["issn:", "isbn:", "doi:", "sjif rating", "volume:"]):
        return True
    if re.search(r"https?://", s_low) and len(s_low.split()) < 10:
        return True
    return False


def _split_into_sentences(text: str) -> list[str]:
    """Split text into clean sentences using standard punctuation boundaries."""
    raw_sentences = re.split(r"(?<=[.!?])\s+|\n\n", unwrap_soft_newlines(text))
    cleaned: list[str] = []
    for s in raw_sentences:
        s_clean = s.strip()
        # Require sentence to have at least 3 words, contain alphanumeric characters, and not be a citation/URL header
        if len(s_clean.split()) >= 3 and any(c.isalnum() for c in s_clean) and not _is_header_noise(s_clean):
            cleaned.append(s_clean)
    return cleaned


def _tokenize_sentence(sentence: str) -> set[str]:
    """Tokenize sentence into normalized content words, stripping stopwords and punctuation."""
    tokens = re.findall(r"\b[a-z]{3,}\b", sentence.lower())
    return {t for t in tokens if t not in STOP_WORDS}


def _compute_sentence_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    """Classical TextRank normalized overlap similarity between two sentences."""
    if not tokens_a or not tokens_b:
        return 0.0
    common = len(tokens_a & tokens_b)
    if common == 0:
        return 0.0
    # Normalized by log lengths as in classical Mihalcea & Tarau (2004) TextRank
    denom = math.log(len(tokens_a) + 1) + math.log(len(tokens_b) + 1)
    if denom <= 0:
        return 0.0
    return common / denom


def run_textrank(
    sentences: list[str],
    *,
    iterations: int = 20,
    damping: float = 0.85,
    top_k: int = 2,
    priority_terms: list[str] | None = None,
) -> list[str]:
    """Compute TextRank scores over sentence graph with strict sentence ceiling to prevent O(S^2) DoS."""
    max_sentences = min(250, max(2, get_settings().max_textrank_sentences))
    if len(sentences) > max_sentences:
        priority_kw = [t.lower() for t in (priority_terms or []) if len(t) >= 3]
        if priority_kw:
            relevant = [s for s in sentences if any(kw in s.lower() for kw in priority_kw)]
            others = [s for s in sentences if not any(kw in s.lower() for kw in priority_kw)]
            sentences = (relevant + others)[:max_sentences]
        else:
            sentences = sentences[:max_sentences]

    n = len(sentences)
    if n <= top_k:
        return sentences

    token_sets = [_tokenize_sentence(s) for s in sentences]

    # Build adjacency matrix
    weights: list[list[float]] = [[0.0] * n for _ in range(n)]
    out_sums: list[float] = [0.0] * n

    for i in range(n):
        for j in range(i + 1, n):
            sim = _compute_sentence_similarity(token_sets[i], token_sets[j])
            if sim > 0:
                weights[i][j] = sim
                weights[j][i] = sim
                out_sums[i] += sim
                out_sums[j] += sim

    # Priority term boost (e.g. concept name keywords)
    priority_keywords = [t.lower() for t in (priority_terms or []) if len(t) >= 3]

    # Initialize scores
    scores = [1.0 / n] * n

    # Power iteration
    for _ in range(iterations):
        next_scores = [0.0] * n
        for i in range(n):
            in_sum = 0.0
            for j in range(n):
                if i != j and out_sums[j] > 0:
                    in_sum += (weights[j][i] / out_sums[j]) * scores[j]
            next_scores[i] = (1.0 - damping) / n + damping * in_sum
        scores = next_scores

    # Relevance boost for sentences directly mentioning priority concept terms
    final_ranked: list[tuple[int, float]] = []
    for i, s in enumerate(sentences):
        s_lower = s.lower()
        boost = 1.0
        if priority_keywords and any(kw in s_lower for kw in priority_keywords):
            boost = 1.35
        final_ranked.append((i, scores[i] * boost))

    # Sort descending by score
    final_ranked.sort(key=lambda x: x[1], reverse=True)
    top_indices = sorted([idx for idx, _ in final_ranked[:top_k]])

    return [sentences[idx] for idx in top_indices]


def build_concept_dossier(
    session: Session, workspace_id: UUID, concept_id: UUID
) -> ConceptDossier:
    """Generate a 2-sentence extractive dossier summary for a concept using classical TextRank."""
    concept = session.scalar(
        select(Concept).where(Concept.id == concept_id, Concept.workspace_id == workspace_id,
                              Concept.document_count > 0, Concept.hidden.is_(False))
    )
    if concept is None:
        raise ValueError(f"Concept {concept_id} not found in workspace {workspace_id}")

    documents = session.execute(
        select(Document, DocumentConcept.aliases)
        .join(DocumentConcept, DocumentConcept.document_id == Document.id)
        .where(Document.workspace_id == workspace_id, DocumentConcept.concept_id == concept_id)
        .order_by(Document.original_filename, Document.id)
    ).all()
    source_filenames = sorted({doc.original_filename for doc, _ in documents})
    passages = passages_by_document(session, workspace_id, [doc.id for doc, _ in documents])
    senses = load_sense_scope(session, workspace_id)

    # Use only sentences that mention the full concept or an observed alias.
    candidates: dict[str, ConceptExcerpt] = {}
    limit_per_document = min(24, max(2, get_settings().max_textrank_sentences))
    for doc, aliases in documents:
        forms = {
            tuple(normalize_word(word) for word in WORD_PATTERN.findall(name))
            for name in (concept.normalized_name, *aliases)
        } - {()}
        widths = {len(form) for form in forms}
        sources = [(p, p.text) for p in passages.get(doc.id, ())] or [(None, doc.extracted_text)]
        collected = 0
        for passage, text in sources:
            if not senses.allows(concept_id, passage.id if passage else None):
                continue
            for sentence in _split_into_sentences(text):
                words = [normalize_word(word) for word in WORD_PATTERN.findall(sentence)]
                if not any(
                    tuple(words[i : i + width]) in forms
                    for width in widths for i in range(len(words) - width + 1)
                ):
                    continue

                quote = " ".join(sentence.split())
                excerpt = quote if len(quote) <= 260 else quote[:257] + "..."
                if excerpt in candidates:
                    continue
                start, end = find_excerpt_offsets(text, quote) if passage else (None, None)
                candidates[excerpt] = ConceptExcerpt(
                    document_id=doc.id,
                    original_filename=doc.original_filename,
                    quote=excerpt,
                    passage_id=passage.id if passage else None,
                    page_number=passage.page_number if passage else None,
                    passage_start=start,
                    passage_end=end,
                    location=passage.location if passage else None,
                )
                collected += 1
                if collected >= limit_per_document:
                    break
            if collected >= limit_per_document:
                break

    if not candidates:
        summary_text = (
            f"{concept.label} is referenced across {concept.document_count} document"
            f"{'s' if concept.document_count != 1 else ''} with a total of "
            f"{concept.total_occurrences} occurrence{'s' if concept.total_occurrences != 1 else ''}."
        )
        return ConceptDossier(
            concept_id=concept.id,
            concept_name=concept.label,
            summary=summary_text,
            key_sentences=[summary_text],
            source_documents=source_filenames,
        )

    # Run TextRank to distill top 2 most representative sentences
    key_sentences = run_textrank(
        list(candidates),
        top_k=2,
        priority_terms=[concept.name],
    )

    summary = " ".join(key_sentences)

    return ConceptDossier(
        concept_id=concept.id,
        concept_name=concept.label,
        summary=summary,
        key_sentences=key_sentences,
        source_documents=source_filenames,
        excerpts=[candidates[sentence] for sentence in key_sentences],
    )
