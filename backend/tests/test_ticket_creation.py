from datetime import datetime, timedelta, timezone

import pytest

from app.auth.supabase import AuthenticatedPrincipal
from app.repositories.supabase_tickets import TicketRepositoryError
from app.schemas.tickets import CreateTicketRequest
from app.services.prediction import PredictionService, UserContext
from app.services.sla import TicketRecord
from app.services.ticket_creation import (
    SLAPolicyNotFoundError,
    TicketCreationAuthorizationError,
    TicketCreationService,
)


ORG_ID = "00000000-0000-0000-0000-000000000001"
POLICY_ID = "00000000-0000-0000-0000-000000000002"
TICKET_ID = "00000000-0000-0000-0000-000000000003"
USER_ID = "00000000-0000-0000-0000-000000000004"
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)


def principal(role="manager", organization_id=ORG_ID):
    return AuthenticatedPrincipal(
        user_id=USER_ID,
        organization_id=organization_id,
        role=role,
        display_name=role.title(),
    )


def created_ticket(values):
    return {
        "id": TICKET_ID,
        **values,
    }


class Repository:
    def __init__(self, policy=None, error=None):
        self.policy = policy or {
            "id": POLICY_ID,
            "organization_id": ORG_ID,
            "priority": "medium",
            "target_minutes": 90,
            "version": 4,
        }
        self.error = error
        self.inserted = None

    def get_latest_sla_policy(self, priority):
        if self.error:
            raise self.error
        if self.policy and self.policy["priority"] == priority:
            return self.policy
        return None

    def create_ticket(self, values):
        if self.error:
            raise self.error
        self.inserted = values
        return created_ticket(values)


def test_ticket_creation_derives_server_fields_and_utc_deadline():
    repository = Repository()
    service = TicketCreationService(repository)
    local_time = datetime.fromisoformat("2026-12-05T15:30:00+05:30")

    ticket = service.create(
        principal(),
        CreateTicketRequest(
            external_ticket_id="  EXT-123  ",
            priority="medium",
        ),
        local_time,
    )

    assert ticket["organization_id"] == ORG_ID
    assert ticket["external_ticket_id"] == "EXT-123"
    assert ticket["assigned_agent_id"] is None
    assert ticket["status"] == "open"
    assert ticket["category"] == "Unknown"
    assert ticket["resolved_at"] is None
    assert ticket["sla_policy_id"] == POLICY_ID
    assert ticket["created_at"] == "2026-12-05T10:00:00+00:00"
    assert ticket["last_updated_at"] == ticket["created_at"]
    assert ticket["sla_deadline"] == "2026-12-05T11:30:00+00:00"


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_manager_and_admin_can_create_tickets(role):
    result = TicketCreationService(Repository()).create(
        principal(role),
        CreateTicketRequest(external_ticket_id="EXT-123", priority="medium"),
        NOW,
    )

    assert result["status"] == "open"


def test_agent_cannot_create_tickets():
    with pytest.raises(TicketCreationAuthorizationError):
        TicketCreationService(Repository()).create(
            principal("agent"),
            CreateTicketRequest(external_ticket_id="EXT-123", priority="medium"),
            NOW,
        )


def test_missing_matching_sla_policy_is_rejected_without_insert():
    repository = Repository(
        policy={
            "id": POLICY_ID,
            "organization_id": ORG_ID,
            "priority": "low",
            "target_minutes": 30,
            "version": 1,
        }
    )

    with pytest.raises(SLAPolicyNotFoundError):
        TicketCreationService(repository).create(
            principal(),
            CreateTicketRequest(external_ticket_id="EXT-123", priority="medium"),
            NOW,
        )

    assert repository.inserted is None


def test_cross_organization_sla_policy_is_rejected_without_insert():
    repository = Repository(
        policy={
            "id": POLICY_ID,
            "organization_id": "00000000-0000-0000-0000-000000000099",
            "priority": "medium",
            "target_minutes": 30,
            "version": 1,
        }
    )

    with pytest.raises(TicketRepositoryError, match="invalid SLA policy"):
        TicketCreationService(repository).create(
            principal(),
            CreateTicketRequest(external_ticket_id="EXT-123", priority="medium"),
            NOW,
        )

    assert repository.inserted is None


def test_created_ticket_is_eligible_for_existing_prediction_service():
    creation_repository = Repository()
    created = TicketCreationService(creation_repository).create(
        principal(),
        CreateTicketRequest(external_ticket_id="EXT-123", priority="medium"),
        NOW,
    )
    ticket_record = TicketRecord(
        ticket_id=created["id"],
        organization_id=created["organization_id"],
        priority=created["priority"],
        category=created["category"],
        created_at=datetime.fromisoformat(created["created_at"]),
        status=created["status"],
        resolved_at=created["resolved_at"],
        sla_policy_id=created["sla_policy_id"],
        sla_deadline=datetime.fromisoformat(created["sla_deadline"]),
    )

    class TicketRepository:
        def get_ticket(self, ticket_id):
            return ticket_record if ticket_id == ticket_record.ticket_id else None

    class Predictor:
        def predict_probability(self, features):
            assert set(features) == {
                "priority",
                "category",
                "ticket_age_hours",
                "remaining_sla_hours",
                "created_hour",
                "created_weekday",
            }
            return 0.4

    prediction = PredictionService(
        TicketRepository(), Predictor(), require_assigned_sla=True
    ).predict(
        created["id"],
        UserContext(USER_ID, ORG_ID, "manager"),
        NOW,
    )

    assert prediction.prediction_status == "available"
    assert prediction.sla_deadline == NOW + timedelta(minutes=90)
