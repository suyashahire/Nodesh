"""Workspace API response schema."""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator


class WorkspaceRead(BaseModel):
    id: UUID
    created_at: datetime
    last_active_at: datetime
    expires_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("expires_at")
    @classmethod
    def ensure_expiry_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class WorkspaceLeaseRequest(BaseModel):
    lease_id: UUID
    action: Literal["resume", "heartbeat"]


class WorkspaceStats(BaseModel):
    document_count: int
    concept_count: int
    relationship_count: int
    total_characters: int
