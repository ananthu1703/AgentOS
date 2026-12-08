import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.llm import LLMConfigurationError, compute_cost_usd
from tests.fake_llm import FakeLLM, refusal, text, tool_use
from tests.helpers import Account

RUNS_URL = "/api/v1/runs"
APPROVALS_URL = "/api/v1/approvals"


@pytest.fixture
def llm(client: TestClient) -> FakeLLM:
    fake = FakeLLM()
    client.app.state.llm = fake  # type: ignore[attr-defined]
    return fake


def start_run(client: TestClient, account: Account, request: str = "Do the thing") -> str:
    response = client.post(RUNS_URL, json={"request": request}, headers=account.headers)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    return response.json()["id"]


def get_run(client: TestClient, account: Account, run_id: str) -> dict[str, Any]:
    response = client.get(f"{RUNS_URL}/{run_id}", headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()


def audit_actions(client: TestClient, admin: Account) -> list[str]:
    events = client.get("/api/v1/audit-events", params={"limit": 100}, headers=admin.headers)
    return [e["action"] for e in reversed(events.json())]  # oldest first


def script_delegated_create_task(llm: FakeLLM) -> None:
    """Orchestrator delegates; task manager wants to create a task (needs approval)."""
    llm.script(
        "orchestrator",
        tool_use("orch_1", "delegate_to_agent", {"agent": "workflow", "task": "Create a task to chase invoice 42"}),
        text("Done: a follow-up task was handled."),
    )
    llm.script(
        "workflow",
        tool_use("tm_1", "create_task", {"title": "Chase invoice 42", "description": "Overdue 30 days"}),
        text("Created the task."),
    )


# --- Basic execution -------------------------------------------------------------


def test_run_answered_directly(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    llm.script("orchestrator", text("Hello! How can I help?"))

    run_id = start_run(client, admin, "Hi")
    run = get_run(client, admin, run_id)

    assert run["status"] == "completed"
    assert run["result"] == "Hello! How can I help?"
    assert run["completed_at"] is not None
    assert [i["agent_name"] for i in run["invocations"]] == ["orchestrator"]
    assert run["usage"] == {
        "llm_calls": 1,
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cost_usd": "0.001400",  # 100 * $4/M + 50 * $20/M
    }
    assert audit_actions(client, admin)[-2:] == ["run.created", "run.completed"]


def test_delegation_with_read_only_tool(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    client.post("/api/v1/tasks", json={"title": "Existing"}, headers=admin.headers)
    llm.script(
        "orchestrator",
        tool_use("orch_1", "delegate_to_agent", {"agent": "workflow", "task": "List open tasks"}),
        text("You have 1 pending task."),
    )
    llm.script(
        "workflow",
        tool_use("tm_1", "list_tasks", {"status": "pending"}),
        text("There is 1 pending task: Existing."),
    )

    run = get_run(client, admin, start_run(client, admin, "What's open?"))

    assert run["status"] == "completed"
    assert run["result"] == "You have 1 pending task."
    orchestrator, specialist = run["invocations"]
    assert specialist["agent_name"] == "workflow"
    assert specialist["parent_id"] == orchestrator["id"]
    assert specialist["result"] == "There is 1 pending task: Existing."
    assert [(c["tool_name"], c["status"]) for c in run["tool_calls"]] == [
        ("delegate_to_agent", "succeeded"),
        ("list_tasks", "succeeded"),
    ]
    # The specialist's tool result reached Claude, and its answer reached the orchestrator.
    tm_followup = llm.calls_for("workflow")[1]
    [listed] = json.loads(tm_followup[-1]["content"][0]["content"])
    assert listed["title"] == "Existing"
    orch_followup = llm.calls_for("orchestrator")[1]
    assert orch_followup[-1]["content"][0]["content"] == "There is 1 pending task: Existing."
    assert run["usage"]["llm_calls"] == 4


def test_conversation_is_append_only(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    """Each request must extend the previous one unchanged (thinking blocks included)."""
    llm.script(
        "orchestrator",
        tool_use("orch_1", "delegate_to_agent", {"agent": "workflow", "task": "List tasks"}),
        text("Done."),
    )
    llm.script("workflow", tool_use("tm_1", "list_tasks", {"status": "any"}), text("None."))

    start_run(client, admin)

    first, second = llm.calls_for("orchestrator")
    assert second[: len(first)] == first
    assert second[len(first)]["content"][0] == {
        "type": "thinking", "thinking": "", "signature": "sig-orch_1"
    }


# --- Human approval --------------------------------------------------------------


def test_sensitive_tool_pauses_run_until_approved(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    script_delegated_create_task(llm)

    run_id = start_run(client, admin, "Chase invoice 42")
    paused = get_run(client, admin, run_id)

    assert paused["status"] == "awaiting_approval"
    assert client.get("/api/v1/tasks", headers=admin.headers).json() == []  # nothing happened
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()
    assert pending["tool_name"] == "create_task"
    assert pending["input"] == {"title": "Chase invoice 42", "description": "Overdue 30 days"}
    assert pending["run_id"] == run_id

    response = client.post(
        f"{APPROVALS_URL}/{pending['id']}/approve", json={"comment": "OK"}, headers=admin.headers
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    run = get_run(client, admin, run_id)
    assert run["status"] == "completed"
    assert run["result"] == "Done: a follow-up task was handled."
    [task] = client.get("/api/v1/tasks", headers=admin.headers).json()
    assert task["title"] == "Chase invoice 42"
    assert task["created_by_id"] == admin.user_id  # on behalf of the run's creator
    create_call = next(c for c in run["tool_calls"] if c["tool_name"] == "create_task")
    assert create_call["status"] == "succeeded"
    assert create_call["decided_by_id"] == admin.user_id
    assert client.get(APPROVALS_URL, headers=admin.headers).json() == []
    # Each agent was asked exactly the scripted number of times (no re-execution).
    assert len(llm.calls_for("workflow")) == 2
    assert len(llm.calls_for("orchestrator")) == 2


def test_approval_flow_is_audited(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    script_delegated_create_task(llm)
    start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()
    client.post(f"{APPROVALS_URL}/{pending['id']}/approve", json={}, headers=admin.headers)

    actions = audit_actions(client, admin)

    assert actions[actions.index("run.created"):] == [
        "run.created",
        "tool.approval_requested",
        "tool.approved",
        "task.created",
        "tool.executed",  # create_task
        "tool.executed",  # delegate_to_agent
        "run.completed",
    ]
    events = client.get("/api/v1/audit-events", params={"action": "task.created"}, headers=admin.headers).json()
    assert events[0]["actor_type"] == "agent"
    assert events[0]["details"]["agent"] == "workflow"
    assert events[0]["details"]["approved_by"] == admin.user_id


def test_rejected_action_is_reported_to_agent(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    script_delegated_create_task(llm)
    run_id = start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()

    client.post(
        f"{APPROVALS_URL}/{pending['id']}/reject",
        json={"comment": "Already handled by finance"},
        headers=admin.headers,
    )

    run = get_run(client, admin, run_id)
    assert run["status"] == "completed"
    assert client.get("/api/v1/tasks", headers=admin.headers).json() == []
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["is_error"] is True
    assert "rejected" in tool_result["content"]
    assert "Already handled by finance" in tool_result["content"]


def test_cannot_decide_twice(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    script_delegated_create_task(llm)
    start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()
    client.post(f"{APPROVALS_URL}/{pending['id']}/approve", json={}, headers=admin.headers)

    response = client.post(f"{APPROVALS_URL}/{pending['id']}/reject", json={}, headers=admin.headers)

    assert response.status_code == 409


def test_member_cannot_approve(
    client: TestClient, admin: Account, make_account: Callable[..., Account], llm: FakeLLM
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post("/api/v1/members", json={"email": bob.email, "role": "member"}, headers=admin.headers)
    script_delegated_create_task(llm)
    start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()

    response = client.post(
        f"{APPROVALS_URL}/{pending['id']}/approve", json={}, headers=bob.headers_for(admin.org_id)
    )

    assert response.status_code == 403


def test_approver_role_can_approve(
    client: TestClient, admin: Account, make_account: Callable[..., Account], llm: FakeLLM
) -> None:
    carol = make_account("carol@other.example.com", "Carol's Org")
    client.post("/api/v1/members", json={"email": carol.email, "role": "approver"}, headers=admin.headers)
    script_delegated_create_task(llm)
    run_id = start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()

    response = client.post(
        f"{APPROVALS_URL}/{pending['id']}/approve", json={}, headers=carol.headers_for(admin.org_id)
    )

    assert response.status_code == 200
    assert get_run(client, admin, run_id)["status"] == "completed"


# --- Failures ----------------------------------------------------------------------


def test_refusal_fails_run(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    llm.script("orchestrator", refusal("cyber"))

    run = get_run(client, admin, start_run(client, admin))

    assert run["status"] == "failed"
    assert run["error"] == "Agent 'orchestrator' declined the request (cyber)"
    assert run["usage"]["llm_calls"] == 1  # usage still recorded


def test_api_error_fails_run_without_leaking_details(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    llm.script("orchestrator", RuntimeError("secret connection string"))

    run = get_run(client, admin, start_run(client, admin))

    assert run["status"] == "failed"
    assert run["error"] == "Internal error while running agents (RuntimeError)"
    assert "run.failed" in audit_actions(client, admin)


def test_missing_credentials_give_clear_error(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    llm.script("orchestrator", LLMConfigurationError("Claude API credentials are not configured"))

    run = get_run(client, admin, start_run(client, admin))

    assert run["error"] == "Claude API credentials are not configured"


def test_specialist_failure_is_reported_to_orchestrator(
    client: TestClient, admin: Account, llm: FakeLLM
) -> None:
    llm.script(
        "orchestrator",
        tool_use("orch_1", "delegate_to_agent", {"agent": "workflow", "task": "x"}),
        text("The specialist could not help."),
    )
    llm.script("workflow", refusal("bio"))

    run = get_run(client, admin, start_run(client, admin))

    assert run["status"] == "completed"
    assert run["invocations"][1]["status"] == "failed"
    tool_result = llm.calls_for("orchestrator")[1][-1]["content"][0]
    assert tool_result["is_error"] is True
    assert "declined" in tool_result["content"]


def test_unknown_tool_is_reported_to_agent(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    llm.script(
        "orchestrator",
        tool_use("orch_1", "drop_database", {}),
        text("I can't do that."),
    )

    run = get_run(client, admin, start_run(client, admin))

    assert run["status"] == "completed"
    tool_result = llm.calls_for("orchestrator")[1][-1]["content"][0]
    assert tool_result == {
        "type": "tool_result", "tool_use_id": "orch_1",
        "content": "Unknown tool 'drop_database'", "is_error": True,
    }


# --- Multi-tenancy -------------------------------------------------------------------


def test_runs_and_approvals_are_isolated_between_organizations(
    client: TestClient, admin: Account, make_account: Callable[..., Account], llm: FakeLLM
) -> None:
    other = make_account("other@globex.example.com", "Globex")
    script_delegated_create_task(llm)
    run_id = start_run(client, admin)
    [pending] = client.get(APPROVALS_URL, headers=admin.headers).json()

    assert client.get(f"{RUNS_URL}/{run_id}", headers=other.headers).status_code == 404
    assert client.get(RUNS_URL, headers=other.headers).json() == []
    assert client.get(APPROVALS_URL, headers=other.headers).json() == []
    response = client.post(f"{APPROVALS_URL}/{pending['id']}/approve", json={}, headers=other.headers)
    assert response.status_code == 404


def test_list_runs(client: TestClient, admin: Account, llm: FakeLLM) -> None:
    llm.script("orchestrator", text("one"), text("two"))
    first = start_run(client, admin, "first")
    second = start_run(client, admin, "second")

    runs = client.get(RUNS_URL, headers=admin.headers).json()

    assert [r["id"] for r in runs] == [second, first]  # newest first


def test_create_run_validation(client: TestClient, admin: Account) -> None:
    response = client.post(RUNS_URL, json={"request": "   "}, headers=admin.headers)
    assert response.status_code == 422


# --- Pricing -----------------------------------------------------------------------


def test_cost_includes_cache_tokens() -> None:
    response = text("x")
    response = response.__class__(
        **{**response.__dict__, "input_tokens": 1_000_000, "output_tokens": 0,
           "cache_creation_input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000}
    )
    assert compute_cost_usd(response) == Decimal("9.200000")  # $4 + $5 + $0.20


def test_cost_is_none_for_unknown_model() -> None:
    response = text("x")
    response = response.__class__(**{**response.__dict__, "model": "some-future-model"})
    assert compute_cost_usd(response) is None
