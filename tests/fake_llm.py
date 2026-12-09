"""A scripted stand-in for Claude, so agent tests are fast, free and deterministic."""

import copy
from collections import defaultdict, deque
from typing import Any

from app.agents.definitions import AGENTS
from app.agents.llm import Effort, LLMResponse


def _response(content: list[dict[str, Any]], stop_reason: str, **overrides: Any) -> LLMResponse:
    fields: dict[str, Any] = {
        "content": content,
        "stop_reason": stop_reason,
        "model": "claude-opus-5-5",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "latency_ms": 5,
        "request_id": "req_test",
    }
    fields.update(overrides)
    return LLMResponse(**fields)


def text(answer: str) -> LLMResponse:
    return _response([{"type": "text", "text": answer}], "end_turn")


def tool_use(tool_use_id: str, name: str, tool_input: dict[str, Any]) -> LLMResponse:
    # Includes a thinking block, like the real model, to check it's passed back unchanged.
    return _response(
        [
            {"type": "thinking", "thinking": "", "signature": f"sig-{tool_use_id}"},
            {"type": "tool_use", "id": tool_use_id, "name": name, "input": tool_input},
        ],
        "tool_use",
    )


def refusal(category: str = "cyber") -> LLMResponse:
    return _response([], "refusal", refusal_category=category)


class FakeLLM:
    def __init__(self) -> None:
        self._scripts: dict[str, deque[LLMResponse | Exception]] = defaultdict(deque)
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []  # (agent, messages sent)
        self.tools: list[tuple[str, list[dict[str, Any]]]] = []  # (agent, tools offered)
        self.systems: list[tuple[str, str]] = []  # (agent, system prompt sent)

    def script(self, agent: str, *responses: LLMResponse | Exception) -> None:
        self._scripts[agent].extend(responses)

    def tools_for(self, agent: str) -> list[dict[str, Any]]:
        """Tool definitions offered to the agent on its first call."""
        return next(tools for name, tools in self.tools if name == agent)

    def calls_for(self, agent: str) -> list[list[dict[str, Any]]]:
        return [messages for name, messages in self.calls if name == agent]

    async def create_message(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        effort: Effort,
        max_tokens: int,
        on_text: Any = None,
    ) -> LLMResponse:
        agent = next(a.name for a in AGENTS.values() if system.startswith(a.system_prompt))
        self.systems.append((agent, system))
        self.calls.append((agent, copy.deepcopy(messages)))
        self.tools.append((agent, copy.deepcopy(tools)))
        if not self._scripts[agent]:
            raise AssertionError(f"No scripted response left for {agent}")
        item = self._scripts[agent].popleft()
        if isinstance(item, Exception):
            raise item
        return item
