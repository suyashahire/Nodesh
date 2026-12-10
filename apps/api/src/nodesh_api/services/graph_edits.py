"""Preview, apply, and undo changes without overwriting source evidence."""

from dataclasses import dataclass
import re
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nodesh_api.models.concept import Concept, DocumentConcept
from nodesh_api.models.document import Document, DocumentPassage
from nodesh_api.models.graph_edit import ConceptSensePassage, GraphEdit
from nodesh_api.models.relationship import ConceptRelationship, RelationshipEvidence, visible_relationship
from nodesh_api.models.workspace import Workspace, utc_now
from nodesh_api.schemas.graph_edit import (
    EditRevision, EditSummary, GraphEditAction, GraphEditPreview, GraphEditState, MentionPage, MentionPassage,
)
from nodesh_api.services.analysis_queue import publish_edit_revision
from nodesh_api.services.concepts import analyze_workspace
from nodesh_api.services.relationships import extract_workspace_relationships
from nodesh_api.services.senses import mention_spans


class EditRejected(ValueError):
    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.status = status


def verify_revision(workspace: Workspace, revision: EditRevision) -> None:
    if (workspace.input_revision, workspace.graph_revision) != (revision.input_revision, revision.graph_revision):
        raise EditRejected("The workspace changed. Refresh and preview the edit again.", 409)


def latest_edit(session: Session, workspace_id: UUID) -> GraphEdit | None:
    return session.scalar(select(GraphEdit).where(GraphEdit.workspace_id == workspace_id, GraphEdit.undone_at.is_(None))
                          .order_by(GraphEdit.graph_revision.desc()).limit(1))


def edit_state(session: Session, workspace: Workspace) -> GraphEditState:
    latest = latest_edit(session, workspace.id)
    return GraphEditState(input_revision=workspace.input_revision, graph_revision=workspace.graph_revision,
                          latest=EditSummary(id=latest.id, kind=latest.kind, label=latest.label) if latest else None)


def visible_concept(session: Session, workspace_id: UUID, concept_id: UUID) -> Concept:
    concept = session.get(Concept, concept_id)
    if concept is None or concept.workspace_id != workspace_id or concept.hidden or not concept.document_count:
        raise EditRejected("Concept not found", 404)
    return concept


def unassigned_passages(session: Session, concept: Concept, ids: list[UUID] | None = None):
    take = select(ConceptSensePassage.passage_id).where(ConceptSensePassage.source_concept_id == concept.id)
    query = (select(DocumentPassage, Document.original_filename, DocumentConcept.aliases)
             .join(Document, Document.id == DocumentPassage.document_id)
             .join(DocumentConcept, DocumentConcept.document_id == Document.id)
             .where(Document.workspace_id == concept.workspace_id, DocumentConcept.concept_id == concept.id,
                    DocumentPassage.id.not_in(take))
             .order_by(Document.original_filename, Document.id, DocumentPassage.ordinal))
    if ids is not None:
        query = query.where(DocumentPassage.id.in_(ids))
    for passage, filename, aliases in session.execute(query).yield_per(64):
        if spans := mention_spans(passage.text, {concept.normalized_name, *aliases}):
            yield passage, filename, spans


def mention_passages(session: Session, workspace_id: UUID, concept_id: UUID, offset: int, limit: int) -> MentionPage:
    concept = visible_concept(session, workspace_id, concept_id)
    if concept.sense_parent_id is not None:
        raise EditRejected("Select the original concept to assign another sense")
    found = []
    for index, (passage, filename, spans) in enumerate(unassigned_passages(session, concept)):
        if index < offset:
            continue
        if len(found) == limit:
            return MentionPage(passages=found, next_offset=offset + limit)
        start, end = spans[0]
        quote = passage.text[max(0, start - 90):max(start + 240, end)]
        found.append(MentionPassage(
            document_id=passage.document_id, original_filename=filename, quote=quote, passage_id=passage.id,
            page_number=passage.page_number, passage_start=start, passage_end=end, location=passage.location, count=len(spans),
        ))
    return MentionPage(passages=found, next_offset=None)


@dataclass
class PreparedEdit:
    target: Concept | ConceptRelationship
    value: str
    preview: GraphEditPreview
    assignments: list[tuple[DocumentPassage, list[list[int]]]]


def prepare_edit(session: Session, workspace: Workspace, action: GraphEditAction) -> PreparedEdit:
    value = " ".join((action.value or "").split())
    assignments = []
    mention_count = None
    if action.kind in {"dismiss", "correct_relationship"}:
        target = session.scalar(select(ConceptRelationship).where(ConceptRelationship.id == action.target_id,
                                                                  ConceptRelationship.workspace_id == workspace.id,
                                                                  visible_relationship()))
        if target is None:
            raise EditRejected("Relationship not found", 404)
        direction = f"{target.source_concept.label} → {target.target_concept.label}"
        if action.kind == "correct_relationship":
            value = re.sub(r"[\s-]+", "_", value.casefold())
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", value) or value == target.predicate:
                raise EditRejected("Enter a different relationship type with up to 32 lowercase letters, digits, or underscores")
            summary = f"Change {direction} from {target.predicate.replace('_', ' ')} to {value.replace('_', ' ')}"
        else:
            summary = f"Dismiss relationship {direction}"
        document_count, edge_count = target.document_count, 1
    else:
        target = visible_concept(session, workspace.id, action.target_id)
        edges = select(ConceptRelationship.id).where(
            ConceptRelationship.workspace_id == workspace.id, visible_relationship(),
            (ConceptRelationship.source_concept_id == target.id) | (ConceptRelationship.target_concept_id == target.id),
        )
        document_count = target.document_count
        if action.kind == "split":
            if target.sense_parent_id is not None:
                raise EditRejected("Select the original concept to assign another sense")
            if value.casefold() == target.label.casefold():
                raise EditRejected("Give the new sense a distinct label")
            assignments = [(passage, spans) for passage, _, spans in unassigned_passages(session, target, action.passage_ids)]
            if len(assignments) != len(action.passage_ids):
                raise EditRejected("Some selected passages no longer have unassigned mentions of this concept", 409)
            documents = {passage.document_id for passage, _ in assignments}
            edges = edges.join(RelationshipEvidence, RelationshipEvidence.relationship_id == ConceptRelationship.id).where(
                RelationshipEvidence.document_id.in_(documents)
            ).distinct()
            document_count = len(documents)
            mention_count = sum(len(spans) for _, spans in assignments)
            summary = f"Assign mentions of {target.label} to {value}"
        elif action.kind == "rename":
            if value == target.label:
                raise EditRejected("Enter a different label")
            summary = f"Rename {target.label} to {value}"
        else:
            summary = f"Hide {target.label} and its connections"
        edge_count = session.scalar(select(func.count()).select_from(edges.subquery())) or 0
    return PreparedEdit(target, value, GraphEditPreview(
        input_revision=workspace.input_revision, graph_revision=workspace.graph_revision, summary=summary,
        document_count=document_count, relationship_count=edge_count, mention_count=mention_count,
    ), assignments)


def rebuild_senses(session: Session, workspace: Workspace) -> None:
    session.flush()
    analyze_workspace(session, workspace.id, limit=workspace.concept_limit)
    extract_workspace_relationships(session, workspace.id)


def apply_graph_edit(session: Session, workspace: Workspace, action: GraphEditAction) -> GraphEditState:
    prepared = prepare_edit(session, workspace, action)
    target = prepared.target
    if action.kind == "split":
        child_id = uuid4()
        session.add(Concept(id=child_id, workspace_id=workspace.id, name=prepared.value,
                            normalized_name=f"sense-{child_id.hex}", sense_parent_id=target.id))
        session.flush()
        session.add_all(ConceptSensePassage(passage_id=passage.id, source_concept_id=target.id,
                                            sense_concept_id=child_id, spans=spans) for passage, spans in prepared.assignments)
        previous = {"sense_id": str(child_id)}
        rebuild_senses(session, workspace)
    else:
        field = {"rename": "display_name", "hide": "hidden", "dismiss": "dismissed", "correct_relationship": "predicate_override"}[action.kind]
        previous = {"value": getattr(target, field)}
        setattr(target, field, True if action.kind in {"hide", "dismiss"} else prepared.value)
    input_revision, graph_revision = publish_edit_revision(session, workspace)
    edit = GraphEdit(workspace_id=workspace.id, graph_revision=graph_revision, kind=action.kind, target_id=target.id,
                     label=prepared.preview.summary[:255], previous=previous)
    session.add(edit)
    session.flush()
    return GraphEditState(input_revision=input_revision, graph_revision=graph_revision,
                          latest=EditSummary(id=edit.id, kind=edit.kind, label=edit.label))


def undo_graph_edit(session: Session, workspace: Workspace, edit_id: UUID) -> GraphEditState:
    edit = latest_edit(session, workspace.id)
    if edit is None or edit.id != edit_id:
        raise EditRejected("The edit history changed. Refresh and try again.", 409)
    if edit.kind == "split":
        sense = session.get(Concept, UUID(edit.previous["sense_id"]))
        if sense is not None:
            session.delete(sense)
        rebuild_senses(session, workspace)
    else:
        model = Concept if edit.kind in {"rename", "hide"} else ConceptRelationship
        target = session.get(model, edit.target_id)
        if target is None or target.workspace_id != workspace.id:
            raise EditRejected("The edited item is no longer available", 409)
        field = {"rename": "display_name", "hide": "hidden", "dismiss": "dismissed", "correct_relationship": "predicate_override"}[edit.kind]
        setattr(target, field, edit.previous["value"])
    edit.undone_at = utc_now()
    session.flush()
    input_revision, graph_revision = publish_edit_revision(session, workspace)
    return edit_state(session, workspace).model_copy(update={"input_revision": input_revision, "graph_revision": graph_revision})
