"""MCP integration, against a real in-process MCP server (no network)."""

import asyncio
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from mcp.server.mcpserver.exceptions import ToolError as McpToolError

from app.services import mcp_service
from tests.conftest import _TEST_DSN
from tests.fake_llm import FakeLLM, text, tool_use
from tests.helpers import Account

SERVERS_URL = "/api/v1/mcp-servers"

crm = MCPServer("crm")


@crm.tool(annotations=ToolAnnotations(read_only_hint=True))
def lookup_account(company: str) -> str:
    """Look up a company's account manager in the CRM."""
    if company == "Unknown":
        raise McpToolError(f"No account named {company}")
    return f"{company}: account manager is Dana Wu"


@pytest.fixture(autouse=True)
def in_process_mcp(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Route every MCP connection to the in-process `crm` server; record the URLs used."""
    urls: list[str] = []

    def open_client(server: Any) -> Client:
        urls.append(server.url)
        if "unreachable" in server.url:
            raise ConnectionError("connection refused")
        return Client(crm)

    monkeypatch.setattr(mcp_service, "open_client", open_client)
    return urls


@pytest.fixture
def llm(client: TestClient) -> FakeLLM:
    fake = FakeLLM()
    client.app.state.llm = fake  # type: ignore[attr-defined]
    return fake


def add_server(client: TestClient, admin: Account, **fields: Any) -> dict[str, Any]:
    payload = {"name": "crm", "url": "https://crm.example.com/mcp", **fields}
    response = client.post(SERVERS_URL, json=payload, headers=admin.headers)
    assert response.status_code == 201, response.text
    return response.json()


# --- Registry ------------------------------------------------------------------------


def test_add_and_list_servers(client: TestClient, admin: Account) -> None:
    server = add_server(client, admin, headers={"Authorization": "Bearer s3cret"})

    assert server["has_credentials"] is True
    assert server["require_approval"] is True
    assert "headers" not in server
    assert client.get(SERVERS_URL, headers=admin.headers).json() == [server]


def test_credentials_are_encrypted_at_rest(client: TestClient, admin: Account) -> None:
    add_server(client, admin, headers={"Authorization": "Bearer s3cret"})

    async def stored() -> str:
        conn = await asyncpg.connect(_TEST_DSN)
        try:
            return await conn.fetchval("SELECT encrypted_headers FROM mcp_servers")
        finally:
            await conn.close()

    value = asyncio.run(stored())
    assert "s3cret" not in value
    events = client.get("/api/v1/audit-events", headers=admin.headers).json()
    assert "s3cret" not in str(events)


def test_server_validation(client: TestClient, admin: Account) -> None:
    for payload in (
        {"name": "Bad Name!", "url": "https://x.example.com"},
        {"name": "ok", "url": "not a url"},
    ):
        assert client.post(SERVERS_URL, json=payload, headers=admin.headers).status_code == 422
    add_server(client, admin)
    assert client.post(
        SERVERS_URL, json={"name": "crm", "url": "https://y.example.com"}, headers=admin.headers
    ).status_code == 409


def test_only_admins_manage_servers(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post("/api/v1/members", json={"email": bob.email, "role": "approver"}, headers=admin.headers)

    response = client.post(
        SERVERS_URL, json={"name": "crm", "url": "https://x.example.com"}, headers=bob.headers_for(admin.org_id)
    )

    assert response.status_code == 403


def test_list_remote_tools(client: TestClient, admin: Account) -> None:
    server = add_server(client, admin)

    tools = client.get(f"{SERVERS_URL}/{server['id']}/tools", headers=admin.headers).json()

    assert tools == [{
        "name": "mcp__crm__lookup_account",
        "remote_name": "lookup_account",
        "description": "Look up a company's account manager in the CRM.",
        "read_only": True,
        "requires_approval": True,
    }]


def test_unreachable_server_returns_502(client: TestClient, admin: Account) -> None:
    server = add_server(client, admin, url="https://unreachable.example.com/mcp")
    response = client.get(f"{SERVERS_URL}/{server['id']}/tools", headers=admin.headers)
    assert response.status_code == 502


def test_delete_server(client: TestClient, admin: Account) -> None:
    server = add_server(client, admin)
    assert client.delete(f"{SERVERS_URL}/{server['id']}", headers=admin.headers).status_code == 204
    assert client.get(SERVERS_URL, headers=admin.headers).json() == []


# --- Agents using MCP tools ------------------------------------------------------------


def run_workflow_with_mcp_call(client: TestClient, admin: Account, llm: FakeLLM, company: str) -> str:
    llm.script(
        "orchestrator",
        tool_use("o1", "delegate_to_agent", {"agent": "workflow", "task": "Find account manager"}),
        text("Done."),
    )
    llm.script(
        "workflow",
        tool_use("w1", "mcp__crm__lookup_account", {"company": company}),
        text("Reported."),
    )
    return client.post("/api/v1/runs", json={"request": "x"}, headers=admin.headers).json()["id"]


def test_workflow_agent_sees_mcp_tools(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    add_server(client, admin)
    run_workflow_with_mcp_call(client, admin, llm, "Contoso")

    # Offered to Claude next to the built-in tools; not strict (third-party schema).
    offered = {t["name"]: t for t in llm.tools_for("workflow")}
    assert {"send_email", "update_support_ticket", "mcp__crm__lookup_account"} <= set(offered)
    assert "strict" not in offered["mcp__crm__lookup_account"]
    assert offered["mcp__crm__lookup_account"]["input_schema"]["properties"]["company"]["type"] == "string"
    assert offered["send_email"]["strict"] is True
    [pending] = client.get("/api/v1/approvals", headers=admin.headers).json()
    assert pending["tool_name"] == "mcp__crm__lookup_account"
    assert pending["input"] == {"company": "Contoso"}


def test_orchestrator_is_told_which_mcp_tools_exist(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    add_server(client, admin)
    run_workflow_with_mcp_call(client, admin, llm, "Contoso")

    orchestrator_prompt = next(system for agent, system in llm.systems if agent == "orchestrator")
    assert "delegate anything that needs them to workflow" in orchestrator_prompt
    assert (
        "- mcp__crm__lookup_account: [External tool from MCP server 'crm'] "
        "Look up a company's account manager in the CRM."
    ) in orchestrator_prompt
    # Specialists keep their own prompt unchanged.
    workflow_prompt = next(system for agent, system in llm.systems if agent == "workflow")
    assert "Connected external systems" not in workflow_prompt


def test_mcp_tool_runs_after_approval(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    add_server(client, admin)
    run_id = run_workflow_with_mcp_call(client, admin, llm, "Contoso")
    [pending] = client.get("/api/v1/approvals", headers=admin.headers).json()

    client.post(f"/api/v1/approvals/{pending['id']}/approve", json={}, headers=admin.headers)

    run = client.get(f"/api/v1/runs/{run_id}", headers=admin.headers).json()
    assert run["status"] == "completed"
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["content"] == "Contoso: account manager is Dana Wu"
    assert "is_error" not in tool_result


def test_mcp_tool_without_approval_runs_immediately(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    add_server(client, admin, require_approval=False)
    run_id = run_workflow_with_mcp_call(client, admin, llm, "Contoso")

    assert client.get(f"/api/v1/runs/{run_id}", headers=admin.headers).json()["status"] == "completed"


def test_mcp_tool_error_is_reported_to_agent(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    add_server(client, admin, require_approval=False)
    run_workflow_with_mcp_call(client, admin, llm, "Unknown")

    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["is_error"] is True
    assert "No account named Unknown" in tool_result["content"]


def test_unreachable_server_is_skipped_not_fatal(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    add_server(client, admin, name="down", url="https://unreachable.example.com/mcp", require_approval=False)
    run_id = run_workflow_with_mcp_call(client, admin, llm, "Contoso")

    run = client.get(f"/api/v1/runs/{run_id}", headers=admin.headers).json()
    assert run["status"] == "completed"
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["content"] == "Unknown tool 'mcp__crm__lookup_account'"


def test_other_orgs_do_not_get_my_mcp_tools(
    client: TestClient, admin: Account, make_account: Callable[..., Account], llm: FakeLLM,
    in_process_mcp: list[str],
) -> None:
    add_server(client, admin)
    other = make_account("other@globex.example.com", "Globex")
    in_process_mcp.clear()

    run_workflow_with_mcp_call(client, other, llm, "Contoso")

    assert in_process_mcp == []  # Globex never connected to Acme's server
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["is_error"] is True


def test_read_only_tools_can_skip_approval(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    server = add_server(client, admin)
    tools = client.get(f"{SERVERS_URL}/{server['id']}/tools", headers=admin.headers).json()
    assert tools[0]["read_only"] is True and tools[0]["requires_approval"] is True  # off by default

    response = client.patch(
        f"{SERVERS_URL}/{server['id']}", json={"auto_approve_read_only": True}, headers=admin.headers
    )
    assert response.json()["auto_approve_read_only"] is True
    tools = client.get(f"{SERVERS_URL}/{server['id']}/tools", headers=admin.headers).json()
    assert tools[0]["requires_approval"] is False

    run_id = run_workflow_with_mcp_call(client, admin, llm, "Contoso")

    # The read-only tool ran straight away: nothing waited for a reviewer.
    assert client.get("/api/v1/approvals", headers=admin.headers).json() == []
    run = client.get(f"/api/v1/runs/{run_id}", headers=admin.headers).json()
    assert run["status"] == "completed"
    assert run["tool_calls"][-1]["output"] == "Contoso: account manager is Dana Wu"
    [updated] = client.get(
        "/api/v1/audit-events", params={"action": "mcp_server.updated"}, headers=admin.headers
    ).json()
    assert updated["details"] == {"name": "crm", "auto_approve_read_only": True}


def test_only_admins_change_approval_settings(
    client: TestClient, admin: Account, make_account: Any
) -> None:
    server = add_server(client, admin)
    member = make_account("member@acme.example.com", "Other")
    client.post("/api/v1/members", json={"email": member.email, "role": "approver"}, headers=admin.headers)
    headers = {**member.headers, "X-Organization-ID": admin.org_id}
    response = client.patch(f"{SERVERS_URL}/{server['id']}", json={"require_approval": False}, headers=headers)
    assert response.status_code == 403
