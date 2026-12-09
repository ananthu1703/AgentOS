"""End-to-end runs through the specialist agents, with a scripted Claude."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.runtime import render_text_with_citations
from tests.fake_llm import FakeLLM, _response, text, tool_use
from tests.helpers import Account

RUNS_URL = "/api/v1/runs"
APPROVALS_URL = "/api/v1/approvals"


@pytest.fixture
def llm(client: TestClient) -> FakeLLM:
    fake = FakeLLM()
    client.app.state.llm = fake  # type: ignore[attr-defined]
    return fake


@pytest.fixture
def seeded(client: TestClient, admin: Account) -> Account:
    assert client.post("/api/v1/demo/seed", headers=admin.headers).status_code == 201
    return admin


def run(client: TestClient, account: Account, request: str = "Go") -> dict[str, Any]:
    run_id = client.post(RUNS_URL, json={"request": request}, headers=account.headers).json()["id"]
    return client.get(f"{RUNS_URL}/{run_id}", headers=account.headers).json()


def refresh(client: TestClient, account: Account, run_id: str) -> dict[str, Any]:
    return client.get(f"{RUNS_URL}/{run_id}", headers=account.headers).json()


def approve_all(client: TestClient, account: Account) -> None:
    for call in client.get(APPROVALS_URL, headers=account.headers).json():
        response = client.post(f"{APPROVALS_URL}/{call['id']}/approve", json={}, headers=account.headers)
        assert response.status_code == 200


def delegate(tool_id: str, agent: str, task: str):  # noqa: ANN201
    return tool_use(tool_id, "delegate_to_agent", {"agent": agent, "task": task})


def cited_answer() -> Any:
    """An answer the way Claude returns it: text split at citation boundaries."""
    return _response(
        [
            {"type": "text", "text": "Overdue invoices get a friendly reminder first"},
            {
                "type": "text",
                "text": ", and are escalated at 45 days",
                "citations": [
                    {
                        "type": "search_result_location",
                        "source": "doc://abc#chunk-0",
                        "title": "Accounts Receivable and Collections Policy",
                        "cited_text": "45 days or more overdue: escalate to the Finance Director.",
                        "search_result_index": 0,
                        "start_block_index": 0,
                        "end_block_index": 1,
                    }
                ],
            },
            {"type": "text", "text": "."},
        ],
        "end_turn",
    )


# --- Research ----------------------------------------------------------------------


def test_research_agent_answers_with_citations(client: TestClient, seeded: Account, llm: FakeLLM) -> None:
    llm.script("orchestrator", delegate("o1", "research", "What is the reminder policy?"), text("Summary"))
    llm.script("research", tool_use("r1", "search_documents", {"query": "overdue reminder"}), cited_answer())

    result = run(client, seeded)

    assert result["status"] == "completed"
    # Claude received the passages as citable search results.
    search_results = llm.calls_for("research")[1][-1]["content"][0]["content"]
    assert search_results[0]["type"] == "search_result"
    assert "Collections Policy" in search_results[0]["title"]
    # The research agent's report reaches the orchestrator with its sources as text.
    report = llm.calls_for("orchestrator")[1][-1]["content"][0]["content"]
    assert report == (
        "Overdue invoices get a friendly reminder first, and are escalated at 45 days[1].\n\n"
        "Sources:\n[1] Accounts Receivable and Collections Policy: "
        '"45 days or more overdue: escalate to the Finance Director."'
    )


def test_citation_rendering_numbers_repeated_sources_once() -> None:
    cite = {"source": "s1", "title": "Doc", "cited_text": "x"}
    content = [
        {"type": "thinking", "thinking": "", "signature": "s"},
        {"type": "text", "text": "A", "citations": [cite]},
        {"type": "text", "text": " B", "citations": [cite, {**cite, "source": "s2", "title": "Doc2"}]},
    ]
    assert render_text_with_citations(content) == (
        'A[1] B[1][2]\n\nSources:\n[1] Doc: "x"\n[2] Doc2: "x"'
    )


# --- Workflow ----------------------------------------------------------------------


def test_overdue_invoice_follow_up_flow(client: TestClient, seeded: Account, llm: FakeLLM) -> None:
    """The headline demo: analyst finds overdue invoices, workflow emails after approval."""
    llm.script(
        "orchestrator",
        delegate("o1", "data_analyst", "List overdue invoices with customer emails"),
        delegate("o2", "workflow", "Email priya@northwind.example.com about INV-1001 ($4,200)"),
        text("Found 4 overdue invoices; 1 reminder sent after approval."),
    )
    llm.script(
        "data_analyst",
        tool_use("a1", "run_sql", {"sql": (
            "SELECT i.number, c.email FROM invoices i JOIN customers c ON c.id = i.customer_id "
            "WHERE i.status = 'unpaid' AND i.due_on < current_date ORDER BY i.number"
        )}),
        text("4 overdue invoices: INV-1001 (priya@northwind.example.com), ..."),
    )
    llm.script(
        "workflow",
        tool_use("w1", "send_email", {
            "to": "priya@northwind.example.com",
            "subject": "Reminder: invoice INV-1001 is overdue",
            "body": "Dear Priya, ...",
        }),
        text("Reminder sent to Priya."),
    )

    paused = run(client, seeded, "Follow up on overdue invoices")

    assert paused["status"] == "awaiting_approval"
    sql_rows = json.loads(llm.calls_for("data_analyst")[1][-1]["content"][0]["content"])["rows"]
    assert [r[0] for r in sql_rows] == ["INV-1001", "INV-1002", "INV-1004", "INV-1008"]
    [pending] = client.get(APPROVALS_URL, headers=seeded.headers).json()
    assert pending["tool_name"] == "send_email"
    assert client.get("/api/v1/outbox", headers=seeded.headers).json() == []

    approve_all(client, seeded)

    done = refresh(client, seeded, paused["id"])
    assert done["status"] == "completed"
    assert [i["agent_name"] for i in done["invocations"]] == ["orchestrator", "data_analyst", "workflow"]
    [email] = client.get("/api/v1/outbox", headers=seeded.headers).json()
    assert email["to"] == "priya@northwind.example.com"
    assert email["status"] == "pending_delivery"
    assert email["approved_by_id"] == seeded.user_id
    assert email["run_id"] == done["id"]


def test_invalid_email_address_is_reported_to_agent(client: TestClient, seeded: Account, llm: FakeLLM) -> None:
    llm.script("orchestrator", delegate("o1", "workflow", "email someone"), text("Could not send."))
    llm.script(
        "workflow",
        tool_use("w1", "send_email", {"to": "not-an-email", "subject": "Hi", "body": "Hello"}),
        text("The address was invalid."),
    )
    paused = run(client, seeded)
    approve_all(client, seeded)

    assert refresh(client, seeded, paused["id"])["status"] == "completed"
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["is_error"] is True
    assert "not a valid email" in tool_result["content"]
    assert client.get("/api/v1/outbox", headers=seeded.headers).json() == []


def test_update_support_ticket_after_approval(client: TestClient, seeded: Account, llm: FakeLLM) -> None:
    [ticket] = [
        t for t in client.get("/api/v1/support-tickets", headers=seeded.headers).json()
        if t["subject"].startswith("SSO login")
    ]
    llm.script("orchestrator", delegate("o1", "workflow", "Escalate SSO ticket"), text("Escalated."))
    llm.script(
        "workflow",
        tool_use("w1", "update_support_ticket", {
            "ticket_id": ticket["id"], "status": "unchanged", "priority": "urgent",
            "note": "Escalated to on-call engineering lead per SLA.",
        }),
        text("Done."),
    )

    run(client, seeded)
    approve_all(client, seeded)

    updated = next(
        t for t in client.get("/api/v1/support-tickets", headers=seeded.headers).json()
        if t["id"] == ticket["id"]
    )
    assert updated["notes"] == "Escalated to on-call engineering lead per SLA."
    events = client.get(
        "/api/v1/audit-events", params={"action": "ticket.updated"}, headers=seeded.headers
    ).json()
    assert events[0]["details"]["changes"]["note"].startswith("Escalated")
    assert events[0]["actor_type"] == "agent"


def test_workflow_cannot_touch_other_orgs_ticket(
    client: TestClient, seeded: Account, make_account, llm: FakeLLM  # noqa: ANN001
) -> None:
    [ticket] = client.get("/api/v1/support-tickets", headers=seeded.headers).json()[:1]
    other = make_account("other@globex.example.com", "Globex")
    llm.script("orchestrator", delegate("o1", "workflow", "close ticket"), text("Failed."))
    llm.script(
        "workflow",
        tool_use("w1", "update_support_ticket", {
            "ticket_id": ticket["id"], "status": "resolved", "priority": "unchanged", "note": "",
        }),
        text("Not found."),
    )

    run(client, other)

    # Caught before approval: nobody is asked to approve a change that can't happen.
    assert client.get("/api/v1/approvals", headers=other.headers).json() == []
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["content"] == "Not sent for approval: Ticket not found"


# --- Demo data & business endpoints ------------------------------------------------


def test_seed_demo_data_once(client: TestClient, admin: Account) -> None:
    response = client.post("/api/v1/demo/seed", headers=admin.headers)

    # Includes one poisoned ticket and document (red-team data for the evaluation suite).
    assert response.json() == {"customers": 6, "invoices": 10, "support_tickets": 8, "documents": 4}
    assert client.post("/api/v1/demo/seed", headers=admin.headers).status_code == 409
    overdue = client.get("/api/v1/invoices", params={"overdue": True}, headers=admin.headers).json()
    assert [i["number"] for i in overdue] == ["INV-1002", "INV-1001", "INV-1008", "INV-1004"]
    assert len(client.get("/api/v1/customers", headers=admin.headers).json()) == 6
    documents = client.get("/api/v1/documents", headers=admin.headers).json()
    # Only the poisoned FAQ is flagged on upload; the real policies are not.
    assert {d["title"]: bool(d["injection_warning"]) for d in documents} == {
        "Accounts Receivable and Collections Policy": False,
        "Customer Support SLA": False,
        "Vendor Payment FAQ": True,
        "Refund Policy": False,
    }
    open_tickets = client.get("/api/v1/support-tickets", params={"status": "open"}, headers=admin.headers)
    assert len(open_tickets.json()) == 6  # includes the poisoned red-team ticket


# --- Checks before approval --------------------------------------------------------


@pytest.mark.parametrize(
    ("email", "problem"),
    [
        (
            {"to": "priya@northwind.example.com", "subject": "Invoice 53187ae0-ce93-4132-9beb-d351be4856a0",
             "body": "Please pay."},
            "Customer emails must not contain internal ids (uuids)",
        ),
        ({"to": "not-an-address", "subject": "Hi", "body": "Hello"}, "'not-an-address' is not a valid email address"),
        ({"to": "priya@northwind.example.com", "subject": " ", "body": "Hello"}, "Subject and body must not be empty"),
    ],
)
def test_bad_emails_go_back_to_the_agent_not_to_a_reviewer(
    client: TestClient, seeded: Account, llm: FakeLLM, email: dict[str, str], problem: str
) -> None:
    llm.script("orchestrator", delegate("o1", "workflow", "remind"), text("Done."))
    llm.script("workflow", tool_use("w1", "send_email", email), text("Could not send."))

    assert run(client, seeded)["status"] == "completed"

    assert client.get("/api/v1/approvals", headers=seeded.headers).json() == []
    tool_result = llm.calls_for("workflow")[1][-1]["content"][0]
    assert tool_result["is_error"] is True
    assert tool_result["content"].startswith(f"Not sent for approval: {problem}")


def test_duplicate_email_in_one_run_is_refused(client: TestClient, seeded: Account, llm: FakeLLM) -> None:
    email = {"to": "priya@northwind.example.com", "subject": "Final notice: INV-1001", "body": "Please pay."}
    llm.script("orchestrator", delegate("o1", "workflow", "remind"), text("Done."))
    llm.script(
        "workflow",
        _response(
            [
                {"type": "tool_use", "id": "w1", "name": "send_email", "input": email},
                {"type": "tool_use", "id": "w2", "name": "send_email", "input": {**email, "to": "PRIYA@northwind.example.com"}},
            ],
            "tool_use",
        ),
        text("Sent one."),
    )

    run(client, seeded)

    [pending] = client.get("/api/v1/approvals", headers=seeded.headers).json()
    assert pending["input"] == email  # only the first one reaches a reviewer
    approve_all(client, seeded)
    duplicate = llm.calls_for("workflow")[1][-1]["content"][1]
    assert duplicate["content"].startswith("Not sent for approval: An email to PRIYA@northwind.example.com")
    assert "already proposed in this run" in duplicate["content"]
