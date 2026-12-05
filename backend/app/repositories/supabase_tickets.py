"""Tenant-scoped ticket reads through Supabase PostgREST."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.services.sla import TicketRecord


class TicketRepositoryError(RuntimeError):
    """Raised when Supabase cannot provide a trusted ticket record."""


class PostgRESTResponse(Protocol):
    status_code: int

    def json(self) -> Any:
        ...


class PostgRESTClient(Protocol):
    def get(self, url: str, *, headers: dict[str, str]) -> PostgRESTResponse:
        ...

    def post(
        self,
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
    ) -> PostGRESTResponse:
        ...


class SupabaseTicketRepository:
    """Bind every ticket query to the authenticated principal's organization."""

    def __init__(
        self,
        supabase_url: str,
        anon_key: str,
        access_token: str,
        organization_id: str,
        client: PostgRESTClient | None = None,
    ) -> None:
        if not all((supabase_url, anon_key, access_token, organization_id)):
            raise ValueError("Supabase tenant repository configuration is incomplete")
        self._base_url = supabase_url.rstrip("/")
        self._anon_key = anon_key
        self._access_token = access_token
        self._organization_id = organization_id
        self._client = client or httpx.Client(timeout=5.0)

    def get_ticket(self, ticket_id: str) -> TicketRecord | None:
        encoded_ticket_id = quote(ticket_id, safe="")
        encoded_org_id = quote(self._organization_id, safe="")
        response = self._client.get(
            f"{self._base_url}/rest/v1/tickets"
            f"?id=eq.{encoded_ticket_id}"
            f"&organization_id=eq.{encoded_org_id}"
            "&select=id,organization_id,priority,category,status,created_at,"
            "resolved_at,sla_policy_id,sla_deadline",
            headers={
                "apikey": self._anon_key,
                "Authorization": f"Bearer {self._access_token}",
            },
        )
        if response.status_code != 200:
            raise TicketRepositoryError("tenant-scoped ticket lookup failed")
        try:
            records = response.json()
            if not records:
                return None
            record = records[0]
            return TicketRecord(
                ticket_id=record["id"],
                organization_id=record["organization_id"],
                priority=record["priority"],
                category=record["category"],
                created_at=_parse_timestamp(record["created_at"]),
                status=record["status"],
                resolved_at=_parse_optional_timestamp(record.get("resolved_at")),
                sla_policy_id=record.get("sla_policy_id"),
                sla_deadline=_parse_optional_timestamp(record.get("sla_deadline")),
            )
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise TicketRepositoryError("Supabase returned an invalid ticket") from error

    def get_latest_sla_policy(self, priority: str) -> dict[str, Any] | None:
        encoded_org_id = quote(self._organization_id, safe="")
        encoded_priority = quote(priority, safe="")
        response = self._client.get(
            f"{self._base_url}/rest/v1/sla_policies"
            f"?organization_id=eq.{encoded_org_id}"
            f"&priority=eq.{encoded_priority}"
            "&select=id,organization_id,priority,target_minutes,version"
            "&order=version.desc&limit=1",
            headers=self._headers(),
        )
        if response.status_code != 200:
            raise TicketRepositoryError("tenant-scoped SLA policy lookup failed")
        try:
            records = response.json()
            if not isinstance(records, list):
                raise ValueError("SLA policy response is not a list")
            if not records:
                return None
            policy = records[0]
            if (
                not isinstance(policy, dict)
                or policy.get("organization_id") != self._organization_id
                or policy.get("priority") != priority
                or not isinstance(policy.get("id"), str)
                or isinstance(policy.get("target_minutes"), bool)
                or not isinstance(policy.get("target_minutes"), int)
                or policy["target_minutes"] <= 0
            ):
                raise ValueError("SLA policy response is invalid")
            return policy
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise TicketRepositoryError("Supabase returned an invalid SLA policy") from error

    def create_ticket(self, values: dict[str, Any]) -> dict[str, Any]:
        if values.get("organization_id") != self._organization_id:
            raise TicketRepositoryError("ticket organization does not match repository")
        response = self._client.post(
            f"{self._base_url}/rest/v1/tickets",
            headers={
                **self._headers(),
                "Content-Type": "application/json",
                "Prefer": "return=representation",
            },
            json=values,
        )
        if response.status_code not in {200, 201}:
            if _is_unique_violation(response):
                raise DuplicateExternalTicketError(
                    "external ticket ID already exists in this organization"
                )
            raise TicketRepositoryError("Supabase ticket creation failed")
        try:
            records = response.json()
            if not isinstance(records, list) or len(records) != 1:
                raise ValueError("ticket insert response is invalid")
            ticket = records[0]
            if (
                not isinstance(ticket, dict)
                or ticket.get("organization_id") != self._organization_id
            ):
                raise ValueError("ticket organization does not match repository")
            return ticket
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise TicketRepositoryError("Supabase returned an invalid ticket") from error

    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self._anon_key,
            "Authorization": f"Bearer {self._access_token}",
        }


def _parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("ticket timestamp is not a string")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _parse_optional_timestamp(value: Any) -> datetime | None:
    return None if value is None else _parse_timestamp(value)


class DuplicateExternalTicketError(TicketRepositoryError):
    """Raised when an organization-scoped external ticket ID is not unique."""


def _is_unique_violation(response: PostgRESTResponse) -> bool:
    if response.status_code not in {400, 409}:
        return False
    try:
        error = response.json()
    except (TypeError, ValueError):
        return False
    return isinstance(error, dict) and error.get("code") == "23505"
