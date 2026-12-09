"""OpenTelemetry tracing: runs produce nested GenAI spans, stored for the trace view."""

from typing import Any

from fastapi.testclient import TestClient

from app import observability
from tests.fake_llm import FakeLLM, text, tool_use
from tests.helpers import Account
from tests.test_specialists import approve_all, delegate, run


def trace_of(client: TestClient, account: Account, run_id: str) -> list[dict[str, Any]]:
    observability.flush()
    response = client.get(f"/api/v1/runs/{run_id}/trace", headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_run_is_traced_as_nested_genai_spans(client: TestClient, admin: Account) -> None:
    client.post("/api/v1/demo/seed", headers=admin.headers)
    llm = FakeLLM()
    client.app.state.llm = llm  # type: ignore[attr-defined]
    llm.script("orchestrator", delegate("o1", "research", "Refund policy?"), text("Refunds take 5 days."))
    llm.script("research", tool_use("r1", "search_documents", {"query": "refund"}), text("5 business days."))

    finished = run(client, admin)
    spans = trace_of(client, admin, finished["id"])

    by_id = {s["span_id"]: s for s in spans}
    def path(span: dict[str, Any]) -> list[str]:
        names = [span["name"]]
        while span["parent_span_id"] in by_id:
            span = by_id[span["parent_span_id"]]
            names.insert(0, span["name"])
        return names

    paths = {" > ".join(path(s)) for s in spans}
    assert "agent_run > invoke_agent orchestrator > chat claude-opus-5-5" in paths
    assert (
        "agent_run > invoke_agent orchestrator > execute_tool delegate_to_agent > invoke_agent research"
        " > execute_tool search_documents"
    ) in paths
    assert {s["kind"] for s in spans} == {"run", "agent", "llm", "tool"}
    assert len({s["trace_id"] for s in spans}) == 1
    chat = next(s for s in spans if s["name"].startswith("chat"))
    assert chat["attributes"]["gen_ai.operation.name"] == "chat"
    assert chat["attributes"]["gen_ai.usage.output_tokens"] == 50
    assert all(s["status"] == "ok" for s in spans)
    assert all(s["duration_ms"] >= 0 for s in spans)


def test_a_paused_run_has_one_trace_per_execution(client: TestClient, admin: Account) -> None:
    client.post("/api/v1/demo/seed", headers=admin.headers)
    llm = FakeLLM()
    client.app.state.llm = llm  # type: ignore[attr-defined]
    email = {"to": "priya@northwind.example.com", "subject": "INV-1001", "body": "Please pay INV-1001."}
    llm.script("orchestrator", delegate("o1", "workflow", "Remind Priya"), text("Sent."))
    llm.script("workflow", tool_use("w1", "send_email", email), text("Sent."))

    paused = run(client, admin)
    approve_all(client, admin)
    spans = trace_of(client, admin, paused["id"])

    roots = [s for s in spans if s["kind"] == "run"]
    assert [r["attributes"]["agentos.run.outcome"] for r in roots] == ["paused", "completed"]
    assert len({s["trace_id"] for s in spans}) == 2
    first_workflow = next(s for s in spans if s["name"] == "invoke_agent workflow")
    assert first_workflow["attributes"]["agentos.paused_for_approval"] is True
    assert first_workflow["status"] == "ok"  # a pause isn't an error
    sent = next(s for s in spans if s["name"] == "execute_tool send_email")
    assert sent["attributes"]["agentos.tool.approved_by_human"] is True


def test_failures_are_marked_on_the_span(client: TestClient, admin: Account) -> None:
    llm = FakeLLM()
    client.app.state.llm = llm  # type: ignore[attr-defined]
    llm.script("orchestrator", RuntimeError("model exploded"))

    failed = run(client, admin)
    spans = trace_of(client, admin, failed["id"])

    root = next(s for s in spans if s["kind"] == "run")
    assert root["status"] == "error" and root["attributes"]["agentos.run.outcome"] == "failed"
    assert next(s for s in spans if s["kind"] == "llm")["status"] == "error"


def test_traces_are_private_to_the_organization(client: TestClient, admin: Account, make_account: Any) -> None:
    llm = FakeLLM()
    client.app.state.llm = llm  # type: ignore[attr-defined]
    llm.script("orchestrator", text("Hi."))
    finished = run(client, admin)
    other = make_account("other@globex.example.com", "Globex")
    assert client.get(f"/api/v1/runs/{finished['id']}/trace", headers=other.headers).status_code == 404


def test_a_run_is_claimed_while_spans_reference_it(client: TestClient, admin: Account) -> None:
    """Regression: inserting rows that reference a run (trace spans, from the exporter's
    thread) takes a key-share lock on it; claiming the run must not skip it then."""
    import asyncio
    from uuid import UUID

    import asyncpg

    from app.agents.runtime import execute_run
    from app.schemas.run import RunCreate
    from app.services import run_service
    from tests.conftest import _TEST_DSN

    llm = FakeLLM()
    llm.script("orchestrator", text("Done."))
    session_factory = client.app.state.session_factory  # type: ignore[attr-defined]

    async def claim_while_locked() -> str:
        async with session_factory() as session:
            run = await run_service.create_run(session, UUID(admin.org_id), UUID(admin.user_id), RunCreate(request="Hi"))
        exporter = await asyncpg.connect(_TEST_DSN)
        try:
            transaction = exporter.transaction()
            await transaction.start()
            # What a foreign-key check does while the exporter inserts a span for this run.
            await exporter.execute("SELECT 1 FROM agent_runs WHERE id = $1 FOR KEY SHARE", run.id)
            await asyncio.wait_for(execute_run(run.id, session_factory, llm), timeout=10)
            await transaction.rollback()
        finally:
            await exporter.close()
        async with session_factory() as session:
            return (await run_service.get_run(session, UUID(admin.org_id), run.id)).status  # type: ignore[union-attr]

    assert client.portal.call(claim_while_locked) == "completed"  # type: ignore[union-attr]
