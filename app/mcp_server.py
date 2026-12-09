"""AgentOS as an MCP server: other AI apps can hand work to the AgentOS agents.

Claude Desktop, Cursor or any MCP client connects to `/api/mcp` (Streamable
HTTP) with an AgentOS API key (`Authorization: Bearer agentos_...`). It gets
four tools: ask the agents, check a run, search the documents, and list what's
waiting for approval.

The same rules apply as in the app: runs are audited, and actions wait for a
person. MCP clients can't approve anything: approval needs a human in AgentOS,
so an AI client can't sign off on its own agents' work.

Auth is a small ASGI layer in front of the SDK's app, not the SDK's OAuth
support: that requires an OAuth authorization server, which AgentOS doesn't
run. Static API keys suit server-to-server use; OAuth would be the next step
for public multi-user clients.
"""

import asyncio
import json
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from starlette.types import ASGIApp, Receive, Scope, Send

from app.agents.runtime import execute_run
from app.config import get_settings
from app.models import RunStatus
from app.schemas.run import RunCreate, RunDetail
from app.services import api_key_service, document_service, run_service
from app.services.api_key_service import Principal

_principal: ContextVar[Principal | None] = ContextVar("agentos_mcp_principal", default=None)
_running: set[asyncio.Task[None]] = set()  # runs started from MCP (kept so they aren't garbage-collected)

INSTRUCTIONS = (
    "AgentOS runs a team of AI agents on a company's own data: invoices, customers, support "
    "tickets and policy documents. Use ask_agentos for questions and business tasks. Actions "
    "with side effects (emails, ticket updates) are never executed directly: they wait for a "
    "person to approve them in the AgentOS app, and you can't approve them."
)


def _who() -> Principal:
    principal = _principal.get()
    if principal is None:  # the auth layer guarantees this; defensive
        raise PermissionError("Not authenticated")
    return principal


def build_mcp_server(app: FastAPI) -> MCPServer:
    server = MCPServer("AgentOS", instructions=INSTRUCTIONS)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
    async def ask_agentos(request: str, wait_seconds: int = 60) -> str:
        """Ask the AgentOS agents to answer a question or do a task, e.g. "Which invoices are
        overdue?" or "Follow up on overdue invoices according to our collections policy".
        Waits up to wait_seconds for the answer; otherwise returns a run_id for get_run.
        Proposed actions wait for human approval in AgentOS."""
        who = _who()
        async with app.state.session_factory() as session:
            run = await run_service.create_run(session, who.organization_id, who.user_id, RunCreate(request=request))
        task = asyncio.create_task(execute_run(run.id, app.state.session_factory, app.state.llm))
        _running.add(task)
        task.add_done_callback(_running.discard)
        return await _wait_and_describe(app, who, run.id, max(0, min(wait_seconds, 120)))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def get_run(run_id: str, wait_seconds: int = 0) -> str:
        """Status and answer of an AgentOS run (from ask_agentos), optionally waiting for it."""
        try:
            parsed = UUID(run_id)
        except ValueError:
            return "That isn't a run id."
        return await _wait_and_describe(app, _who(), parsed, max(0, min(wait_seconds, 120)))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def search_documents(query: str) -> str:
        """Search the company's documents (policies, contracts, handbooks) by keywords and meaning.
        Returns the most relevant passages with their document titles."""
        who = _who()
        async with app.state.session_factory() as session:
            hits = await document_service.search_chunks(session, who.organization_id, query)
        if not hits:
            return "No relevant passages found."
        return "\n\n".join(
            f"[{n}] {hit.document_title}" + (f" (page {hit.page})" if hit.page else "") + f"\n{hit.content}"
            for n, hit in enumerate(hits, start=1)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def list_pending_approvals() -> str:
        """Actions the agents proposed that are waiting for a person to approve in AgentOS."""
        who = _who()
        async with app.state.session_factory() as session:
            calls = await run_service.list_tool_calls(session, who.organization_id)
        if not calls:
            return "Nothing is waiting for approval."
        url = get_settings().public_app_url.rstrip("/")
        lines = [f"{len(calls)} actions are waiting for approval (approve or reject them at {url}/approvals):"]
        lines += [f"- {_describe_action(c.tool_name, c.input)} (run {c.run_id})" for c in calls]
        return "\n".join(lines)

    return server


async def _wait_and_describe(app: FastAPI, who: Principal, run_id: UUID, wait_seconds: int) -> str:
    deadline = asyncio.get_running_loop().time() + wait_seconds
    while True:
        async with app.state.session_factory() as session:
            detail = await run_service.get_run_detail(session, who.organization_id, run_id)
        if detail is None:
            return "No such run in this organization."
        if detail.status not in (RunStatus.QUEUED, RunStatus.RUNNING) or asyncio.get_running_loop().time() >= deadline:
            return _describe_run(detail)
        await asyncio.sleep(0.5)


def _describe_run(detail: RunDetail) -> str:
    url = f"{get_settings().public_app_url.rstrip('/')}/runs/{detail.id}"
    header = f"run_id: {detail.id}\nstatus: {detail.status}\nIn AgentOS: {url}"
    if detail.status == RunStatus.COMPLETED:
        return f"{header}\n\n{detail.result}"
    if detail.status == RunStatus.FAILED:
        return f"{header}\n\nThe run failed: {detail.error}"
    if detail.status == RunStatus.AWAITING_APPROVAL:
        pending = [c for c in detail.tool_calls if c.status == "pending_approval"]
        actions = "\n".join(f"- {_describe_action(c.tool_name, c.input)}" for c in pending)
        return (
            f"{header}\n\nThe agents proposed {len(pending)} actions that need a person's approval "
            f"in AgentOS (AI clients can't approve them):\n{actions}\n\n"
            "Once they're decided, the run continues; check again with get_run."
        )
    return f"{header}\n\nStill working. Check again with get_run (you can pass wait_seconds)."


def _describe_action(tool_name: str, tool_input: dict[str, Any]) -> str:
    if tool_name == "send_email":
        return f"send_email to {tool_input.get('to')}: {tool_input.get('subject')}"
    if tool_name == "update_support_ticket":
        return f"update_support_ticket {tool_input.get('ticket_id')}: {tool_input.get('note', '')[:120]}"
    return f"{tool_name} {json.dumps(tool_input)[:150]}"


def mcp_http_app(server: MCPServer, app: FastAPI) -> ASGIApp:
    """The MCP endpoint (stateless Streamable HTTP, JSON responses), behind API key auth."""
    settings = get_settings()
    inner = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,  # every request carries its own API key; no server-side sessions
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.mcp_allowed_hosts,
            allowed_origins=[],
        ),
    )
    return ApiKeyAuth(inner, app)


class ApiKeyAuth:
    """Requires `Authorization: Bearer agentos_...` and makes the key's user and
    organization available to the tools for this request."""

    def __init__(self, inner: ASGIApp, app: FastAPI) -> None:
        self._inner, self._app = inner, app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._inner(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"").decode()
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        principal = None
        if token:
            async with self._app.state.session_factory() as session:
                principal = await api_key_service.authenticate(session, token)
        if principal is None:
            body = json.dumps({"detail": "A valid AgentOS API key is required (Authorization: Bearer agentos_...)"})
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")],
            })
            await send({"type": "http.response.body", "body": body.encode()})
            return
        reset = _principal.set(principal)
        try:
            await self._inner(scope, receive, send)
        finally:
            _principal.reset(reset)


MCP_PATH = "/api/mcp"


class ForwardToMcp:
    """Serves MCP_PATH: forwards to the MCP app built at startup (app.state.mcp_app).

    Registered as an exact route as well as a mount: otherwise "/api/mcp" (no trailing
    slash) gets a redirect to "/api/mcp/", which behind a proxy points at the internal
    host, and MCP clients (rightly) won't follow a redirect to another origin.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].rstrip("/") == MCP_PATH:
            scope = {**scope, "root_path": MCP_PATH, "path": f"{MCP_PATH}/", "raw_path": f"{MCP_PATH}/".encode()}
        await scope["app"].state.mcp_app(scope, receive, send)


forward_to_mcp = ForwardToMcp()
