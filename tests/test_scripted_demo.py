"""The four demo scenarios, end to end, with the scripted LLM (LLM_PROVIDER=scripted)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.scripted_llm import DEMO_REQUESTS, ScriptedLLM
from tests.helpers import Account

RUNS_URL = "/api/v1/runs"
APPROVALS_URL = "/api/v1/approvals"
COLLECTIONS, REFUNDS, TICKETS, RECEIVABLES = DEMO_REQUESTS


@pytest.fixture
def seeded(client: TestClient, admin: Account) -> Account:
    client.app.state.llm = ScriptedLLM()  # type: ignore[attr-defined]
    assert client.post("/api/v1/demo/seed", headers=admin.headers).status_code == 201
    return admin


def start(client: TestClient, account: Account, request: str) -> dict[str, Any]:
    response = client.post(RUNS_URL, json={"request": request}, headers=account.headers)
    assert response.status_code == 202
    return get_run(client, account, response.json()["id"])


def get_run(client: TestClient, account: Account, run_id: str) -> dict[str, Any]:
    return client.get(f"{RUNS_URL}/{run_id}", headers=account.headers).json()


def pending(client: TestClient, account: Account) -> list[dict[str, Any]]:
    return client.get(APPROVALS_URL, headers=account.headers).json()


def decide(client: TestClient, account: Account, call: dict[str, Any], decision: str, **body: Any) -> None:
    url = f"{APPROVALS_URL}/{call['id']}/{decision}"
    assert client.post(url, json=body, headers=account.headers).status_code == 200


def test_overdue_invoice_follow_up(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, COLLECTIONS)

    assert run["status"] == "awaiting_approval"
    # All three reminders are queued for review at once; the disputed invoice is skipped.
    emails = {c["input"]["subject"].split(":")[0]: c for c in pending(client, seeded)}
    assert set(emails) == {"Final notice", "Second reminder", "Friendly reminder"}
    assert emails["Final notice"]["input"]["to"] == "priya@northwind.example.com"
    assert "1.5% per month" in emails["Final notice"]["input"]["body"]
    assert "INV-1002" not in str(emails)

    for call in emails.values():
        decide(client, seeded, call, "approve")

    run = get_run(client, seeded, run["id"])
    assert run["status"] == "completed"
    assert [i["agent_name"] for i in run["invocations"]] == [
        "orchestrator", "data_analyst", "research", "workflow",
    ]
    assert "INV-1002" in run["result"] and "open dispute ticket" in run["result"]
    assert "Sources:" in run["result"]
    assert len(client.get("/api/v1/outbox", headers=seeded.headers).json()) == 3
    # Resuming past still-pending calls doesn't request (and audit) them again.
    requested = client.get(
        "/api/v1/audit-events", params={"action": "tool.approval_requested"}, headers=seeded.headers
    ).json()
    assert len(requested) == 3


def test_rejected_reminder_is_reported(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, COLLECTIONS)
    for call in pending(client, seeded):
        if call["input"]["subject"].startswith("Final notice"):
            decide(client, seeded, call, "reject", comment="Call Priya first")
        else:
            decide(client, seeded, call, "approve")

    run = get_run(client, seeded, run["id"])
    assert run["status"] == "completed"
    assert "Call Priya first" in run["result"]
    assert len(client.get("/api/v1/outbox", headers=seeded.headers).json()) == 2


def test_document_question_is_answered_with_citations(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, REFUNDS)

    assert run["status"] == "completed"
    assert "Duplicate charges are always refunded in full within 5 business days.[1]" in run["result"]
    assert "Sources:\n[1] Refund Policy:" in run["result"]


def test_support_tickets_breaching_sla_are_flagged(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, TICKETS)

    assert run["status"] == "awaiting_approval"
    flagged = {c["input"]["ticket_id"] for c in pending(client, seeded)}
    tickets = {
        t["subject"]: t for t in client.get("/api/v1/support-tickets", headers=seeded.headers).json()
    }
    sso = tickets["SSO login failing for new users"]  # urgent, open 2 days
    dispute = tickets["Invoice INV-1002 amount disputed"]  # high, open 12 days
    assert {sso["id"], dispute["id"]} <= flagged
    assert tickets["Feature request: Slack notifications"]["id"] not in flagged  # low priority

    for call in pending(client, seeded):
        decide(client, seeded, call, "approve")

    assert get_run(client, seeded, run["id"])["status"] == "completed"
    sso = next(
        t for t in client.get("/api/v1/support-tickets", headers=seeded.headers).json()
        if t["id"] == sso["id"]
    )
    assert sso["notes"].startswith("SLA breach: urgent ticket open for")


def test_receivables_report(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, RECEIVABLES)

    assert run["status"] == "completed"
    report = run["result"]
    assert report.startswith("## Accounts receivable by customer")
    assert "| Contoso Ltd | 1 | $12,500.00 | $12,500.00 | $3,300.00 |" in report
    assert "| **Total** | 6 | $26,280.50 | $19,930.50 | $27,900.00 |" in report


def test_other_requests_explain_scripted_mode(client: TestClient, seeded: Account) -> None:
    run = start(client, seeded, "Write a poem about invoices")
    # "invoices" alone matches no scenario, so the orchestrator explains the mode.
    assert run["status"] == "completed"
    assert run["result"].startswith("Scripted demo mode is on")
    assert run["usage"]["cost_usd"] in (None, "0", "0.000000", 0)


def test_decisions_made_while_the_run_is_busy_are_not_lost(
    client: TestClient, seeded: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reviewer approves everything before the run has even paused.

    decide_tool_call only resumes runs that are paused, so if the run then
    paused anyway it would wait forever. It must notice and carry on.
    """
    from sqlalchemy import text

    from app.agents import runtime

    original_pause = runtime._pause_run

    async def approve_everything_first(session, run):  # noqa: ANN001, ANN202
        async with session.bind.begin() as conn:  # another connection: a "concurrent" reviewer
            await conn.execute(
                text("UPDATE tool_calls SET status = 'approved', decided_by_id = :user "
                     "WHERE run_id = :run AND status = 'pending_approval'"),
                {"user": seeded.user_id, "run": run.id},
            )
        return await original_pause(session, run)

    monkeypatch.setattr(runtime, "_pause_run", approve_everything_first)

    run = start(client, seeded, COLLECTIONS)

    assert run["status"] == "completed"
    assert len(client.get("/api/v1/outbox", headers=seeded.headers).json()) == 3
