"""Turns an organization's MCP servers into agent tools."""

import logging
import re
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.models import McpServer
from app.services import mcp_service

logger = logging.getLogger(__name__)

_VALID_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def tool_name(server: McpServer, remote_name: str) -> str:
    return f"mcp__{server.name}__{remote_name}"


def requires_approval(server: McpServer, remote: dict[str, Any]) -> bool:
    if not server.require_approval:
        return False
    return not (server.auto_approve_read_only and remote.get("read_only", False))


def build_tool(server: McpServer, remote: dict[str, Any]) -> Tool | None:
    name = tool_name(server, remote["name"])
    if not _VALID_TOOL_NAME.match(name):
        logger.warning("Skipping MCP tool with unusable name: %s", name)
        return None

    async def handler(ctx: ToolContext, arguments: dict[str, Any]) -> ToolOutput:
        try:
            output, is_error = await mcp_service.call_remote_tool(server, remote["name"], arguments)
        except Exception as exc:  # network errors, protocol errors, timeouts
            logger.warning("MCP call %s failed: %r", name, exc)
            raise ToolError(f"Could not reach MCP server '{server.name}'") from exc
        if is_error:
            raise ToolError(output)
        return output

    return Tool(
        name=name,
        description=f"[External tool from MCP server '{server.name}'] {remote['description']}",
        input_schema=remote["input_schema"] or {"type": "object", "properties": {}},
        handler=handler,
        requires_approval=requires_approval(server, remote),
        strict=False,  # the schema comes from a third party
    )


async def load_mcp_tools(session: AsyncSession, organization_id: Any) -> dict[str, Tool]:
    """All tools from the organization's enabled MCP servers.

    A server that can't be reached is skipped (and logged): the agent simply
    doesn't see its tools, rather than the whole run failing.
    """
    tools: dict[str, Tool] = {}
    for server in await mcp_service.list_servers(session, organization_id, enabled_only=True):
        try:
            remote_tools = await mcp_service.list_remote_tools(server)
        except Exception as exc:
            logger.warning("MCP server %s unavailable: %r", server.name, exc)
            continue
        for remote in remote_tools:
            tool = build_tool(server, remote)
            if tool is not None:
                tools[tool.name] = tool
    return dict(sorted(tools.items()))  # stable order keeps the prompt cache warm
