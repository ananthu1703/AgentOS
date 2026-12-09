"""Voice input: speech to text with Whisper (Groq's hosted whisper-large-v3-turbo).

The browser records a short clip; this turns it into text, which goes into the
request box for the user to check before running anything. Groq measures this
in seconds of audio (its own limit), not chat tokens. Audio isn't stored.
"""

from typing import Any

import openai
from openai import AsyncOpenAI

from app.agents.llm import LLMProviderError, describe_provider_error
from app.agents.openai_compat import PROVIDERS
from app.config import Settings
from app.services.errors import ServiceError

MAX_AUDIO_BYTES = 5 * 1024 * 1024  # ~30 s of compressed speech is well under 1 MB
MAX_SECONDS = 30  # enforced by the recorder in the browser
# Whole transcripts Whisper commonly produces for silence or background noise.
SILENCE_PHRASES = {
    "thank you", "thanks for watching", "thank you for watching", "thank you very much",
    "you", "bye", "okay", "so", "music",
}
# Whisper's prompt biases spelling toward the words people use here ("billed", not "build").
VOCABULARY = (
    "Business requests about invoices, billing, billed, refunds, duplicate charges, overdue "
    "payments, collections policy, receivables, customers, support tickets and the SLA."
)


class TranscriptionError(ServiceError):
    pass


def is_enabled(settings: Settings) -> bool:
    key = settings.groq_api_key
    return key is not None and bool(key.get_secret_value())


def _client(settings: Settings) -> AsyncOpenAI:
    """Separate function so tests can replace it."""
    assert settings.groq_api_key is not None
    return AsyncOpenAI(
        api_key=settings.groq_api_key.get_secret_value(),
        base_url=PROVIDERS["groq"].base_url,
        max_retries=3,
        timeout=60,
    )


async def transcribe(settings: Settings, filename: str, data: bytes, content_type: str) -> str:
    if not is_enabled(settings):
        raise TranscriptionError("Voice input needs GROQ_API_KEY in .env")
    if not content_type.startswith("audio/"):
        raise TranscriptionError("Upload an audio recording")
    if not data or len(data) < 1000:
        raise TranscriptionError("The recording is empty or too short")
    if len(data) > MAX_AUDIO_BYTES:
        raise TranscriptionError("The recording is too long (keep it under 30 seconds)")
    try:
        result: Any = await _client(settings).audio.transcriptions.create(
            file=(filename, data, content_type),
            model=settings.transcription_model,
            prompt=VOCABULARY,
            response_format="json",
            temperature=0,
        )
    except openai.APIError as exc:
        readable = describe_provider_error("Groq", exc, openai)
        raise (readable or LLMProviderError("Transcription failed")) from exc
    return _speech_only(result)


def _speech_only(result: Any) -> str:
    """The transcript, or "" if it's one of Whisper's known phrases for silence.

    On silent audio Whisper tends to invent a short stock phrase ("Thank you.").
    The hosted model's no-speech probability stays at 0.0 even then, so it can't
    be used; the browser checks loudness before uploading, and this catches the rest.
    """
    text = " ".join(str(result.text).split())
    return "" if text.lower().strip(" .!?") in SILENCE_PHRASES else text
