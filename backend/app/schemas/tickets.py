"""Ticket creation request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateTicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    external_ticket_id: str = Field(min_length=1, max_length=200)
    priority: Literal["critical", "high", "medium", "low"]
    category: str = "Unknown"

    @field_validator("category")
    @classmethod
    def default_blank_category(cls, value: str) -> str:
        return value or "Unknown"


class TicketResponse(BaseModel):
    id: UUID
    organization_id: UUID
    external_ticket_id: str
    assigned_agent_id: UUID | None
    priority: Literal["critical", "high", "medium", "low"]
    status: Literal["open", "in_progress", "resolved"]
    category: str
    created_at: datetime
    resolved_at: datetime | None
    last_updated_at: datetime | None
    sla_policy_id: UUID | None
    sla_deadline: datetime | None
