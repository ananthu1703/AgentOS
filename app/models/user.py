from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import String, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class OrgRole(StrEnum):
    """Roles within an organization, from least to most privileged."""

    MEMBER = "member"  # use agents, create tasks
    APPROVER = "approver"  # member + approve sensitive agent actions
    ADMIN = "admin"  # everything, including members and audit logs

    @property
    def rank(self) -> int:
        return list(OrgRole).index(self)


class Organization(SQLModel, table=True):
    __tablename__ = "organizations"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str = Field(max_length=200)
    created_at: datetime = created_at_field()


class User(SQLModel, table=True):
    __tablename__ = "users"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    email: str = Field(max_length=320, unique=True, index=True)
    full_name: str = Field(max_length=200)
    hashed_password: str
    is_active: bool = True
    created_at: datetime = created_at_field()


class Membership(SQLModel, table=True):
    """Links a user to an organization with a role. A user can be in many orgs."""

    __tablename__ = "memberships"  # type: ignore[assignment]
    __table_args__ = (UniqueConstraint("user_id", "organization_id"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    organization_id: UUID = Field(
        foreign_key="organizations.id", ondelete="CASCADE", index=True
    )
    # Stored as a plain string, not a Postgres ENUM, so adding roles needs no migration.
    role: OrgRole = Field(sa_type=String(20))  # type: ignore[call-overload]
    created_at: datetime = created_at_field()
