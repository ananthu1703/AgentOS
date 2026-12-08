"""`LLMClient` for providers with an OpenAI-compatible Chat Completions API (Groq, Gemini).

The runtime stores every conversation in the Claude message format (content
blocks: text, tool_use, tool_result, ...). This adapter translates that format
to Chat Completions on the way out and the reply back on the way in, so the
runtime, agents and tools don't change with the provider.

Differences from Claude, handled here:
* Thinking blocks are Claude-specific, so they are not sent.
* There are no structured citations: search results are sent as numbered
  text, and the model is asked to list the titles it used under "Sources:".
* No prompt-caching controls; providers that cache do it automatically.
"""

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import openai
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletion

from app.agents.llm import Effort, LLMConfigurationError, LLMResponse, describe_provider_error
from app.config import Settings


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    key_setting: str  # the Settings field holding the API key
    model_setting: str  # the Settings field holding the model id
    # Output cap per call. Free tiers often count the requested maximum against
    # a tokens-per-minute limit, so it stays well below the model's maximum.
    max_output_tokens: int


PROVIDERS = {
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "groq_api_key", "groq_model", 4096),
    "gemini": Provider(
        "Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini_api_key",
        "gemini_model",
        8192,
    ),
}

_STOP_REASONS = {
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "refusal",
}

SOURCES_INSTRUCTION = (
    "When your answer uses these passages, mark each fact with its number, like [1], and end "
    'with a "Sources:" list giving each number and document title.'
)


class OpenAICompatibleLLM:
    def __init__(self, settings: Settings, provider: str, *, http_client: Any = None) -> None:
        self._provider = PROVIDERS[provider]
        self._settings = settings
        self._model: str = getattr(settings, self._provider.model_setting)
        self._http_client = http_client
        self._client: AsyncOpenAI | None = None

    def _get_client(self) -> AsyncOpenAI:
        # Created on first use, so the API can start (and say what's wrong in the
        # run) without a key, like the Claude client.
        if self._client is None:
            key = getattr(self._settings, self._provider.key_setting)
            if key is None or not key.get_secret_value():
                raise LLMConfigurationError(
                    f"{self._provider.name} API key is not configured "
                    f"(set {self._provider.key_setting.upper()} in .env)"
                )
            self._client = AsyncOpenAI(
                api_key=key.get_secret_value(),
                base_url=self._provider.base_url,
                # Free tiers rate-limit hard; the SDK waits as long as the server's
                # retry-after header says (up to 2 minutes) before each retry.
                max_retries=8,
                timeout=120,
                http_client=self._http_client,
            )
        return self._client

    async def create_message(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        effort: Effort,
        max_tokens: int,
    ) -> LLMResponse:
        client = self._get_client()
        started = time.perf_counter()
        try:
            response = await client.chat.completions.create(
                model=self._model,
                messages=[{"role": "system", "content": system}, *to_openai_messages(messages)],  # type: ignore[list-item]
                tools=[to_openai_tool(t) for t in tools] or None,  # type: ignore[arg-type]
                max_tokens=min(max_tokens, self._provider.max_output_tokens),
            )
        except openai.APIError as exc:
            readable = describe_provider_error(self._provider.name, exc, openai)
            if readable is None:
                raise
            raise readable from exc
        return from_openai_response(response, int((time.perf_counter() - started) * 1000))


# --- Claude format -> Chat Completions ---------------------------------------------------


def to_openai_tool(tool: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool["input_schema"],
        },
    }


def to_openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            converted.append({"role": message["role"], "content": content})
        elif message["role"] == "assistant":
            converted.append(_assistant_message(content))
        else:
            converted.extend(_user_messages(content))
    return converted


def _assistant_message(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    text = "".join(b["text"] for b in blocks if b.get("type") == "text")
    tool_calls = [
        {
            "id": b["id"],
            "type": "function",
            "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})},
        }
        for b in blocks
        if b.get("type") == "tool_use"
    ]
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _user_messages(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tool results become `tool` messages (they must come first); text stays a user message."""
    results = [
        {
            "role": "tool",
            "tool_call_id": b["tool_use_id"],
            "content": ("Error: " if b.get("is_error") else "") + _result_text(b.get("content", "")),
        }
        for b in blocks
        if b.get("type") == "tool_result"
    ]
    text = "\n\n".join(b["text"] for b in blocks if b.get("type") == "text")
    return results + ([{"role": "user", "content": text}] if text else [])


def _result_text(content: str | list[dict[str, Any]]) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    sources = [b for b in content if b.get("type") == "search_result"]
    for n, block in enumerate(sources, start=1):
        passage = "\n".join(c.get("text", "") for c in block.get("content", []))
        parts.append(f"[{n}] {block.get('title', 'Untitled')}\n{passage}")
    if sources:
        parts.append(SOURCES_INSTRUCTION)
    parts.extend(b["text"] for b in content if b.get("type") == "text")
    return "\n\n".join(parts)


# --- Chat Completions -> Claude format -----------------------------------------------------


def from_openai_response(response: ChatCompletion, latency_ms: int) -> LLMResponse:
    choice = response.choices[0]
    blocks: list[dict[str, Any]] = []
    if choice.message.content:
        blocks.append({"type": "text", "text": _clean_text(choice.message.content)})
    for call in choice.message.tool_calls or []:
        function = getattr(call, "function", None)
        if function is None:  # a non-function (custom) tool call: not something we offer
            continue
        blocks.append(
            {"type": "tool_use", "id": call.id, "name": function.name, "input": _parse_arguments(function.arguments)}
        )
    usage = response.usage
    cached = (usage.prompt_tokens_details.cached_tokens or 0) if usage and usage.prompt_tokens_details else 0
    return LLMResponse(
        content=blocks,
        stop_reason=_STOP_REASONS.get(choice.finish_reason or "", choice.finish_reason),
        model=response.model,
        input_tokens=(usage.prompt_tokens - cached) if usage else 0,
        output_tokens=usage.completion_tokens if usage else 0,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=cached,
        latency_ms=latency_ms,
        request_id=response.id,
    )


# Typographic spaces and hyphens some models (gpt-oss) put between words and digits.
# They look normal but break search, matching and copy-paste, and would end up in emails.
_PLAIN = str.maketrans({"\u00a0": " ", "\u2007": " ", "\u2009": " ", "\u202f": " ", "\u2011": "-"})


def _clean_text(text: str) -> str:
    # Some models (gpt-oss) write citations as 【1】 or 【1†L3-L5】; the rest of the app uses [1].
    return re.sub(r"【(\d+)(?:†[^】]*)?】", r"[\1]", text.translate(_PLAIN))


def _parse_arguments(arguments: str) -> dict[str, Any]:
    """Models occasionally emit invalid JSON; the tool's input validation then reports it."""
    try:
        parsed = json.loads(_clean_text(arguments or "{}"))
    except json.JSONDecodeError:
        return {"_invalid_arguments": arguments[:2000]}
    return parsed if isinstance(parsed, dict) else {"_invalid_arguments": arguments[:2000]}
