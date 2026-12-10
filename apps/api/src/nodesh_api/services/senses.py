"""Resolve confirmed mentions while leaving unassigned occurrences on the original concept."""

from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.graph_edit import ConceptSensePassage
from nodesh_api.services.concept_extraction import WORD_PATTERN, normalize_word


def normalized_form(text: str) -> tuple[str, ...]:
    return tuple(normalize_word(word) for word in WORD_PATTERN.findall(text))


def mention_spans(text: str, names: set[str]) -> list[list[int]]:
    forms = {normalized_form(name) for name in names} - {()}
    widths = sorted({len(form) for form in forms}, reverse=True)
    tokens = list(WORD_PATTERN.finditer(text))
    words = tuple(normalize_word(token.group()) for token in tokens)
    spans = []
    index = 0
    while index < len(words):
        match = next((width for width in widths if words[index:index + width] in forms
                      and index + width <= len(words)
                      and all(not text[left.end():right.start()].strip()
                              for left, right in zip(tokens[index:index + width - 1], tokens[index + 1:index + width]))), None)
        if match is None:
            index += 1
            continue
        spans.append([tokens[index].start(), tokens[index + match - 1].end()])
        index += match
    return spans


@dataclass(frozen=True)
class SenseAssignment:
    passage_id: UUID
    document_id: UUID
    source_id: UUID
    source_name: str
    sense_id: UUID
    spans: list[list[int]]


@dataclass
class SenseScope:
    by_document: dict[UUID, list[SenseAssignment]] = field(default_factory=lambda: defaultdict(list))
    excluded: set[tuple[UUID, UUID]] = field(default_factory=set)
    included: dict[UUID, set[UUID]] = field(default_factory=lambda: defaultdict(set))

    def allows(self, concept_id: UUID, passage_id: UUID | None) -> bool:
        if passage_id is None:
            return concept_id not in self.included
        if concept_id in self.included:
            return passage_id in self.included[concept_id]
        return (concept_id, passage_id) not in self.excluded

    def add(self, assignment: SenseAssignment) -> None:
        self.by_document[assignment.document_id].append(assignment)
        self.excluded.add((assignment.source_id, assignment.passage_id))
        self.included[assignment.sense_id].add(assignment.passage_id)


def load_sense_scope(session: Session, workspace_id: UUID) -> SenseScope:
    scope = SenseScope()
    rows = session.execute(
        select(ConceptSensePassage, DocumentPassage.document_id, Concept.normalized_name)
        .join(DocumentPassage, DocumentPassage.id == ConceptSensePassage.passage_id)
        .join(Document, Document.id == DocumentPassage.document_id)
        .join(Concept, Concept.id == ConceptSensePassage.source_concept_id)
        .where(Document.workspace_id == workspace_id, Concept.workspace_id == workspace_id)
        .order_by(DocumentPassage.ordinal, ConceptSensePassage.sense_concept_id)
    )
    for item, document_id, name in rows:
        scope.add(SenseAssignment(item.passage_id, document_id, item.source_concept_id, name, item.sense_concept_id, item.spans))
    return scope


def apply_sense_assignments(document_id: UUID, passages: list[DocumentPassage], links: list[DocumentConcept],
                            names: dict[UUID, str], scope: SenseScope) -> None:
    assignments = scope.by_document.get(document_id)
    if not assignments:
        return
    by_id = {passage.id: passage for passage in passages}
    by_concept = {link.concept_id: link for link in links}
    moved: dict[UUID, int] = defaultdict(int)
    senses = {}
    for item in assignments:
        if (passage := by_id.get(item.passage_id)) is None:
            continue
        parent = by_concept.get(item.source_id)
        count = len(item.spans)
        moved[item.source_id] += count
        names[item.sense_id] = item.source_name
        if item.sense_id not in senses:
            senses[item.sense_id] = DocumentConcept(
                document_id=document_id, concept_id=item.sense_id, occurrence_count=0,
                score=parent.score if parent else 1, tfidf_score=parent.tfidf_score if parent else 0,
                aliases=[item.source_name],
            )
        link = senses[item.sense_id]
        link.occurrence_count += count
        forms = {" ".join(normalized_form(passage.text[start:end])) for start, end in item.spans}
        link.aliases = sorted(set(link.aliases) | (forms - {""}))
    for source_id, count in moved.items():
        if (parent := by_concept.get(source_id)) is not None:
            parent.occurrence_count = max(0, parent.occurrence_count - count)
    links[:] = [link for link in links if link.occurrence_count] + list(senses.values())
