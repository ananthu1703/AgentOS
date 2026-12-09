"""The OpenAI-compatible adapter (Groq, Gemini), against a fake server: no API key needed."""

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agents.definitions import AGENTS
from app.agents.openai_compat import (
    SOURCES_INSTRUCTION,
    OpenAICompatibleLLM,
    _clean_text,
    to_openai_messages,
    to_openai_tool,
)
from app.config import get_settings
from tests.helpers import Account


def test_conversation_is_translated_to_chat_completions() -> None:
    messages = [
        {"role": "user", "content": "What is the refund policy?"},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "Claude-only, not sent", "signature": "x"},
                {"type": "text", "text": "Let me search."},
                {"type": "tool_use", "id": "call_1", "name": "search_documents", "input": {"query": "refund"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": [
                        {
                            "type": "search_result",
                            "source": "doc-1",
                            "title": "Refund Policy",
                            "content": [{"type": "text", "text": "Duplicate charges are refunded."}],
                        }
                    ],
                },
                {"type": "tool_result", "tool_use_id": "call_2", "content": "boom", "is_error": True},
            ],
        },
    ]

    assert to_openai_messages(messages) == [
        {"role": "user", "content": "What is the refund policy?"},
        {
            "role": "assistant",
            "content": "Let me search.",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "search_documents", "arguments": '{"query": "refund"}'},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": f"[1] Refund Policy\nDuplicate charges are refunded.\n\n{SOURCES_INSTRUCTION}",
        },
        {"role": "tool", "tool_call_id": "call_2", "content": "Error: boom"},
    ]


def test_model_text_is_cleaned_up() -> None:
    # Narrow no-break spaces, non-breaking hyphens and 【n】 markers, as gpt-oss writes them.
    assert _clean_text("Marcus Lee owes $12,500 ‑ see 【1†L3-L5】 and 【2】") == (
        "Marcus Lee owes $12,500 - see [1] and [2]"
    )


def test_tool_definition_is_translated() -> None:
    tool = {"name": "run_sql", "description": "Run SQL", "input_schema": {"type": "object"}, "strict": True}
    assert to_openai_tool(tool) == {
        "type": "function",
        "function": {"name": "run_sql", "description": "Run SQL", "parameters": {"type": "object"}},
    }


def run_with(client: TestClient, admin: Account, llm: OpenAICompatibleLLM) -> dict[str, Any]:
    client.app.state.llm = llm  # type: ignore[attr-defined]
    response = client.post("/api/v1/runs", json={"request": "Hello"}, headers=admin.headers)
    return client.get(f"/api/v1/runs/{response.json()['id']}", headers=admin.headers).json()


def fake_server(status: int, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers=headers, json={"error": {"message": "nope"}})

    return httpx.AsyncClient(transport=httpx.MockTransport(reply))


def test_missing_api_key_fails_the_run_clearly(client: TestClient, admin: Account) -> None:
    # The API still starts without a key; the run says what to fix.
    settings = get_settings().model_copy(update={"groq_api_key": None})
    run = run_with(client, admin, OpenAICompatibleLLM(settings, "groq"))
    assert run["status"] == "failed"
    assert run["error"] == "Groq API key is not configured (set GROQ_API_KEY in .env)"


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, None, "Groq rejected the API key: check it in .env"),
        # Retried 8 times first (retry-after is honored), then reported.
        (429, {"retry-after": "0.001"}, "Groq rate limit reached: wait a minute and try again"),
        (400, None, "Groq returned an error (400): nope"),
    ],
)
def test_provider_errors_fail_the_run_clearly(
    client: TestClient, admin: Account, status: int, headers: dict[str, str] | None, error: str
) -> None:
    settings = get_settings().model_copy(update={"groq_api_key": SecretStr("test-key")})
    llm = OpenAICompatibleLLM(settings, "groq", http_client=fake_server(status, headers))
    run = run_with(client, admin, llm)
    assert run["status"] == "failed"
    assert run["error"] == error


class FakeGroq:
    """Answers like a chat-completions server: research searches once, then answers."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.rate_limited_once = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        if not self.rate_limited_once:  # the first call hits the free-tier limit
            self.rate_limited_once = True
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"message": "slow down"}})
        self.requests.append(body)
        system, *conversation = body["messages"]
        agent = next(name for name, a in AGENTS.items() if system["content"].startswith(a.system_prompt))
        last = conversation[-1]

        if agent == "orchestrator" and last["role"] == "user":
            return self._tool_call("delegate_to_agent", {"agent": "research", "task": "Refund policy for duplicate charges?"})
        if agent == "research" and last["role"] == "user":
            return self._tool_call("search_documents", {"query": "duplicate charges refunded"})
        if agent == "research":
            assert "[1] Refund Policy" in last["content"]
            # gpt-oss style marker; the adapter turns it into [1].
            return self._text("Duplicate charges are refunded within 5 business days 【1†L1-L2】.\n\nSources:\n[1] Refund Policy")
        return self._text(last["content"])  # orchestrator: pass the report on

    def _tool_call(self, name: str, arguments: dict[str, Any]) -> httpx.Response:
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": f"call_{len(self.requests)}", "type": "function",
                 "function": {"name": name, "arguments": json.dumps(arguments)}}
            ],
        }
        return self._reply(message, "tool_calls")

    def _text(self, text: str) -> httpx.Response:
        return self._reply({"role": "assistant", "content": text}, "stop")

    USAGE = {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550,
             "prompt_tokens_details": {"cached_tokens": 100}}

    def _reply(self, message: dict[str, Any], finish_reason: str) -> httpx.Response:
        if self.requests[-1].get("stream"):
            return self._stream(message, finish_reason)
        return httpx.Response(200, json={
            "id": f"req_{len(self.requests)}",
            "object": "chat.completion",
            "created": 0,
            "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            "usage": self.USAGE,
        })

    def _stream(self, message: dict[str, Any], finish_reason: str) -> httpx.Response:
        """Like a real provider: text in small pieces, tool call arguments split across chunks."""
        deltas: list[dict[str, Any]] = []
        text_ = message.get("content") or ""
        deltas += [{"content": text_[i : i + 7]} for i in range(0, len(text_), 7)]
        for index, call in enumerate(message.get("tool_calls") or []):
            arguments = call["function"]["arguments"]
            half = len(arguments) // 2
            deltas.append({"tool_calls": [{"index": index, "id": call["id"], "type": "function",
                                           "function": {"name": call["function"]["name"], "arguments": arguments[:half]}}]})
            deltas.append({"tool_calls": [{"index": index, "function": {"arguments": arguments[half:]}}]})
        base = {"id": f"req_{len(self.requests)}", "object": "chat.completion.chunk", "created": 0,
                "model": "openai/gpt-oss-120b"}
        chunks = [{**base, "choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
        chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]})
        chunks.append({**base, "choices": [], "usage": self.USAGE})
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


def test_agent_run_through_an_openai_compatible_provider(client: TestClient, admin: Account) -> None:
    fake = FakeGroq()
    settings = get_settings().model_copy(update={"groq_api_key": SecretStr("test-key")})
    client.app.state.llm = OpenAICompatibleLLM(  # type: ignore[attr-defined]
        settings, "groq", http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake))
    )
    client.post("/api/v1/demo/seed", headers=admin.headers)

    response = client.post(
        "/api/v1/runs", json={"request": "What does our refund policy say?"}, headers=admin.headers
    )
    run = client.get(f"/api/v1/runs/{response.json()['id']}", headers=admin.headers).json()

    assert run["status"] == "completed", run["error"]
    assert "within 5 business days [1]" in run["result"]
    assert "Sources:\n[1] Refund Policy" in run["result"]
    assert [i["agent_name"] for i in run["invocations"]] == ["orchestrator", "research"]
    assert fake.rate_limited_once  # the 429 was retried, not fatal
    # Usage is recorded per call; cached prompt tokens are reported separately.
    assert run["usage"]["llm_calls"] == 4
    assert run["usage"]["input_tokens"] == 4 * 400
    assert run["usage"]["cache_read_input_tokens"] == 4 * 100
    # Requests are capped for free tiers, and tools are sent in the function format.
    assert {r["max_tokens"] for r in fake.requests} == {4096}
    assert fake.requests[0]["tools"][0]["type"] == "function"
