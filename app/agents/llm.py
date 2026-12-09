"""Thin layer over the Claude API.

The rest of the app talks to `LLMClient` and gets back plain dicts, never SDK
objects. That keeps SDK details in one file and lets tests swap in a fake.
"""

import re
import time
from dataclasses import dataclass
from decimal import Decimal
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol

import anthropic
from anthropic import AsyncAnthropic
from anthropic.types.beta import BetaMessage

from app.config import Settings

Effort = Literal["low", "medium", "high", "xhigh", "max"]
# Receives the answer's text as the model writes it (for live streaming to the UI).
TextCallback = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class LLMResponse:
    content: list[dict[str, Any]]  # content blocks, exactly as returned (incl. thinking)
    stop_reason: str | None
    model: str  # the model that actually answered (differs from the request after a fallback)
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    latency_ms: int
    request_id: str | None = None
    refusal_category: str | None = None


class LLMConfigurationError(Exception):
    """The model can't be called at all (e.g. no API key). The message is safe to show users."""


class LLMProviderError(Exception):
    """The model provider refused or failed a request. The message is safe to show users."""


def describe_provider_error(provider: str, exc: Exception, sdk: Any) -> LLMProviderError | None:
    """A readable error for the SDK exceptions both the Anthropic and OpenAI SDKs raise."""
    if isinstance(exc, sdk.AuthenticationError | sdk.PermissionDeniedError):
        return LLMProviderError(f"{provider} rejected the API key: check it in .env")
    if isinstance(exc, sdk.RateLimitError):
        return LLMProviderError(f"{provider} rate limit reached: wait a minute and try again")
    if isinstance(exc, sdk.APITimeoutError | sdk.APIConnectionError):
        return LLMProviderError(f"Could not reach {provider}: check the network and try again")
    if isinstance(exc, sdk.APIStatusError):
        message = re.sub(r"^Error code: \d+ - ", "", getattr(exc, "message", "") or str(exc))
        return LLMProviderError(f"{provider} returned an error ({exc.status_code}): {message[:300]}")
    return None


class LLMClient(Protocol):
    async def create_message(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        effort: Effort,
        max_tokens: int,
        on_text: TextCallback | None = None,
    ) -> LLMResponse: ...


class AnthropicLLM:
    """Production `LLMClient` backed by the Anthropic SDK."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: AsyncAnthropic | None = None

    def _get_client(self) -> AsyncAnthropic:
        # Created on first use, so the API can start without Claude credentials.
        if self._client is None:
            key = self._settings.anthropic_api_key
            self._client = (
                AsyncAnthropic(api_key=key.get_secret_value()) if key else AsyncAnthropic()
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
        on_text: TextCallback | None = None,  # not streamed yet: the answer arrives whole
    ) -> LLMResponse:
        started = time.perf_counter()
        try:
            response = await self._create(system, tools, messages, effort, max_tokens)
        except TypeError as exc:
            # The SDK raises TypeError when it finds no credentials at all.
            if "authentication" in str(exc):
                raise LLMConfigurationError(
                    "Claude API credentials are not configured (set ANTHROPIC_API_KEY)"
                ) from exc
            raise
        except anthropic.APIError as exc:
            readable = describe_provider_error("Claude", exc, anthropic)
            if readable is None:
                raise
            raise readable from exc
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = response.usage
        return LLMResponse(
            content=[block.to_dict() for block in response.content],
            stop_reason=response.stop_reason,
            model=response.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
            cache_read_input_tokens=usage.cache_read_input_tokens or 0,
            latency_ms=latency_ms,
            request_id=response._request_id,
            refusal_category=(
                response.stop_details.category
                if response.stop_reason == "refusal" and response.stop_details
                else None
            ),
        )

    async def _create(
        self,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        effort: Effort,
        max_tokens: int,
    ) -> BetaMessage:
        return await self._get_client().beta.messages.create(
            model=self._settings.agent_model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
            # Thinking is always on (adaptive) for Claude Opus 5.5; effort controls depth.
            output_config={"effort": effort},
            # Caches the stable prefix (system + tools + earlier turns) between agent turns.
            cache_control={"type": "ephemeral"},
            # If a safety classifier declines, the API retries on a fallback model
            # within the same call instead of failing the run.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )


# USD per million tokens: (input, output, cache write (5 min), cache read).
# Anthropic list prices as of 2026-11; update when they change. Where a cache
# price isn't separately published, it's derived as 1.25x (write) / 0.1x (read)
# of the input price. Haiku 5.5 prices are for prompts up to 100K tokens.
_PRICES_PER_MTOK: dict[str, tuple[str, str, str, str]] = {
    "claude-opus-5-5": ("4", "20", "5", "0.20"),
    "claude-sonnet-5-5": ("2", "10", "2.50", "0.10"),
    "claude-haiku-5-5": ("0.10", "0.50", "0.125", "0.01"),
    # Possible server-side fallback targets.
    "claude-opus-5": ("5", "25", "6.25", "0.50"),
    "claude-opus-4-8": ("5", "25", "6.25", "0.50"),
    "claude-sonnet-5": ("2", "10", "2.50", "0.20"),
}


def compute_cost_usd(response: LLMResponse) -> Decimal | None:
    prices = _PRICES_PER_MTOK.get(response.model)
    if prices is None:
        return None
    input_price, output_price, cache_write_price, cache_read_price = map(Decimal, prices)
    total = (
        response.input_tokens * input_price
        + response.output_tokens * output_price
        + response.cache_creation_input_tokens * cache_write_price
        + response.cache_read_input_tokens * cache_read_price
    )
    return (total / Decimal(1_000_000)).quantize(Decimal("0.000001"))
