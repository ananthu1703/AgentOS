from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class ApiKey(SQLModel, table=True):
    """A key for other software (e.g. an MCP client like Claude Desktop) to use AgentOS.

    It acts as the user who created it, in one organization, with that user's
    current role. Only a SHA-256 hash is stored; the key is shown once.
    """

    __tablename__ = "api_keys"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    user_id: UUID = Field(foreign_key="users.id", ondelete="CASCADE")
    name: str = Field(max_length=100)
    prefix: str = Field(max_length=20)  # first characters, to recognize a key in the list
    key_hash: str = Field(max_length=64, unique=True)
    created_at: datetime = created_at_field()
    last_used_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))  # type: ignore[call-overload]
    revoked_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))  # type: ignore[call-overload]
