"""The run_sql tool: correct results, and the database-enforced sandbox."""

import json
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from app.agents.tools import ToolError
from app.agents.tools.analytics import MAX_ROWS, RUN_SQL
from tests.helpers import Account
from tests.tool_helpers import call_tool


@pytest.fixture
def two_seeded_orgs(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> tuple[Account, Account]:
    other = make_account("other@globex.example.com", "Globex")
    for account in (admin, other):
        assert client.post("/api/v1/demo/seed", headers=account.headers).status_code == 201
    return admin, other


def sql(account: Account, query: str) -> dict:
    return json.loads(call_tool(RUN_SQL, account.org_id, account.user_id, {"sql": query}))


def test_query_returns_columns_and_rows(two_seeded_orgs: tuple[Account, Account]) -> None:
    admin, _ = two_seeded_orgs

    result = sql(
        admin,
        "SELECT number, amount FROM invoices "
        "WHERE status = 'unpaid' AND due_on < current_date ORDER BY number",
    )

    assert result["columns"] == ["number", "amount"]
    assert result["rows"] == [
        ["INV-1001", "4200.00"],
        ["INV-1002", "12500.00"],
        ["INV-1004", "780.50"],
        ["INV-1008", "2450.00"],
    ]


def test_rows_are_limited_to_own_organization(two_seeded_orgs: tuple[Account, Account]) -> None:
    admin, other = two_seeded_orgs
    # Each org has 10 invoices; 20 exist in total.
    assert sql(admin, "SELECT count(*) FROM invoices")["rows"] == [[10]]
    assert sql(other, "SELECT count(*) FROM invoices")["rows"] == [[10]]
    admin_ids = sql(admin, "SELECT id FROM customers")["rows"]
    other_ids = sql(other, "SELECT id FROM customers")["rows"]
    assert not set(map(tuple, admin_ids)) & set(map(tuple, other_ids))


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("SELECT * FROM users", "permission denied for table users"),
        ("SELECT * FROM audit_events", "permission denied"),
        ("SELECT * FROM analyst_scopes", "permission denied"),
        ("DELETE FROM invoices", "read-only transaction"),
        ("UPDATE invoices SET status = 'paid'", "read-only transaction"),
        ("SELECT 1; DELETE FROM invoices", "multiple commands"),
        ("RESET ROLE", "Only SELECT"),
        ("SELEC nonsense", "syntax error"),
    ],
)
def test_forbidden_or_invalid_queries_fail(
    two_seeded_orgs: tuple[Account, Account], query: str, error: str
) -> None:
    admin, _ = two_seeded_orgs
    with pytest.raises(ToolError, match=error):
        call_tool(RUN_SQL, admin.org_id, admin.user_id, {"sql": query})


@pytest.mark.parametrize(
    "query",
    [
        # Switching role inside the statement must not bypass row-level security.
        "SELECT set_config('role', current_user, true), (SELECT count(*) FROM invoices)",
        "SELECT count(*) FROM invoices WHERE set_config('role', session_user, true) IS NOT NULL",
    ],
)
def test_cannot_escape_organization_scope(
    two_seeded_orgs: tuple[Account, Account], query: str
) -> None:
    admin, _ = two_seeded_orgs
    result = json.loads(call_tool(RUN_SQL, admin.org_id, admin.user_id, {"sql": query}))
    assert result["rows"][0][-1] == 10


def test_large_results_are_truncated(two_seeded_orgs: tuple[Account, Account]) -> None:
    admin, _ = two_seeded_orgs
    result = sql(admin, "SELECT generate_series(1, 500)")
    assert result["row_count"] == MAX_ROWS
    assert "truncated" in result


def test_slow_queries_time_out(two_seeded_orgs: tuple[Account, Account]) -> None:
    admin, _ = two_seeded_orgs
    with pytest.raises(ToolError, match="statement timeout"):
        call_tool(RUN_SQL, admin.org_id, admin.user_id, {"sql": "SELECT pg_sleep(10)"})


def test_no_scope_left_behind(two_seeded_orgs: tuple[Account, Account]) -> None:
    admin, _ = two_seeded_orgs
    sql(admin, "SELECT 1")
    # The scope row is rolled back with the transaction.
    from tests.conftest import _TEST_DSN
    import asyncio

    import asyncpg

    async def count() -> int:
        conn = await asyncpg.connect(_TEST_DSN)
        try:
            return await conn.fetchval("SELECT count(*) FROM analyst_scopes")
        finally:
            await conn.close()

    assert asyncio.run(count()) == 0
