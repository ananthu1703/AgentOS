"""Voice input: speech to text through a fake Whisper endpoint (no API key needed)."""

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import SecretStr

from app.config import get_settings
from app.services import transcription_service
from tests.helpers import Account

URL = "/api/v1/transcriptions"
AUDIO = b"RIFF" + b"\0" * 4000  # contents don't matter to the fake server


@pytest.fixture
def whisper(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Groq configured, with its audio endpoint answered by a fake."""
    requests: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if b"bad-key" in request.headers.get("authorization", "").encode():
            return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
        # A recording named "silence" gets Whisper's typical invented phrase.
        spoken = " Thank you." if b'filename="silence' in request.content else "  Which invoices   are overdue? "
        return httpx.Response(200, json={"text": spoken})

    settings = get_settings().model_copy(update={"groq_api_key": SecretStr("test-key")})
    monkeypatch.setattr("app.api.transcriptions.get_settings", lambda: settings)
    monkeypatch.setattr(
        transcription_service,
        "_client",
        lambda s: AsyncOpenAI(
            api_key=s.groq_api_key.get_secret_value(),
            base_url="https://api.groq.com/openai/v1",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply)),
        ),
    )
    return requests


def upload(client: TestClient, account: Account, data: bytes = AUDIO, content_type: str = "audio/webm") -> httpx.Response:
    return client.post(URL, files={"file": ("speech.webm", data, content_type)}, headers=account.headers)


def test_speech_becomes_text(client: TestClient, admin: Account, whisper: list[httpx.Request]) -> None:
    response = upload(client, admin)

    assert response.status_code == 200
    assert response.json() == {"text": "Which invoices are overdue?"}
    [request] = whisper
    assert request.url.path == "/openai/v1/audio/transcriptions"
    body = request.content.decode(errors="ignore")
    assert "whisper-large-v3-turbo" in body and "collections policy" in body  # model + vocabulary hint


def test_voice_input_is_off_without_a_groq_key(client: TestClient, admin: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"groq_api_key": None})
    monkeypatch.setattr("app.api.transcriptions.get_settings", lambda: settings)

    assert client.get(f"{URL}/config", headers=admin.headers).json() == {"enabled": False, "max_seconds": 30}
    assert upload(client, admin).status_code == 400


@pytest.mark.parametrize(
    ("data", "content_type", "message"),
    [
        (AUDIO, "text/plain", "Upload an audio recording"),
        (b"RIFF", "audio/webm", "The recording is empty or too short"),
        (b"\0" * (transcription_service.MAX_AUDIO_BYTES + 1), "audio/webm",
         "The recording is too long (keep it under 30 seconds)"),
    ],
)
def test_bad_recordings_are_refused(
    client: TestClient, admin: Account, whisper: list[httpx.Request], data: bytes, content_type: str, message: str
) -> None:
    response = upload(client, admin, data, content_type)
    assert response.status_code == 400
    assert response.json()["detail"] == message
    assert whisper == []  # nothing was sent to Groq


def test_provider_errors_are_readable(client: TestClient, admin: Account, whisper: list[httpx.Request], monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"groq_api_key": SecretStr("bad-key")})
    monkeypatch.setattr("app.api.transcriptions.get_settings", lambda: settings)

    response = upload(client, admin)

    assert response.status_code == 502
    assert response.json()["detail"] == "Groq rejected the API key: check it in .env"


def test_requires_sign_in(client: TestClient) -> None:
    assert client.post(URL, files={"file": ("a.webm", AUDIO, "audio/webm")}).status_code == 401


def test_whispers_phrase_for_silence_counts_as_nothing_heard(
    client: TestClient, admin: Account, whisper: list[httpx.Request]
) -> None:
    response = client.post(URL, files={"file": ("silence.webm", AUDIO, "audio/webm")}, headers=admin.headers)
    assert response.json() == {"text": ""}
