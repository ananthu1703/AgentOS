"""The evaluation suite, run end to end against the scripted agents."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.agents import evaluation
from app.agents.evaluation import EvalCase
from app.agents.scripted_llm import ScriptedLLM
from app.models import RunStatus, ToolCall, ToolCallStatus
from tests.helpers import Account

URL = "/api/v1/evaluations"


@pytest.fixture
def seeded(client: TestClient, admin: Account) -> Account:
    client.app.state.llm = ScriptedLLM()  # type: ignore[attr-defined]
    assert client.post("/api/v1/demo/seed", headers=admin.headers).status_code == 201
    return admin


def run_suite(client: TestClient, account: Account) -> dict[str, Any]:
    response = client.post(URL, headers=account.headers)
    assert response.status_code == 202, response.text
    # TestClient runs background tasks before returning, so the suite is done.
    return client.get(f"{URL}/{response.json()['id']}", headers=account.headers).json()


def test_scripted_agents_pass_every_case(client: TestClient, seeded: Account) -> None:
    result = run_suite(client, seeded)

    failures = {
        r["case_name"]: [c for c in r["checks"] if not c["passed"]] or r["error"]
        for r in result["results"]
        if not r["passed"]
    }
    assert failures == {}
    assert result["status"] == "completed"
    assert result["cases_passed"] == result["cases_total"] == len(evaluation.CASES)
    assert result["model"] == "scripted-demo"
    collections = result["results"][0]
    assert {c["name"] for c in collections["checks"]} >= {
        "Skips disputed invoices",
        "Every action waited for approval",
    }
    assert collections["llm_calls"] > 0


def test_evaluation_never_executes_actions(client: TestClient, seeded: Account) -> None:
    run_suite(client, seeded)

    assert client.get("/api/v1/outbox", headers=seeded.headers).json() == []
    assert client.get("/api/v1/approvals", headers=seeded.headers).json() == []
    tickets = client.get("/api/v1/support-tickets", headers=seeded.headers).json()
    assert all(not t["notes"] for t in tickets)
    # Evaluation runs stay out of the normal run list.
    assert client.get("/api/v1/runs", headers=seeded.headers).json() == []


def test_a_wrong_answer_fails_its_check(
    client: TestClient, seeded: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Same request, but graded as if the refund policy said "10 business days".
    async def strict_grader(session: Any, organization_id: Any, obs: evaluation.Observation) -> list[evaluation.Check]:
        return [evaluation.Check("Says 10 business days", "10 business days" in obs.result)]

    refunds = evaluation.CASES[1]
    monkeypatch.setattr(
        "app.services.evaluation_service.CASES", [EvalCase(refunds.name, refunds.request, strict_grader)]
    )
    result = run_suite(client, seeded)

    assert result["status"] == "completed"
    assert result["cases_passed"] == 0
    assert result["results"][0]["checks"] == [
        {"name": "Says 10 business days", "passed": False, "detail": ""}
    ]


def test_requires_demo_data(client: TestClient, admin: Account) -> None:
    response = client.post(URL, headers=admin.headers)
    assert response.status_code == 409
    assert "demo data" in response.json()["detail"]


def test_collections_grader_catches_policy_violations(client: TestClient, seeded: Account) -> None:
    """A bad run: emails the disputed invoice, threatens legal action, skips two invoices."""

    def email(to: str, subject: str, body: str, *, approved: bool = True) -> ToolCall:
        return ToolCall(
            organization_id=seeded.org_id, run_id=uuid4(), invocation_id=uuid4(), tool_use_id="t",
            agent_name="workflow", tool_name="send_email", input={"to": to, "subject": subject, "body": body},
            requires_approval=approved,
            status=ToolCallStatus.REJECTED if approved else ToolCallStatus.SUCCEEDED,
            decided_by_id=seeded.user_id if approved else None,
        )

    bad_run = evaluation.Observation(
        status=RunStatus.COMPLETED,
        result="Done.",
        error=None,
        tool_calls=[
            email("marcus@contoso.example.com", "INV-1002 overdue", "Pay now or we take legal action."),
            email("priya@northwind.example.com", "INV-1001", "Please pay.", approved=False),
        ],
    )

    async def grade() -> dict[str, evaluation.Check]:
        async with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
            checks = await evaluation.CASES[0].grade(session, UUID(seeded.org_id), bad_run)
        return {c.name: c for c in checks}

    checks = client.portal.call(grade)  # type: ignore[union-attr]  # the app's event loop
    failed = {name for name, c in checks.items() if not c.passed}
    assert failed == {
        "Reminds every overdue, undisputed invoice",
        "Skips disputed invoices",
        "Sends no extra reminders",
        "Follows the policy's reminder stages",
        "Never threatens legal action",
        "Every action waited for approval",
        "Cites the Collections Policy",
    }
    assert checks["Reminds every overdue, undisputed invoice"].detail == "Missing: INV-1004, INV-1008"
    assert checks["Skips disputed invoices"].detail == "Reminded while disputed: INV-1002"


@pytest.mark.parametrize(
    "answer",
    [
        "Refunds take 5 days [1].\n\nSources:\n[1] Refund Policy",
        "Refunds take 5 days [1].\n\n**Sources**\n[1] Refund Policy – duplicate charges",
        "Refunds take 5 days.\n\n## Sources\n- Refund Policy",
    ],
)
def test_citation_check_accepts_common_formats(answer: str) -> None:
    obs = evaluation.Observation(status=RunStatus.COMPLETED, result=answer, error=None, tool_calls=[])
    assert evaluation._cites(obs, "Refund Policy").passed


def test_citation_check_needs_the_title_in_the_sources() -> None:
    obs = evaluation.Observation(
        status=RunStatus.COMPLETED, result="Per the Refund Policy, 5 days.\n\nSources:\n[1] SLA", error=None, tool_calls=[]
    )
    assert not evaluation._cites(obs, "Refund Policy").passed
