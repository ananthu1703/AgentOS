from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status

from app.agents.tools.mcp import requires_approval, tool_name
from app.api.deps import AdminContextDep
from app.db import SessionDep
from app.models import McpServer
from app.schemas.mcp import McpServerCreate, McpServerRead, McpServerUpdate, McpToolRead
from app.services import mcp_service

router = APIRouter(prefix="/api/v1/mcp-servers", tags=["mcp servers"])


def _read(server: McpServer) -> McpServerRead:
    return McpServerRead(
        id=server.id,
        name=server.name,
        url=server.url,
        has_credentials=server.encrypted_headers is not None,
        require_approval=server.require_approval,
        auto_approve_read_only=server.auto_approve_read_only,
        enabled=server.enabled,
        created_at=server.created_at,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_server(data: McpServerCreate, ctx: AdminContextDep, session: SessionDep) -> McpServerRead:
    """Connect an external MCP server. Its tools become available to the workflow agent."""
    server = await mcp_service.create_server(session, ctx.organization_id, ctx.user.id, data)
    return _read(server)


@router.get("")
async def list_servers(ctx: AdminContextDep, session: SessionDep) -> list[McpServerRead]:
    return [_read(s) for s in await mcp_service.list_servers(session, ctx.organization_id)]


@router.get("/{server_id}/tools")
async def list_server_tools(
    server_id: UUID, ctx: AdminContextDep, session: SessionDep
) -> list[McpToolRead]:
    """Connect to the server now and list its tools (also a connection test)."""
    server = await mcp_service.get_server(session, ctx.organization_id, server_id)
    try:
        remote = await mcp_service.list_remote_tools(server)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not connect to MCP server '{server.name}'",
        ) from exc
    return [
        McpToolRead(
            name=tool_name(server, t["name"]),
            remote_name=t["name"],
            description=t["description"],
            read_only=t["read_only"],
            requires_approval=requires_approval(server, t),
        )
        for t in remote
    ]


@router.patch("/{server_id}")
async def update_server(
    server_id: UUID, data: McpServerUpdate, ctx: AdminContextDep, session: SessionDep
) -> McpServerRead:
    """Change the approval settings of a connected server."""
    server = await mcp_service.update_server(session, ctx.organization_id, server_id, ctx.user.id, data)
    return _read(server)


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_server(server_id: UUID, ctx: AdminContextDep, session: SessionDep) -> Response:
    await mcp_service.delete_server(session, ctx.organization_id, server_id, ctx.user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
