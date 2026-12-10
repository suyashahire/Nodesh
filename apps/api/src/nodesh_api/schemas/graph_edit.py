"""Versioned workspace edit commands and read models."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from nodesh_api.schemas.concept import ConceptExcerpt

EditKind = Literal["rename", "hide", "split", "dismiss", "correct_relationship"]


class GraphEditAction(BaseModel):
    kind: EditKind
    target_id: UUID
    value: str | None = Field(default=None, max_length=160)
    passage_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_action(self):
        needs_value = self.kind in {"rename", "split", "correct_relationship"}
        if needs_value and not (self.value or "").strip():
            raise ValueError("Enter a label or relationship type")
        if not needs_value and self.value is not None:
            raise ValueError("This edit does not take a label")
        if self.kind == "split":
            if not self.passage_ids or len(set(self.passage_ids)) != len(self.passage_ids):
                raise ValueError("Select distinct passages to reassign")
        elif self.passage_ids:
            raise ValueError("Only a split can reassign passages")
        return self


class EditRevision(BaseModel):
    input_revision: int = Field(ge=0)
    graph_revision: int = Field(ge=0)


class ApplyGraphEdit(EditRevision):
    action: GraphEditAction


class UndoGraphEdit(EditRevision):
    edit_id: UUID


class EditSummary(BaseModel):
    id: UUID
    kind: EditKind
    label: str


class GraphEditState(EditRevision):
    latest: EditSummary | None


class GraphEditPreview(EditRevision):
    summary: str
    document_count: int
    relationship_count: int
    mention_count: int | None = None


class MentionPassage(ConceptExcerpt):
    count: int


class MentionPage(BaseModel):
    passages: list[MentionPassage]
    next_offset: int | None
