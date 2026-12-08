from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.audit import ActorType, AuditEvent


def record_event(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_type: ActorType,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add an audit event to the session WITHOUT committing.

    The caller commits it together with the change it describes, so either
    both are saved or neither is: no action without an audit record.
    """
    event = AuditEvent(
        organization_id=organization_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=details or {},
    )
    session.add(event)
    return event


async def list_events(
    session: AsyncSession,
    organization_id: UUID,
    *,
    action: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[AuditEvent]:
    query = select(AuditEvent).where(AuditEvent.organization_id == organization_id)
    if action is not None:
        query = query.where(AuditEvent.action == action)
    query = (
        query.order_by(col(AuditEvent.created_at).desc(), col(AuditEvent.id).desc())
        .limit(limit)
        .offset(offset)
    )
    return (await session.exec(query)).all()
