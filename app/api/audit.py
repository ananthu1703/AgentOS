from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AdminContextDep
from app.db import SessionDep
from app.schemas.audit import AuditEventRead
from app.services import audit_service

router = APIRouter(prefix="/api/v1/audit-events", tags=["audit"])


@router.get("")
async def list_audit_events(
    ctx: AdminContextDep,
    session: SessionDep,
    action: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditEventRead]:
    """Newest first. Read-only: there is no API to change or delete audit events."""
    events = await audit_service.list_events(
        session, ctx.organization_id, action=action, limit=limit, offset=offset
    )
    return [AuditEventRead.model_validate(event) for event in events]
