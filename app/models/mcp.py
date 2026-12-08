from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class McpServer(SQLModel, table=True):
    """An external MCP server whose tools the workflow agent may use."""

    __tablename__ = "mcp_servers"  # type: ignore[assignment]
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    name: str = Field(max_length=20)  # becomes part of tool names: mcp__<name>__<tool>
    url: str = Field(max_length=500)
    # HTTP headers (e.g. Authorization) as Fernet-encrypted JSON. Never returned by the API.
    encrypted_headers: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    # Tools from external servers can do anything, so they need approval unless an admin opts out.
    require_approval: bool = True
    # With require_approval: let tools the server marks read-only (MCP readOnlyHint)
    # run without approval. Off by default: it trusts the server's own labels.
    auto_approve_read_only: bool = False
    enabled: bool = True
    created_at: datetime = created_at_field()
