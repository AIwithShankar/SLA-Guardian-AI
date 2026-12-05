"""Create tickets with tenant-owned SLA policies and server-controlled fields."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from app.auth.supabase import AuthenticatedPrincipal
from app.repositories.supabase_tickets import (
    TicketRepositoryError,
)
from app.schemas.tickets import CreateTicketRequest


class TicketCreationAuthorizationError(PermissionError):
    """Raised when a caller cannot create tickets."""


class SLAPolicyNotFoundError(LookupError):
    """Raised when the organization has no matching SLA policy."""


class TicketCreationRepository(Protocol):
    def get_latest_sla_policy(self, priority: str) -> dict[str, Any] | None:
        ...

    def create_ticket(self, values: dict[str, Any]) -> dict[str, Any]:
        ...


@dataclass(frozen=True)
class TicketCreationService:
    repository: TicketCreationRepository

    def create(
        self,
        principal: AuthenticatedPrincipal,
        request: CreateTicketRequest,
        at: datetime,
    ) -> dict[str, Any]:
        if principal.role.lower() not in {"manager", "admin"}:
            raise TicketCreationAuthorizationError(
                "only managers and admins may create tickets"
            )
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("ticket creation timestamp must be timezone-aware")
        created_at = at.astimezone(timezone.utc)

        policy = self.repository.get_latest_sla_policy(request.priority)
        if policy is None:
            raise SLAPolicyNotFoundError(
                "no SLA policy is configured for this priority in your organization"
            )
        if (
            not isinstance(policy, dict)
            or policy.get("organization_id") != principal.organization_id
            or policy.get("priority") != request.priority
            or not isinstance(policy.get("id"), str)
            or isinstance(policy.get("target_minutes"), bool)
            or not isinstance(policy.get("target_minutes"), int)
            or policy["target_minutes"] <= 0
        ):
            raise TicketRepositoryError("Supabase returned an invalid SLA policy")

        try:
            sla_deadline = created_at + timedelta(minutes=policy["target_minutes"])
        except OverflowError as error:
            raise TicketRepositoryError("SLA policy target is out of range") from error

        values = {
            "organization_id": principal.organization_id,
            "external_ticket_id": request.external_ticket_id,
            "assigned_agent_id": None,
            "priority": request.priority,
            "status": "open",
            "category": request.category,
            "created_at": created_at.isoformat(),
            "resolved_at": None,
            "last_updated_at": created_at.isoformat(),
            "sla_policy_id": policy["id"],
            "sla_deadline": sla_deadline.isoformat(),
        }
        return self.repository.create_ticket(values)


__all__ = [
    "SLAPolicyNotFoundError",
    "TicketCreationAuthorizationError",
    "TicketCreationService",
]
