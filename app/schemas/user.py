from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.user import OrgRole


class UserRead(BaseModel):
    """Public view of a user. Never includes the password hash."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    is_active: bool
    created_at: datetime


class UserOrganization(BaseModel):
    organization_id: UUID
    organization_name: str
    role: OrgRole


class CurrentUserRead(UserRead):
    organizations: list[UserOrganization]
