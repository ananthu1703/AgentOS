from fastapi import APIRouter, HTTPException, UploadFile, status
from pydantic import BaseModel

from app.agents.llm import LLMProviderError
from app.api.deps import OrgContextDep
from app.config import get_settings
from app.services import transcription_service
from app.services.transcription_service import MAX_AUDIO_BYTES, MAX_SECONDS

router = APIRouter(prefix="/api/v1/transcriptions", tags=["voice input"])


class TranscriptionConfig(BaseModel):
    enabled: bool
    max_seconds: int


class Transcription(BaseModel):
    text: str


@router.get("/config")
async def transcription_config(ctx: OrgContextDep) -> TranscriptionConfig:
    """Whether voice input is available (the frontend shows the mic button only then)."""
    return TranscriptionConfig(enabled=transcription_service.is_enabled(get_settings()), max_seconds=MAX_SECONDS)


@router.post("", max_body_size=MAX_AUDIO_BYTES + 64 * 1024)
async def transcribe(file: UploadFile, ctx: OrgContextDep) -> Transcription:
    """Speech to text for the request box. Nothing runs until the user presses Run."""
    try:
        text = await transcription_service.transcribe(
            get_settings(), file.filename or "speech.webm", await file.read(), file.content_type or ""
        )
    except LLMProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return Transcription(text=text)
