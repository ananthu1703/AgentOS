"""Test setup: a real Postgres test database, rebuilt from migrations each run.

Requires the dev database container: `docker compose up -d`.
"""

import os

# Must be set before `app` is imported, because settings are read at import.
os.environ["ENVIRONMENT"] = "test"
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://agentos:agentos@localhost:5432/agentos_test"
)
os.environ["JWT_SECRET_KEY"] = "test-secret-key-not-for-production-use-0123456789"
# A throwaway key (tests only), so tests never depend on a local .env.
os.environ["SECRETS_ENCRYPTION_KEY"] = "XZQj_mC3VJ1HoaX_5ai-fhlfR6cvMSW2DOoHjkzCfXo="
# Tests choose their LLM explicitly, whatever the local .env says.
os.environ["LLM_PROVIDER"] = "claude"

import asyncio  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402
from pathlib import Path  # noqa: E402

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import make_url  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402

from app.main import app  # noqa: E402
from tests.helpers import PASSWORD, Account, login  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_URL = make_url(os.environ["DATABASE_URL"])
# asyncpg wants a plain postgresql:// URL (no "+asyncpg").
_ADMIN_DSN = DB_URL.set(drivername="postgresql", database="postgres").render_as_string(
    hide_password=False
)
_TEST_DSN = DB_URL.set(drivername="postgresql").render_as_string(hide_password=False)


async def _recreate_test_database() -> None:
    conn = await asyncpg.connect(_ADMIN_DSN)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{DB_URL.database}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{DB_URL.database}"')
    finally:
        await conn.close()


async def _truncate_all_tables() -> None:
    tables = ", ".join(table.name for table in SQLModel.metadata.sorted_tables)
    conn = await asyncpg.connect(_TEST_DSN)
    try:
        await conn.execute(f"TRUNCATE {tables} CASCADE")
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def database() -> None:
    """Once per test run: fresh database, schema built by the real migrations."""
    asyncio.run(_recreate_test_database())
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


@pytest.fixture
def client(database: None) -> Iterator[TestClient]:
    """A test client over an empty database (every test starts clean)."""
    asyncio.run(_truncate_all_tables())
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_account(client: TestClient) -> Callable[..., Account]:
    """Factory: register a user with their own organization and log them in."""

    def _make(email: str = "admin@acme.example.com", organization_name: str = "Acme") -> Account:
        response = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "full_name": "Test User",
                "organization_name": organization_name,
            },
        )
        assert response.status_code == 201, response.text
        token = login(client, email)
        me = client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"}).json()
        return Account(
            user_id=me["id"],
            email=me["email"],
            org_id=me["organizations"][0]["organization_id"],
            token=token,
        )

    return _make


@pytest.fixture
def admin(make_account: Callable[..., Account]) -> Account:
    return make_account()
