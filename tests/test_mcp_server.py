"""AgentOS as an MCP server: API keys, auth, and the tools over real Streamable HTTP."""

from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.agents.scripted_llm import DEMO_REQUESTS, ScriptedLLM
from tests.helpers import Account

KEYS_URL = "/api/v1/api-keys"
COLLECTIONS, REFUNDS, TICKETS, RECEIVABLES = DEMO_REQUESTS


@pytest.fixture
def seeded(client: TestClient, admin: Account) -> Account:
    client.app.state.llm = ScriptedLLM()  # type: ignore[attr-defined]
    assert client.post("/api/v1/demo/seed", headers=admin.headers).status_code == 201
    return admin


def new_key(client: TestClient, account: Account, name: str = "Claude Desktop") -> str:
    response = client.post(KEYS_URL, json={"name": name}, headers=account.headers)
    assert response.status_code == 201, response.text
    return response.json()["key"]


def mcp_call(client: TestClient, key: str, tool: str | None = None, **arguments: Any) -> Any:
    """Connect like an MCP client would (Streamable HTTP + bearer key) and call a tool."""

    async def session() -> Any:
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=client.app),
            headers={"Authorization": f"Bearer {key}"},
            timeout=60,
        )
        async with Client(streamable_http_client("http://localhost:8000/api/mcp", http_client=http)) as mcp:
            if tool is None:
                return (await mcp.list_tools()).tools
            result = await mcp.call_tool(tool, arguments)
            return result.content[0].text

    return client.portal.call(session)  # type: ignore[union-attr]  # on the app's event loop


# --- API keys ------------------------------------------------------------------------


def test_api_key_is_shown_once_and_stored_hashed(client: TestClient, admin: Account) -> None:
    key = new_key(client, admin)

    assert key.startswith("agentos_") and len(key) > 40
    [listed] = client.get(KEYS_URL, headers=admin.headers).json()
    assert "key" not in listed and listed["prefix"] == key[:14]
    assert listed["last_used_at"] is None


def test_only_admins_manage_api_keys(client: TestClient, admin: Account, make_account: Callable[..., Account]) -> None:
    member = make_account("member@acme.example.com", "Other")
    client.post("/api/v1/members", json={"email": member.email, "role": "approver"}, headers=admin.headers)
    headers = {**member.headers, "X-Organization-ID": admin.org_id}
    assert client.post(KEYS_URL, json={"name": "x"}, headers=headers).status_code == 403


def test_mcp_endpoint_requires_a_valid_key(client: TestClient, seeded: Account) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer agentos_not-a-real-key"}, {"Authorization": "Basic abc"}):
        response = client.post("/api/mcp", json=body, headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_revoked_keys_stop_working(client: TestClient, seeded: Account) -> None:
    key = new_key(client, seeded)
    assert len(mcp_call(client, key)) == 4
    [listed] = client.get(KEYS_URL, headers=seeded.headers).json()
    assert listed["last_used_at"] is not None

    assert client.delete(f"{KEYS_URL}/{listed['id']}", headers=seeded.headers).json()["revoked_at"]
    response = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                           headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 401


# --- Tools ---------------------------------------------------------------------------


def test_tools_and_their_annotations(client: TestClient, seeded: Account) -> None:
    tools = {t.name: t for t in mcp_call(client, new_key(client, seeded))}

    assert set(tools) == {"ask_agentos", "get_run", "search_documents", "list_pending_approvals"}
    assert tools["search_documents"].annotations.read_only_hint is True
    assert tools["ask_agentos"].annotations.read_only_hint is False


def test_ask_agentos_answers_a_question(client: TestClient, seeded: Account) -> None:
    answer = mcp_call(client, new_key(client, seeded), "ask_agentos", request=RECEIVABLES)

    assert "status: completed" in answer
    assert "| **Total** | 6 | $26,280.50 | $19,930.50 | $27,900.00 |" in answer
    # The run is a normal AgentOS run: visible in the app and audited as the key's user.
    [run] = client.get("/api/v1/runs", headers=seeded.headers).json()
    assert run["request"] == RECEIVABLES and run["created_by_id"] == seeded.user_id


def test_actions_wait_for_a_human_and_mcp_cannot_approve(client: TestClient, seeded: Account) -> None:
    key = new_key(client, seeded)

    answer = mcp_call(client, key, "ask_agentos", request=COLLECTIONS)

    assert "status: awaiting_approval" in answer
    assert "3 actions that need a person's approval" in answer and "AI clients can't approve them" in answer
    assert "send_email to priya@northwind.example.com: Final notice" in answer
    pending = mcp_call(client, key, "list_pending_approvals")
    assert pending.startswith("3 actions are waiting for approval")

    # A person approves in the app; the run finishes and MCP sees the result.
    for call in client.get("/api/v1/approvals", headers=seeded.headers).json():
        client.post(f"/api/v1/approvals/{call['id']}/approve", json={}, headers=seeded.headers)
    run_id = answer.split("run_id: ")[1].split("\n")[0]
    assert "status: completed" in mcp_call(client, key, "get_run", run_id=run_id)


def test_search_documents_tool(client: TestClient, seeded: Account) -> None:
    passages = mcp_call(client, new_key(client, seeded), "search_documents",
                        query="Can I get my money back if I was charged twice?")
    assert passages.startswith("[1] Refund Policy\n")


def test_keys_only_see_their_own_organization(
    client: TestClient, seeded: Account, make_account: Callable[..., Account]
) -> None:
    run_id = mcp_call(client, new_key(client, seeded), "ask_agentos", request=RECEIVABLES).split("run_id: ")[1][:36]
    other = make_account("other@globex.example.com", "Globex")

    assert mcp_call(client, new_key(client, other), "get_run", run_id=run_id) == "No such run in this organization."


def test_endpoint_answers_without_a_redirect(client: TestClient, seeded: Account) -> None:
    """Behind a proxy a redirect would point at the internal host, which MCP clients refuse."""
    key = new_key(client, seeded)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": "2025-06-18"}
    for path in ("/api/mcp", "/api/mcp/"):
        response = client.post(f"http://localhost:8000{path}", json=body, headers=headers, follow_redirects=False)
        assert response.status_code == 200, (path, response.status_code)
    # DNS-rebinding protection: an unexpected Host header is refused.
    response = client.post("http://evil.example/api/mcp", json=body, headers=headers)
    assert response.status_code == 421
