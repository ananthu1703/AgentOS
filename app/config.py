from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from environment variables or a `.env` file.

    Environment variables take precedence over `.env`.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+asyncpg://agentos:agentos@localhost:5432/agentos"

    # No default on purpose: the app refuses to start without a secret.
    jwt_secret_key: SecretStr
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # Claude API. If unset, the SDK falls back to ANTHROPIC_API_KEY in the real
    # environment or an `ant auth login` profile.
    anthropic_api_key: SecretStr | None = None
    # Which model runs the agents:
    # - "claude": the Claude API (AGENT_MODEL)
    # - "groq" / "gemini": an OpenAI-compatible API (see app/agents/openai_compat.py)
    # - "scripted": app/agents/scripted_llm.py; the demo scenarios run end to
    #   end with real tools, without any API.
    llm_provider: Literal["claude", "groq", "gemini", "scripted"] = "claude"
    agent_model: str = "claude-opus-5-5"
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    # Voice input (speech to text) uses Groq's hosted Whisper whenever GROQ_API_KEY is set.
    transcription_model: str = "whisper-large-v3-turbo"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    # Safety limit: max Claude responses per agent invocation.
    agent_max_turns: int = 20

    # Local models for document search (fastembed, ONNX on CPU, no API key).
    # Downloaded once (~150 MB) into the cache directory.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    model_cache_dir: str = "~/.cache/agentos/models"

    # Where people open the AgentOS app (links in MCP tool answers, e.g. "approve here").
    public_app_url: str = "http://localhost:3000"
    # Host headers the MCP endpoint (/api/mcp) accepts: DNS-rebinding protection.
    # Add your domain when hosting, e.g. ["agentos.example.com"].
    mcp_allowed_hosts: list[str] = ["localhost:*", "127.0.0.1:*"]

    # Fernet key for secrets stored in the database (MCP server credentials).
    # Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    secrets_encryption_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
