from datetime import datetime, timezone
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.routes.predictions import get_principal
from app.api.routes.tickets import get_ticket_creation_service
from app.auth.supabase import AuthenticatedPrincipal
from app.main import app
from app.repositories.supabase_tickets import (
    DuplicateExternalTicketError,
    TicketRepositoryError,
)
from app.services.ticket_creation import (
    SLAPolicyNotFoundError,
    TicketCreationService,
)

ORG_ID = "00000000-0000-0000-0000-000000000001"
POLICY_ID = "00000000-0000-0000-0000-000000000002"
TICKET_ID = "00000000-0000-0000-0000-000000000003"
USER_ID = "00000000-0000-0000-0000-000000000004"
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)


def principal(role="manager"):
    return AuthenticatedPrincipal(
        user_id=USER_ID,
        organization_id=ORG_ID,
        role=role,
        display_name=role.title(),
    )


def ticket_values(**changes):
    values = {
        "id": TICKET_ID,
        "organization_id": ORG_ID,
        "external_ticket_id": "EXT-123",
        "assigned_agent_id": None,
        "priority": "medium",
        "status": "open",
        "category": "Unknown",
        "created_at": NOW.isoformat(),
        "resolved_at": None,
        "last_updated_at": NOW.isoformat(),
        "sla_policy_id": POLICY_ID,
        "sla_deadline": "2026-12-05T11:30:00+00:00",
    }
    values.update(changes)
    return values


class Repository:
    def __init__(self, policy_error=None, create_error=None):
        self.policy_error = policy_error
        self.create_error = create_error
        self.inserted = None

    def get_latest_sla_policy(self, priority):
        if self.policy_error:
            raise self.policy_error
        return {
            "id": POLICY_ID,
            "organization_id": ORG_ID,
            "priority": priority,
            "target_minutes": 90,
            "version": 2,
        }

    def create_ticket(self, values):
        if self.create_error:
            raise self.create_error
        self.inserted = values
        return ticket_values(**values)


@pytest.fixture(autouse=True)
def clear_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def configure(role="manager", repository=None):
    app.dependency_overrides[get_principal] = lambda: principal(role)
    app.dependency_overrides[get_ticket_creation_service] = lambda: (
        TicketCreationService(repository or Repository())
    )


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_manager_and_admin_receive_created_ticket(role):
    configure(role)
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 201
    assert response.json()["id"] == TICKET_ID
    assert response.json()["organization_id"] == ORG_ID
    assert response.json()["status"] == "open"
    assert response.json()["sla_policy_id"] == POLICY_ID
    assert UUID(response.json()["id"])


def test_missing_bearer_authentication_is_denied():
    response = TestClient(app).post(
        "/api/v1/tickets",
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 401


def test_invalid_authentication_is_denied():
    def reject_invalid_token():
        raise HTTPException(status_code=401, detail="Authentication failed")

    app.dependency_overrides[get_principal] = reject_invalid_token
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer invalid-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 401


def test_agent_is_forbidden():
    configure("agent")
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 403


def test_duplicate_external_ticket_id_returns_conflict():
    configure(repository=Repository(create_error=DuplicateExternalTicketError("duplicate")))
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 409


def test_missing_sla_policy_returns_unprocessable_entity():
    configure(repository=Repository(SLAPolicyNotFoundError("missing policy")))
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"external_ticket_id": "EXT-123", "priority": "urgent"},
        {"external_ticket_id": "  ", "priority": "medium"},
        {"external_ticket_id": "x" * 201, "priority": "medium"},
        {"external_ticket_id": "EXT-123"},
        {
            "external_ticket_id": "EXT-123",
            "priority": "medium",
            "organization_id": ORG_ID,
        },
        {
            "external_ticket_id": "EXT-123",
            "priority": "medium",
            "status": "resolved",
        },
    ],
)
def test_invalid_or_untrusted_request_fields_return_422(payload):
    configure()
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json=payload,
    )

    assert response.status_code == 422


def test_postgrest_failure_returns_sanitized_gateway_error():
    configure(
        repository=Repository(create_error=TicketRepositoryError("sensitive upstream data"))
    )
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Supabase ticket operation failed"


def test_upstream_connection_failure_returns_service_unavailable():
    configure(
        repository=Repository(create_error=httpx.ConnectError("sensitive detail"))
    )
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Supabase is temporarily unavailable"


def test_response_has_utc_timestamps():
    configure()
    response = TestClient(app).post(
        "/api/v1/tickets",
        headers={"Authorization": "Bearer test-token"},
        json={"external_ticket_id": "EXT-123", "priority": "medium"},
    )

    assert response.status_code == 201
    created_at = datetime.fromisoformat(
        response.json()["created_at"].replace("Z", "+00:00")
    )
    deadline = datetime.fromisoformat(
        response.json()["sla_deadline"].replace("Z", "+00:00")
    )
    assert created_at.tzinfo is not None
    assert created_at.utcoffset() == timezone.utc.utcoffset(created_at)
    assert deadline > created_at
