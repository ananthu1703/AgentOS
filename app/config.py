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
    # "scripted" replaces Claude with app/agents/scripted_llm.py: the demo
    # scenarios run end to end with real tools, without API credits.
    llm_provider: Literal["claude", "scripted"] = "claude"
    agent_model: str = "claude-opus-5-5"
    # Safety limit: max Claude responses per agent invocation.
    agent_max_turns: int = 20

    # Fernet key for secrets stored in the database (MCP server credentials).
    # Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    secrets_encryption_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
