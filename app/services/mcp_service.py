"""Registry of external MCP servers per organization, and the MCP client.

AgentOS connects to MCP servers itself (rather than through the Claude API's
MCP connector) so every MCP tool call goes through the same approval and
audit path as built-in tools.
"""

import json
import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app import crypto
from app.db import is_unique_violation
from app.models import ActorType, McpServer
from app.schemas.mcp import McpServerCreate, McpServerUpdate
from app.services import audit_service
from app.services.errors import ConflictError, NotFoundError

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 10.0
CALL_TIMEOUT_SECONDS = 60.0


def open_client(server: McpServer) -> Client:
    """An MCP client for this server (an async context manager).

    Tests replace this function to connect to an in-process server instead.
    """
    headers = json.loads(crypto.decrypt(server.encrypted_headers)) if server.encrypted_headers else {}
    http_client = httpx2.AsyncClient(
        headers=headers, timeout=httpx2.Timeout(CALL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
    )
    return Client(
        streamable_http_client(server.url, http_client=http_client),
        read_timeout_seconds=CALL_TIMEOUT_SECONDS,
    )


async def create_server(
    session: AsyncSession, organization_id: UUID, actor_id: UUID, data: McpServerCreate
) -> McpServer:
    server = McpServer(
        organization_id=organization_id,
        name=data.name,
        url=str(data.url),
        encrypted_headers=crypto.encrypt(json.dumps(data.headers)) if data.headers else None,
        require_approval=data.require_approval,
        auto_approve_read_only=data.auto_approve_read_only,
    )
    session.add(server)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="mcp_server.added",
        resource_type="mcp_server",
        resource_id=server.id,
        # Header names only: values are secrets.
        details={
            "name": server.name,
            "url": server.url,
            "header_names": sorted(data.headers or {}),
            "require_approval": server.require_approval,
            "auto_approve_read_only": server.auto_approve_read_only,
        },
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if is_unique_violation(exc):
            raise ConflictError(f"An MCP server named '{data.name}' already exists") from None
        raise
    return server


async def list_servers(
    session: AsyncSession, organization_id: UUID, *, enabled_only: bool = False
) -> Sequence[McpServer]:
    query = select(McpServer).where(McpServer.organization_id == organization_id)
    if enabled_only:
        query = query.where(col(McpServer.enabled))
    return (await session.exec(query.order_by(col(McpServer.name)))).all()


async def get_server(session: AsyncSession, organization_id: UUID, server_id: UUID) -> McpServer:
    server = (
        await session.exec(
            select(McpServer).where(
                McpServer.id == server_id, McpServer.organization_id == organization_id
            )
        )
    ).first()
    if server is None:
        raise NotFoundError("MCP server not found")
    return server


async def update_server(
    session: AsyncSession, organization_id: UUID, server_id: UUID, actor_id: UUID, data: McpServerUpdate
) -> McpServer:
    """Change a server's approval settings (audited: they decide what runs unreviewed)."""
    server = await get_server(session, organization_id, server_id)
    changes = data.model_dump(exclude_none=True)
    for field, value in changes.items():
        setattr(server, field, value)
    session.add(server)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="mcp_server.updated",
        resource_type="mcp_server",
        resource_id=server.id,
        details={"name": server.name, **changes},
    )
    await session.commit()
    return server


async def delete_server(
    session: AsyncSession, organization_id: UUID, server_id: UUID, actor_id: UUID
) -> None:
    server = await get_server(session, organization_id, server_id)
    await session.delete(server)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="mcp_server.removed",
        resource_type="mcp_server",
        resource_id=server_id,
        details={"name": server.name, "url": server.url},
    )
    await session.commit()


async def list_remote_tools(server: McpServer) -> list[dict[str, Any]]:
    """Ask the server which tools it offers: [{name, description, input_schema, read_only}]."""
    async with open_client(server) as client:
        result = await client.list_tools()
        tools = list(result.tools)
        while result.next_cursor:
            result = await client.list_tools(cursor=result.next_cursor)
            tools.extend(result.tools)
    return [
        {
            "name": tool.name,
            "description": tool.description or tool.title or tool.name,
            "input_schema": tool.input_schema,
            "read_only": bool(tool.annotations and tool.annotations.read_only_hint),
        }
        for tool in tools
    ]


async def call_remote_tool(server: McpServer, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    """Call a tool. Returns (text output, is_error)."""
    async with open_client(server) as client:
        result = await client.call_tool(name, arguments)
    parts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
    if not parts and result.structured_content is not None:
        parts = [json.dumps(result.structured_content, default=str)]
    other = [b for b in result.content if getattr(b, "type", None) != "text"]
    if other:
        parts.append(f"[{len(other)} non-text content block(s) omitted]")
    return "\n".join(parts) or "(no output)", bool(result.is_error)
