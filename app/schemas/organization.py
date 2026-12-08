from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.user import OrgRole
from app.schemas.auth import NormalizedEmail


class MemberRead(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: OrgRole
    joined_at: datetime


class MemberAdd(BaseModel):
    """Add an already-registered user to the organization."""

    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    role: OrgRole = OrgRole.MEMBER


class MemberRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: OrgRole
