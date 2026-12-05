"""Authenticated ticket creation endpoint."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from app.api.routes.predictions import get_access_token, get_principal
from app.auth.supabase import AuthenticatedPrincipal
from app.core.config import settings
from app.repositories.supabase_tickets import (
    DuplicateExternalTicketError,
    SupabaseTicketRepository,
    TicketRepositoryError,
)
from app.schemas.tickets import CreateTicketRequest, TicketResponse
from app.services.ticket_creation import (
    SLAPolicyNotFoundError,
    TicketCreationAuthorizationError,
    TicketCreationService,
)

router = APIRouter(prefix="/api/v1", tags=["tickets"])


def get_ticket_creation_service(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_principal)],
    access_token: Annotated[str, Depends(get_access_token)],
) -> TicketCreationService:
    if principal.role.lower() not in {"manager", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only managers and admins may create tickets",
        )
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase repository is not configured",
        )
    repository = SupabaseTicketRepository(
        settings.supabase_url,
        settings.supabase_anon_key,
        access_token,
        principal.organization_id,
    )
    return TicketCreationService(repository)


@router.post(
    "/tickets",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_ticket(
    request: CreateTicketRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_principal)],
    ticket_service: Annotated[
        TicketCreationService, Depends(get_ticket_creation_service)
    ],
) -> TicketResponse:
    try:
        ticket = ticket_service.create(
            principal,
            request,
            datetime.now(timezone.utc),
        )
        try:
            return TicketResponse.model_validate(ticket)
        except ValidationError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase returned an invalid ticket",
            ) from None
    except TicketCreationAuthorizationError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from error
    except SLAPolicyNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    except DuplicateExternalTicketError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    except TicketRepositoryError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase ticket operation failed",
        ) from error
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase is temporarily unavailable",
        ) from None
