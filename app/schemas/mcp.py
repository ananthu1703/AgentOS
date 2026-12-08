from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints

ServerName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,20}$")]


class McpServerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ServerName = Field(
        description="Short id used in tool names (mcp__<name>__<tool>): a-z, 0-9, _ or -."
    )
    url: AnyHttpUrl = Field(description="Streamable HTTP endpoint, e.g. https://example.com/mcp")
    headers: dict[str, str] | None = Field(
        default=None, description="HTTP headers to send, e.g. Authorization. Stored encrypted."
    )
    require_approval: bool = True
    auto_approve_read_only: bool = Field(
        default=False,
        description="Let tools the server marks read-only run without approval.",
    )


class McpServerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_approval: bool | None = None
    auto_approve_read_only: bool | None = None


class McpServerRead(BaseModel):
    """Never includes header values."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    url: str
    has_credentials: bool
    require_approval: bool
    auto_approve_read_only: bool
    enabled: bool
    created_at: datetime


class McpToolRead(BaseModel):
    name: str  # as the agent sees it: mcp__<server>__<tool>
    remote_name: str
    description: str
    read_only: bool  # the server marks it read-only (readOnlyHint)
    requires_approval: bool  # with this server's current settings
