"""Deterministic keyword and repeated-phrase extraction with TF-IDF scoring."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
import re

WORD_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_'-]*(?:\.[A-Za-z0-9][A-Za-z0-9_'-]*)*(?:\+\+|#)?")
CLAUSE_SPLIT_PATTERN = re.compile(r"[\n\r,;:?!|/•()\[\]\"«»—–]+|\.(?![A-Za-z0-9])|\s+[-*]\s+")
MARKDOWN_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)\s*$", re.M)
ACRONYM_DEFINITION = re.compile(r"([A-Za-z][A-Za-z0-9 -]{1,120}?)\s*\(([A-Z][A-Z0-9]{1,7})\)")

KNOWN_ACRONYMS = {
    "ai", "ml", "dl", "nlp", "ui", "ux", "ci", "cd", "qa", "os", "ip", "db",
    "vr", "ar", "rl", "nn", "cv", "llm", "api", "sql", "hr", "tfidf", "bert",
    "ner", "iot", "gpu", "cpu", "ram", "gui", "cli", "svm", "knn", "rnn", "cnn",
    "lstm", "gru", "gan", "rag",
}

STOP_WORDS = {
    "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at",
    "be", "because", "been", "being", "between", "but", "by", "can", "could", "did",
    "do", "does", "each", "for", "from", "had", "has", "have", "he", "her", "here",
    "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just",
    "may", "more", "most", "my", "no", "not", "of", "on", "one", "only", "or", "our",
    "out", "over", "she", "so", "some", "such", "than", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "those", "through", "to", "too", "under",
    "up", "use", "used", "using", "very", "was", "we", "were", "what", "when", "which",
    "who", "will", "with", "would", "you", "your",
    # Extended stop words
    "however", "therefore", "thus", "often", "still", "rather", "already", "either",
    "neither", "whether", "another", "every", "both", "many", "much", "own", "other",
    "same", "new", "first", "last", "long", "great", "little", "right", "well", "even",
    "back", "should", "need", "must", "might", "get", "got", "make", "made", "take",
    "give", "come", "want", "seem", "keep", "let", "say", "said", "tell", "thing",
    "way", "day", "time", "year", "work", "connect", "connects", "support", "supports",
    "map", "maps", "link", "links", "build", "built", "develop", "developed", "create", "created",
    # Relational verbs & predicates (should not form noun-phrase concepts)
    "utilize", "utilizes", "utilized", "utilizing",
    "power", "powers", "powered", "powering",
    "produce", "produces", "produced", "producing",
    "generate", "generates", "generated", "generating",
    "extract", "extracts", "extracted", "extracting",
    "improve", "improves", "improved", "improving",
    "optimize", "optimizes", "optimized", "optimizing",
    "enhance", "enhances", "enhanced", "enhancing",
    "accelerate", "accelerates", "accelerated", "accelerating",
    "include", "includes", "included", "including",
    "consist", "consists", "consisted", "consisting",
    "contain", "contains", "contained", "containing",
    "enable", "enables", "enabled", "enabling",
    "provide", "provides", "provided", "providing",
    "require", "requires", "required", "requiring",
    "lead", "leads", "led", "leading",
    "cause", "causes", "caused", "causing",
    "allow", "allows", "allowed", "allowing",
    "serve", "serves", "served", "serving",
    "integrate", "integrates", "integrated", "integrating",
    "deploy", "deploys", "deployed", "deploying",
    "execute", "executes", "executed", "executing",
    "implement", "implements", "implemented", "implementing",
    "evaluate", "evaluates", "evaluated", "evaluating",
    "benchmark", "benchmarks", "benchmarked", "benchmarking",
    "measure", "measures", "measured", "measuring",
    "compare", "compares", "compared", "comparing",
    "analyze", "analyzes", "analyzed", "analyzing",
    "uses", "run", "runs", "running",
    "apply", "applies", "applied", "applying",
    "depend", "depends", "depended", "depending",
    "relate", "relates", "related", "relating",
    "belong", "belongs", "belonged", "belonging",
    "associate", "associates", "associated", "associating",
    "part", "parts", "type", "types", "kind", "kinds",
    # Tabular and CSV boilerplate tokens
    "field", "fields", "column", "columns", "row", "rows", "record", "records",
    "header", "headers", "attribute", "attributes", "entry", "entries", "item", "items",
    # Academic & publication metadata
    "issn", "isbn", "doi", "volume", "issue", "vol", "no", "pp", "page", "pages",
    "journal", "published", "conference", "proceedings", "publisher", "editor",
    "editorial", "review", "paper", "article", "author", "authors", "copyright",
    "rights", "reserved", "impact", "factor", "sjif", "ugc", "index", "indexed",
    "citation", "citations", "et", "al", "figure", "fig", "table", "tab", "section", "sec",
    # Web & protocol tokens
    "http", "https", "www", "com", "org", "net", "edu", "gov", "io", "html", "url", "link",
    "ijsrem", "ijrem",
    # Publication months
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december",
    # Administrative & boilerplate resume words
    "cgpa", "semester", "curriculum", "vitae", "resume", "declaration", "hobbies",
    "dob", "sinhgad", "secondary",
}


@dataclass(frozen=True)
class ConceptCandidate:
    name: str
    normalized_name: str
    occurrence_count: int
    score: float
    tfidf_score: float = 0.0


@dataclass(frozen=True)
class ConceptProfile:
    candidates: list[ConceptCandidate]
    headings: list[str]
    surface_names: dict[str, str]
    terms: dict[str, int]
    block_frequencies: dict[str, int]
    block_count: int
    definitions: dict[str, list[str]]
    uppercase_terms: list[str]

    @classmethod
    def from_cache(cls, profile: dict) -> "ConceptProfile":
        return cls(**{**profile, "candidates": [ConceptCandidate(**item) for item in profile["candidates"]]})


def normalize_word(word: str) -> str:
    normalized = word.lower().strip("'-_")
    if normalized.endswith("'s"):
        normalized = normalized[:-2]
    if normalized.isalpha() and normalized.endswith("s") and len(normalized) > 4 and normalized not in KNOWN_ACRONYMS:
        return normalized[:-1]
    return normalized


def is_meaningful(word: str) -> bool:
    if not word or word in STOP_WORDS or word.isnumeric():
        return False
    if word in KNOWN_ACRONYMS:
        return True
    return word == "c#" or len(word) >= 3


def unwrap_soft_newlines(text: str) -> str:
    """Unwrap soft newlines within paragraphs while keeping bullet points and paragraph breaks."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = MARKDOWN_HEADING.sub(r"\n\n\1\n\n", normalized)
    paragraphs = re.split(r"\n\s*\n+", normalized)
    unwrapped_paras: list[str] = []
    for p in paragraphs:
        lines = [line.strip() for line in p.split("\n") if line.strip()]
        if any(re.match(r"^[-*•\d+.]\s+", line) for line in lines):
            unwrapped_paras.append("\n".join(lines))
        else:
            unwrapped_paras.append(" ".join(lines))
    return "\n\n".join(unwrapped_paras)


def extract_context_blocks(text: str) -> list[str]:
    """Break text into contextual chunks (paragraphs, bullet points, or sliding windows)."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_blocks = [block.strip() for block in re.split(r"\n\s*\n+", cleaned) if block.strip()]
    if not raw_blocks:
        return [text] if text.strip() else []

    blocks: list[str] = []
    for block in raw_blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if len(lines) > 1 and any(re.match(r"^[-*•\d+.]\s+", line) for line in lines):
            blocks.extend(lines)
        else:
            words = block.split()
            if len(words) > 80:
                sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", block) if s.strip()]
                chunk: list[str] = []
                chunk_len = 0
                for s in sentences:
                    s_words = len(s.split())
                    if chunk_len + s_words > 50 and chunk:
                        blocks.append(" ".join(chunk))
                        chunk = [s]
                        chunk_len = s_words
                    else:
                        chunk.append(s)
                        chunk_len += s_words
                if chunk:
                    blocks.append(" ".join(chunk))
            else:
                blocks.append(block)
    return blocks


def compute_tf(count: int) -> float:
    return 1.0 + math.log(count) if count > 0 else 0.0


def compute_idf(doc_freq: int, total_docs: int) -> float:
    """Okapi BM25 smoothed IDF to properly penalize ubiquitous terms."""
    val = (total_docs - doc_freq + 0.5) / (doc_freq + 0.5)
    return math.log(max(val, 0.0) + 1.0) + 0.05


def term_counts(text: str, max_width: int = 3) -> Counter[str]:
    counts: Counter[str] = Counter()
    for clause in CLAUSE_SPLIT_PATTERN.split(text):
        words = [normalize_word(word) for word in WORD_PATTERN.findall(clause)]
        for width in range(1, min(max_width, len(words)) + 1):
            counts.update(" ".join(words[i : i + width]) for i in range(len(words) - width + 1))
    return counts


def explicit_expansions(text: str) -> dict[str, set[str]]:
    """Recognize definitions whose initials explicitly match the parenthesized acronym."""
    expansions: dict[str, set[str]] = defaultdict(set)
    for phrase, acronym in ACRONYM_DEFINITION.findall(unwrap_soft_newlines(text)):
        words = WORD_PATTERN.findall(phrase)
        for width in range(2, min(len(words), len(acronym)) + 1):
            suffix = words[-width:]
            initials = "".join(part[0].upper() for word in suffix for part in word.split("-") if part)
            if acronym == initials:
                expansions[acronym.lower()].add(" ".join(normalize_word(word) for word in suffix))
                break
    return expansions


def build_concept_profile(text: str) -> ConceptProfile:
    """Record source-local candidates and statistics for subsequent corpus ranking."""
    unwrapped = unwrap_soft_newlines(text)
    clauses = [c.strip() for c in CLAUSE_SPLIT_PATTERN.split(unwrapped) if c.strip()]

    word_counts: Counter[str] = Counter()
    phrase_counts: Counter[str] = Counter()
    trigram_counts: Counter[str] = Counter()
    surface_forms: dict[str, Counter[str]] = defaultdict(Counter)
    headings = {term for heading in MARKDOWN_HEADING.findall(text) for term in term_counts(heading)}

    for clause in clauses:
        raw_tokens = WORD_PATTERN.findall(clause)
        normalized = [normalize_word(word) for word in raw_tokens]
        content_tokens = [word if is_meaningful(word) else None for word in normalized]

        for i, token in enumerate(content_tokens):
            if token is not None:
                word_counts[token] += 1
                if any(symbol in token for symbol in (".", "+", "#")):
                    surface_forms[token][raw_tokens[i]] += 1
            if i + 1 < len(content_tokens) and token is not None and content_tokens[i + 1] is not None:
                phrase_counts[f"{token} {content_tokens[i + 1]}"] += 1
            if (
                i + 2 < len(content_tokens)
                and token is not None
                and content_tokens[i + 1] is not None
                and content_tokens[i + 2] is not None
            ):
                trigram_counts[f"{token} {content_tokens[i + 1]} {content_tokens[i + 2]}"] += 1

    # Trigram candidates (count >= 2)
    candidate_dict: dict[str, tuple[int, float]] = {
        tg: (count, float(count * 5))
        for tg, count in trigram_counts.items()
        if count >= 2
    }

    trigram_components: dict[str, set[int]] = defaultdict(set)
    for phrase, (count, _) in candidate_dict.items():
        first, middle, last = phrase.split()
        trigram_components[f"{first} {middle}"].add(count)
        trigram_components[f"{middle} {last}"].add(count)

    # Bigram candidates (count >= 2) with subsumption check against trigrams
    for bg, count in phrase_counts.items():
        if count >= 2 and not any(abs(tg_count - count) <= 1 for tg_count in trigram_components[bg]):
            candidate_dict[bg] = (count, float(count * 3))

    # Unigram candidates with subsumption check against multi-word phrases
    phrase_components: dict[str, set[int]] = defaultdict(set)
    for phrase, (count, _) in candidate_dict.items():
        for word in phrase.split():
            phrase_components[word].add(count)
    for ug, count in word_counts.items():
        if not any(abs(p_count - count) <= 1 for p_count in phrase_components[ug]):
            candidate_dict[ug] = (count, float(count))

    surface_names = {word: forms.most_common(1)[0][0] for word, forms in surface_forms.items()}
    blocks = extract_context_blocks(unwrapped)
    block_frequencies: Counter[str] = Counter()
    for block in blocks:
        block_frequencies.update(term_counts(block).keys())
    return ConceptProfile(
        candidates=[ConceptCandidate(surface_names.get(name, name), name, count, score)
                    for name, (count, score) in candidate_dict.items()],
        headings=sorted(headings), surface_names=surface_names, terms=dict(term_counts(unwrapped)),
        block_frequencies=dict(block_frequencies), block_count=max(len(blocks), 1),
        definitions={name: sorted(values) for name, values in explicit_expansions(text).items()},
        uppercase_terms=sorted({token.lower() for token in WORD_PATTERN.findall(text) if token.isupper()}),
    )


def extract_concepts(
    text: str,
    *,
    limit: int | None = 20,
    corpus_texts: list[str] | None = None,
    use_tfidf: bool = False,
    document_frequencies: Mapping[str, int] | None = None,
    corpus_size: int = 0,
    preferred_terms: set[str] | None = None,
    profile: ConceptProfile | None = None,
) -> list[ConceptCandidate]:
    """Rank source candidates using the current workspace corpus and aliases."""
    profile = profile if profile is not None else build_concept_profile(text)
    candidates = list(profile.candidates)
    headings = set(profile.headings)
    preferred_terms = preferred_terms or set()
    emphasized = preferred_terms | {
        term for term in headings if all(is_meaningful(word) for word in term.split())
    }
    if emphasized:
        max_width = max(len(term.split()) for term in emphasized)
        counts = term_counts(unwrap_soft_newlines(text), max_width) if max_width > 3 else profile.terms
        present = {candidate.normalized_name for candidate in candidates}
        for term in sorted(emphasized):
            count = counts.get(term, 0)
            if count and term not in present:
                weight = {1: 1, 2: 3}.get(len(term.split()), 5)
                candidates.append(ConceptCandidate(profile.surface_names.get(term, term), term, count, float(count * weight)))

    if use_tfidf:
        max_width = max((len(candidate.normalized_name.split()) for candidate in candidates), default=1)
        block_frequencies = profile.block_frequencies
        if max_width > 3:
            expanded_frequencies: Counter[str] = Counter()
            for block in extract_context_blocks(unwrap_soft_newlines(text)):
                expanded_frequencies.update(term_counts(block, max_width).keys())
            block_frequencies = expanded_frequencies
        if document_frequencies is None and corpus_texts:
            frequencies: Counter[str] = Counter()
            for doc in corpus_texts:
                frequencies.update(term_counts(unwrap_soft_newlines(doc), max_width).keys())
            document_frequencies, corpus_size = frequencies, len(corpus_texts)

        scored_candidates: list[ConceptCandidate] = []
        for candidate in candidates:
            c_words = candidate.normalized_name.split()
            block_df = block_frequencies.get(candidate.normalized_name, 0)
            block_idf = compute_idf(block_df, profile.block_count)
            tf = compute_tf(candidate.occurrence_count)

            phrase_words = len(c_words)
            phrase_boost = 1.8 if phrase_words >= 3 else (1.4 if phrase_words == 2 else 1.0)

            corpus_idf = 1.0
            if document_frequencies is not None and corpus_size > 1:
                corpus_df = document_frequencies.get(candidate.normalized_name, 0)
                corpus_idf = math.log(1.0 + (corpus_size / (1.0 + corpus_df))) + 0.5

            heading_boost = 1.45 if candidate.normalized_name in headings else 1.0
            definition_boost = 1.2 if candidate.normalized_name in preferred_terms else 1.0
            tfidf = round(tf * block_idf * corpus_idf * phrase_boost * heading_boost * definition_boost, 3)
            scored_candidates.append(replace(candidate, tfidf_score=tfidf))
        candidates = scored_candidates
        candidates.sort(
            key=lambda c: (-c.tfidf_score, -c.score, -c.occurrence_count, c.name)
        )
    else:
        # Default frequency-based ranking for baseline consistency
        candidates.sort(
            key=lambda candidate: (-candidate.score, -candidate.occurrence_count, candidate.name)
        )

    # Deduplicate: remove single-word concepts that are component words
    # of a higher-scoring multi-word phrase
    phrase_components: set[str] = set()
    deduped: list[ConceptCandidate] = []
    for candidate in candidates:
        if " " in candidate.normalized_name:
            phrase_components.update(candidate.normalized_name.split())
            deduped.append(candidate)
        else:
            if candidate.normalized_name not in phrase_components or candidate.normalized_name in preferred_terms:
                deduped.append(candidate)

    return deduped[:limit]
