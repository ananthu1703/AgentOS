from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class ActorType(StrEnum):
    USER = "user"
    AGENT = "agent"  # used from Phase 2 onwards
    SYSTEM = "system"


class AuditEvent(SQLModel, table=True):
    """An append-only record of something that happened in an organization.

    The app only ever inserts rows here. `actor_id` deliberately has no foreign
    key: the actor may be an agent, and the record must outlive deleted users.
    """

    __tablename__ = "audit_events"  # type: ignore[assignment]
    __table_args__ = (Index("ix_audit_events_org_created", "organization_id", "created_at"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE")
    actor_type: ActorType = Field(sa_type=String(20))  # type: ignore[call-overload]
    actor_id: UUID | None = None
    action: str = Field(max_length=100, index=True)  # e.g. "task.created"
    resource_type: str = Field(max_length=50)
    resource_id: str | None = Field(default=None, max_length=100)
    details: dict[str, Any] = Field(default_factory=dict, sa_type=JSONB)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()
