"""Provider errors become messages a user can act on, for both SDKs."""

import anthropic
import httpx
import openai
import pytest

from app.agents.llm import describe_provider_error


def response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://api.example.com/v1/messages"))


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            anthropic.BadRequestError(
                "Your credit balance is too low to access the Anthropic API.", response=response(400), body=None
            ),
            "Claude returned an error (400): Your credit balance is too low to access the Anthropic API.",
        ),
        (
            anthropic.AuthenticationError("invalid x-api-key", response=response(401), body=None),
            "Claude rejected the API key: check it in .env",
        ),
        (
            anthropic.RateLimitError("rate_limit_error", response=response(429), body=None),
            "Claude rate limit reached: wait a minute and try again",
        ),
        (
            openai.APIConnectionError(request=httpx.Request("POST", "https://api.groq.com")),
            "Could not reach Claude: check the network and try again",
        ),
    ],
)
def test_readable_provider_errors(exc: Exception, expected: str) -> None:
    sdk = anthropic if isinstance(exc, anthropic.APIError) else openai
    readable = describe_provider_error("Claude", exc, sdk)
    assert readable is not None
    assert str(readable) == expected


def test_unknown_errors_are_left_alone() -> None:
    assert describe_provider_error("Groq", ValueError("bug"), openai) is None
