"""The monitoring summary, after real (scripted) agent runs."""

from fastapi.testclient import TestClient

from app.agents.scripted_llm import DEMO_REQUESTS, ScriptedLLM
from tests.helpers import Account

COLLECTIONS, REFUNDS, _, _ = DEMO_REQUESTS


def test_summary_counts_runs_usage_tools_and_approvals(client: TestClient, admin: Account) -> None:
    client.app.state.llm = ScriptedLLM()  # type: ignore[attr-defined]
    client.post("/api/v1/demo/seed", headers=admin.headers)
    client.post("/api/v1/runs", json={"request": REFUNDS}, headers=admin.headers)
    client.post("/api/v1/runs", json={"request": COLLECTIONS}, headers=admin.headers)
    first, *others = client.get("/api/v1/approvals", headers=admin.headers).json()
    client.post(f"/api/v1/approvals/{first['id']}/reject", json={}, headers=admin.headers)
    for call in others:
        client.post(f"/api/v1/approvals/{call['id']}/approve", json={}, headers=admin.headers)
    client.post("/api/v1/evaluations", headers=admin.headers)  # excluded from monitoring

    summary = client.get("/api/v1/monitoring", params={"days": 7}, headers=admin.headers).json()

    assert summary["runs"] | {"avg_duration_seconds": None} == {
        "total": 2, "completed": 2, "failed": 0, "awaiting_approval": 0, "in_progress": 0,
        "success_rate": 1.0, "avg_duration_seconds": None,
    }
    assert summary["usage"]["llm_calls"] > 0
    assert summary["usage"]["p95_latency_ms"] is not None
    assert {a["agent_name"] for a in summary["agents"]} == {
        "orchestrator", "research", "data_analyst", "workflow",
    }
    tools = {t["tool_name"]: t for t in summary["tools"]}
    assert tools["send_email"] == {
        "tool_name": "send_email", "calls": 3, "failed": 0, "approved": 2, "rejected": 1,
    }
    assert summary["approvals"] | {"median_decision_seconds": None} == {
        "requested": 3, "approved": 2, "rejected": 1, "pending": 0, "median_decision_seconds": None,
    }
    assert len(summary["daily"]) == 8  # today and the 7 days before
    assert summary["daily"][-1]["runs"] == 2
    assert summary["latest_evaluation"]["cases_passed"] == summary["latest_evaluation"]["cases_total"]


def test_empty_organization(client: TestClient, admin: Account) -> None:
    summary = client.get("/api/v1/monitoring", headers=admin.headers).json()
    assert summary["runs"]["total"] == 0
    assert summary["runs"]["success_rate"] is None
    assert summary["usage"]["cost_usd"] == "0"
    assert summary["agents"] == summary["tools"] == []
    assert summary["latest_evaluation"] is None
