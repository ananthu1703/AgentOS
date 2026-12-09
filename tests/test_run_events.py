"""Live run events: LISTEN/NOTIFY delivery, the SSE endpoint, and what a live run streams."""

import asyncio
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agents.openai_compat import OpenAICompatibleLLM
from app.agents.runtime import execute_run
from app.config import get_settings
from app.schemas.run import RunCreate
from app.services import run_events, run_service
from tests.fake_llm import FakeLLM, text
from tests.helpers import Account
from tests.test_openai_compat import FakeGroq


def sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for frame in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


def test_finished_run_streams_its_status_and_closes(client: TestClient, admin: Account) -> None:
    llm = FakeLLM()
    llm.script("orchestrator", text("Hello!"))
    client.app.state.llm = llm  # type: ignore[attr-defined]
    run_id = client.post("/api/v1/runs", json={"request": "Hi"}, headers=admin.headers).json()["id"]

    with client.stream("GET", f"/api/v1/runs/{run_id}/events", headers=admin.headers) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        # Without no-transform, the Next.js proxy gzips the stream and buffers it to the end.
        assert "no-transform" in response.headers["cache-control"]
        body = response.read().decode()

    assert sse_events(body) == [("status", {"status": "completed"})]


def test_other_organizations_cannot_watch_a_run(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    llm = FakeLLM()
    llm.script("orchestrator", text("Hello!"))
    client.app.state.llm = llm  # type: ignore[attr-defined]
    run_id = client.post("/api/v1/runs", json={"request": "Hi"}, headers=admin.headers).json()["id"]
    other = make_account("other@globex.example.com", "Globex")

    assert client.get(f"/api/v1/runs/{run_id}/events", headers=other.headers).status_code == 404


def test_a_live_run_streams_its_progress(client: TestClient, admin: Account) -> None:
    """Watch a run while it executes: status, thinking, live text, steps, then completed."""
    client.post("/api/v1/demo/seed", headers=admin.headers)
    settings = get_settings().model_copy(update={"groq_api_key": SecretStr("test-key")})
    llm = OpenAICompatibleLLM(settings, "groq", http_client=httpx.AsyncClient(transport=httpx.MockTransport(FakeGroq())))
    session_factory = client.app.state.session_factory  # type: ignore[attr-defined]

    async def watch() -> list[tuple[str, dict[str, Any]]]:
        async with session_factory() as session:
            run = await run_service.create_run(
                session, UUID(admin.org_id), UUID(admin.user_id), RunCreate(request="What does our refund policy say?")
            )
        received: list[tuple[str, dict[str, Any]]] = []
        async with run_events.listen(run.id) as events:
            worker = asyncio.create_task(execute_run(run.id, session_factory, llm))
            async for event in events:
                received.append((event["event"], event["data"]))
                if event["event"] == "status" and event["data"]["status"] == "completed":
                    break
            await worker
        return received

    received = client.portal.call(watch)  # type: ignore[union-attr]  # on the app's event loop

    kinds = [kind for kind, _ in received]
    assert kinds[0] == "status" and received[0][1] == {"status": "running"}
    assert received[-1] == ("status", {"status": "completed"})
    assert ("thinking", {"agent": "orchestrator"}) in received
    assert ("thinking", {"agent": "research"}) in received
    assert "step" in kinds
    # The research agent's answer arrived as text while it was being written.
    research_text = "".join(data["text"] for kind, data in received if kind == "text" and data["agent"] == "research")
    assert "within 5 business days" in research_text


def test_oversized_events_are_truncated_not_dropped(client: TestClient) -> None:
    async def roundtrip() -> dict[str, Any]:
        run_id = UUID(int=7)
        engine = client.app.state.session_factory.kw["bind"]  # type: ignore[attr-defined]
        async with run_events.listen(run_id) as events:
            await run_events.publish(engine, run_id, "text", agent="research", text="x" * 10_000)
            return await asyncio.wait_for(anext(events), timeout=5)

    assert client.portal.call(roundtrip) == {"event": "text", "data": {"truncated": True}}  # type: ignore[union-attr]
