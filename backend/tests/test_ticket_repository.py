import pytest

from app.repositories.supabase_tickets import (
    DuplicateExternalTicketError,
    SupabaseTicketRepository,
    TicketRepositoryError,
)


ORG_ID = "00000000-0000-0000-0000-000000000001"
POLICY_ID = "00000000-0000-0000-0000-000000000002"
TICKET_ID = "00000000-0000-0000-0000-000000000003"


class Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class Client:
    def __init__(self, get_responses=(), post_responses=()):
        self.get_responses = list(get_responses)
        self.post_responses = list(post_responses)
        self.requests = []

    def get(self, url, *, headers):
        self.requests.append(("GET", url, headers, None))
        return self.get_responses.pop(0)

    def post(self, url, *, headers, json):
        self.requests.append(("POST", url, headers, json))
        return self.post_responses.pop(0)


def repository(client):
    return SupabaseTicketRepository(
        "https://example.supabase.co",
        "anon-key",
        "user-token",
        ORG_ID,
        client,
    )


def test_latest_policy_query_is_tenant_and_priority_scoped():
    client = Client(
        get_responses=[
            Response(
                200,
                [
                    {
                        "id": POLICY_ID,
                        "organization_id": ORG_ID,
                        "priority": "medium",
                        "target_minutes": 90,
                        "version": 4,
                    }
                ],
            )
        ]
    )

    policy = repository(client).get_latest_sla_policy("medium")

    assert policy["version"] == 4
    method, url, headers, _ = client.requests[0]
    assert method == "GET"
    assert "organization_id=eq." + ORG_ID in url
    assert "priority=eq.medium" in url
    assert "order=version.desc&limit=1" in url
    assert headers["Authorization"] == "Bearer user-token"


def test_ticket_insert_uses_authenticated_token_and_bound_organization():
    values = {
        "organization_id": ORG_ID,
        "external_ticket_id": "EXT-123",
        "assigned_agent_id": None,
        "priority": "medium",
        "status": "open",
        "category": "Unknown",
        "created_at": "2026-12-05T10:00:00+00:00",
        "resolved_at": None,
        "last_updated_at": "2026-12-05T10:00:00+00:00",
        "sla_policy_id": POLICY_ID,
        "sla_deadline": "2026-12-05T11:30:00+00:00",
    }
    client = Client(
        post_responses=[
            Response(201, [{"id": TICKET_ID, **values}]),
        ]
    )

    created = repository(client).create_ticket(values)

    assert created["id"] == TICKET_ID
    method, url, headers, body = client.requests[0]
    assert method == "POST"
    assert url.endswith("/rest/v1/tickets")
    assert headers["Authorization"] == "Bearer user-token"
    assert headers["Prefer"] == "return=representation"
    assert body["organization_id"] == ORG_ID


def test_repository_rejects_insert_for_different_organization():
    client = Client()
    with pytest.raises(TicketRepositoryError):
        repository(client).create_ticket({"organization_id": "another-org"})
    assert client.requests == []


def test_database_unique_violation_maps_to_duplicate():
    client = Client(
        post_responses=[
            Response(409, {"code": "23505", "message": "upstream detail"}),
        ]
    )

    with pytest.raises(DuplicateExternalTicketError):
        repository(client).create_ticket({"organization_id": ORG_ID})


def test_database_errors_are_not_silently_accepted():
    client = Client(
        get_responses=[Response(503, {"message": "upstream detail"})],
    )
    with pytest.raises(TicketRepositoryError):
        repository(client).get_latest_sla_policy("medium")

    client = Client(
        post_responses=[Response(500, {"message": "upstream detail"})],
    )
    with pytest.raises(TicketRepositoryError):
        repository(client).create_ticket({"organization_id": ORG_ID})
