"""Portable passage indexing and deterministic lexical retrieval."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from unicodedata import category, normalize
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, ConceptAlias, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.search import SearchChunk, SearchTerm
from nodesh_api.schemas.search import SearchHit, SearchPage
from nodesh_api.services.senses import load_sense_scope

MAX_QUERY_CHARS = 160
CHUNK_CHARS = 1200
QUOTE_CHARS = 320


@dataclass(frozen=True, slots=True)
class Token:
    value: str
    start: int
    end: int


def tokenize(text: str) -> list[Token]:
    """Normalize tokens while keeping offsets in the unmodified source."""
    tokens: list[Token] = []
    cursor = 0
    while cursor < len(text):
        start = cursor
        cursor += 1
        if not text[start].isalnum():
            continue
        while cursor < len(text):
            character = text[cursor]
            if character.isalnum() or category(character).startswith("M"):
                cursor += 1
            elif character == "." and cursor + 1 < len(text) and text[cursor + 1].isalnum():
                cursor += 1
            else:
                break
        if text.startswith("++", cursor):
            cursor += 2
        elif text.startswith("#", cursor):
            cursor += 1
        value = normalize("NFKC", normalize("NFKC", text[start:cursor]).casefold())
        tokens.append(Token(value, start, cursor))
    return tokens


def token_values(text: str) -> tuple[str, ...]:
    return tuple(token.value for token in tokenize(text))


def chunk_source(text: str) -> Iterator[tuple[int, str, set[str]]]:
    tokens = tokenize(text)
    starts = [token.start for token in tokens]
    ends = [token.end for token in tokens]
    first = 0
    while first < len(tokens):
        start = starts[first]
        boundary = start + CHUNK_CHARS
        stop = bisect_right(ends, boundary, lo=first)
        if stop == first:
            first += 1
            continue
        next_start = starts[stop] if stop < len(tokens) else len(text)
        end = min(boundary, next_start)
        terms = {token.value for token in tokens[first:stop] if len(token.value) <= 512}
        if terms:
            yield start, text[start:end].rstrip(), terms
        if stop == len(tokens):
            break
        first = bisect_left(starts, end - MAX_QUERY_CHARS, lo=first + 1, hi=stop)


@dataclass(frozen=True)
class PreparedSearchIndex:
    chunks: list[dict]
    postings: list[dict]


def prepare_search_index(document_id: UUID, extracted_text: str, passages: list[DocumentPassage]) -> PreparedSearchIndex:
    sources = [(passage.id, passage.text) for passage in passages] or [(None, extracted_text)]
    chunks = []
    postings = []
    for passage_id, text in sources:
        for source_start, chunk_text, terms in chunk_source(text):
            chunk_id = uuid4()
            chunks.append({
                "id": chunk_id, "document_id": document_id, "passage_id": passage_id,
                "ordinal": len(chunks), "source_start": source_start, "text": chunk_text,
            })
            postings.extend({"chunk_id": chunk_id, "term": term} for term in terms)
    return PreparedSearchIndex(chunks, postings)


def replace_search_index(
    session: Session, document: Document, passages: list[DocumentPassage], *, prepared: PreparedSearchIndex | None = None,
) -> None:
    if document.search_indexed:
        session.execute(delete(SearchChunk).where(SearchChunk.document_id == document.id))
    index = prepared if prepared is not None else prepare_search_index(document.id, document.extracted_text, passages)
    if index.chunks:
        session.execute(insert(SearchChunk), index.chunks)
        session.execute(insert(SearchTerm), index.postings)
    document.search_indexed = True


def phrase_positions(values: tuple[str, ...], phrase: tuple[str, ...]) -> list[int]:
    return [
        index for index, value in enumerate(values)
        if value == phrase[0] and values[index:index + len(phrase)] == phrase
    ]


def approved_variants(session: Session, workspace_id: UUID, query: tuple[str, ...]) -> list[tuple[str, ...]]:
    families: dict[UUID, set[tuple[str, ...]]] = defaultdict(set)
    rows = session.execute(
        select(Concept.id, Concept.normalized_name, Concept.display_name, ConceptAlias.normalized_alias)
        .outerjoin(ConceptAlias, (ConceptAlias.concept_id == Concept.id) & (ConceptAlias.workspace_id == workspace_id))
        .where(Concept.workspace_id == workspace_id, Concept.hidden.is_(False), Concept.sense_parent_id.is_(None),
               Concept.display_name.is_not(None) | ConceptAlias.normalized_alias.is_not(None))
    )
    for concept_id, canonical, label, alias in rows:
        families[concept_id].update(token_values(form) for form in (canonical, label, alias) if form)
    variants: set[tuple[str, ...]] = set()
    for forms in families.values():
        forms.discard(())
        for form in forms:
            for start in phrase_positions(query, form):
                for alternative in forms - {form}:
                    variants.add(query[:start] + alternative + query[start + len(form):])
    return sorted(variants)[:32]


@dataclass(frozen=True, slots=True)
class Match:
    chunk: SearchChunk
    filename: str
    page: int | None
    spans: list[tuple[int, int]]
    score: tuple[int, int, int]


def rank_chunk(
    chunk: SearchChunk, filename: str, page: int | None,
    query: tuple[str, ...], variants: list[tuple[str, ...]],
) -> Match:
    tokens = tokenize(chunk.text)
    values = tuple(token.value for token in tokens)
    counts = Counter(values)
    query_terms = set(query)
    coverage = len(query_terms & counts.keys())
    frequency = sum(counts[term] for term in query_terms)
    if positions := phrase_positions(values, query):
        start = positions[0]
        return Match(chunk, filename, page, [(tokens[start].start, tokens[start + len(query) - 1].end)],
                     (3, coverage, frequency))
    alias_matches = [
        (start, len(phrase)) for phrase in variants for start in phrase_positions(values, phrase)
    ]
    if alias_matches:
        start, width = min(alias_matches, key=lambda item: (item[0], -item[1]))
        return Match(chunk, filename, page, [(tokens[start].start, tokens[start + width - 1].end)],
                     (2, coverage, frequency))
    spans = [(token.start, token.end) for token in tokens if token.value in query_terms]
    return Match(chunk, filename, page, spans, (int(coverage == len(query_terms)), coverage, frequency))


def format_hits(session: Session, matches: list[Match], workspace_id: UUID) -> list[SearchHit]:
    if not matches:
        return []
    concept_forms: dict[UUID, list[tuple[UUID, list[tuple[str, ...]]]]] = defaultdict(list)
    for document_id, concept_id, name, aliases in session.execute(
        select(DocumentConcept.document_id, Concept.id, Concept.normalized_name, DocumentConcept.aliases)
        .join(Concept, Concept.id == DocumentConcept.concept_id)
        .where(Concept.workspace_id == workspace_id, Concept.hidden.is_(False),
               DocumentConcept.document_id.in_({match.chunk.document_id for match in matches}))
        .order_by(DocumentConcept.score.desc(), Concept.normalized_name)
    ):
        concept_forms[document_id].append((concept_id, [token_values(form) for form in (name, *aliases)]))

    locations = {identifier: location for identifier, location in session.execute(
        select(DocumentPassage.id, DocumentPassage.location)
        .where(DocumentPassage.id.in_({match.chunk.passage_id for match in matches if match.chunk.passage_id is not None}))
    )}
    senses = load_sense_scope(session, workspace_id)
    hits = []
    for match in matches:
        chunk = match.chunk
        start, end = match.spans[0]
        left = max(0, start - 80, min(start, end - QUOTE_CHARS))
        right = min(len(chunk.text), left + QUOTE_CHARS)
        quote = chunk.text[left:right]
        values = token_values(quote)
        hits.append(SearchHit(
            document_id=chunk.document_id, original_filename=match.filename, chunk_id=chunk.id,
            passage_id=chunk.passage_id, page_number=match.page, quote=quote,
            quote_start=chunk.source_start + left,
            location=locations.get(chunk.passage_id),
            match_offsets=[(max(a, left) - left, min(b, right) - left) for a, b in match.spans if a < right and b > left],
            concept_ids=[
                concept_id for concept_id, forms in concept_forms[chunk.document_id]
                if senses.allows(concept_id, chunk.passage_id)
                and any(form and phrase_positions(values, form) for form in forms)
            ][:3],
        ))
    return hits


def search_passages(
    session: Session, workspace_id: UUID, query: tuple[str, ...],
    document_ids: list[UUID] | None, limit: int, offset: int,
) -> SearchPage:
    variants = approved_variants(session, workspace_id, query)
    named_senses = {sense.id for sense in session.scalars(
        select(Concept).where(Concept.workspace_id == workspace_id, Concept.sense_parent_id.is_not(None),
                              Concept.hidden.is_(False), Concept.document_count > 0)
    ) if token_values(sense.label) == query}
    sense_passages = {}
    if named_senses:
        scope = load_sense_scope(session, workspace_id)
        assignments = [item for items in scope.by_document.values() for item in items if item.sense_id in named_senses]
        selected = session.scalars(select(DocumentPassage).where(
            DocumentPassage.id.in_({item.passage_id for item in assignments}),
        ))
        sense_passages = {passage.id: passage.text for passage in selected}
        variants = sorted({token_values(sense_passages[item.passage_id][start:end])
                           for item in assignments for start, end in item.spans} - {()})
    terms = {term for term in (*query, *(form[0] for form in variants)) if len(term) <= 512}
    candidate = select(SearchTerm.chunk_id).where(SearchTerm.chunk_id == SearchChunk.id, SearchTerm.term.in_(terms))
    statement = (
        select(SearchChunk, Document.original_filename, DocumentPassage.page_number)
        .join(Document, Document.id == SearchChunk.document_id)
        .outerjoin(DocumentPassage, DocumentPassage.id == SearchChunk.passage_id)
        .where(Document.workspace_id == workspace_id, candidate.exists())
    )
    if document_ids is not None:
        statement = statement.where(Document.id.in_(document_ids))
    if named_senses:
        statement = statement.where(SearchChunk.passage_id.in_(sense_passages))
    matches = []
    for chunk, filename, page in session.execute(statement).yield_per(128):
        match = rank_chunk(chunk, filename, page, query, variants)
        if match.spans:
            matches.append(match)
    matches.sort(key=lambda match: (
        *(-part for part in match.score), match.filename.casefold(), match.chunk.document_id,
        match.page or 0, match.chunk.ordinal,
    ))
    unique = {}
    for match in matches:
        key = (match.chunk.document_id, match.chunk.passage_id, match.chunk.source_start + match.spans[0][0])
        unique.setdefault(key, match)
    page = list(unique.values())[offset:offset + limit]
    return SearchPage(
        results=format_hits(session, page, workspace_id), total=len(unique),
        next_offset=offset + limit if offset + limit < len(unique) else None,
    )
