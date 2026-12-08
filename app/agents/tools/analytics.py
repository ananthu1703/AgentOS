"""SQL access for the data analyst agent.

Claude writes the SQL, so the database enforces the rules, not the prompt:

* the query runs as the `agentos_analyst` role, which can only SELECT from the
  business tables (no users, no audit log, no writes);
* row-level security limits every table to the run's organization, read from
  the `analyst_scopes` table, which the analyst role cannot modify (see
  AnalystScope and the "documents business data mcp" migration);
* the transaction is READ ONLY, has a statement timeout, and is rolled back;
* asyncpg runs a single statement per call, so "; DROP TABLE ..." is rejected.
"""

from typing import Any

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.agents.tools.base import StrictInput, ToolContext, ToolError, ToolOutput, pydantic_tool, to_json

MAX_ROWS = 200
STATEMENT_TIMEOUT = "5s"

SCHEMA_DESCRIPTION = """\
Tables you can query (PostgreSQL). Rows are already limited to the user's organization.
Every `id` is an internal uuid: never show it to customers. People know invoices by their
`number` (e.g. INV-1001) and customers by company and contact name.

customers(id uuid, name text, email text, company text, created_at timestamptz)
invoices(id uuid, customer_id uuid -> customers.id, number text, amount numeric(12,2),
         currency char(3), issued_on date, due_on date,
         status text: 'unpaid' | 'paid' | 'void', paid_on date, created_at timestamptz)
         An invoice is overdue when status = 'unpaid' AND due_on < current_date.
support_tickets(id uuid, customer_id uuid -> customers.id, subject text, description text,
         status text: 'open' | 'pending' | 'resolved',
         priority text: 'low' | 'normal' | 'high' | 'urgent', notes text, created_at timestamptz)
"""


class RunSqlInput(StrictInput):
    sql: str = Field(description="A single read-only SELECT statement (PostgreSQL).")


async def _run_sql(ctx: ToolContext, data: RunSqlInput) -> ToolOutput:
    async with ctx.engine.connect() as conn:
        transaction = await conn.begin()
        try:
            # Scope this transaction to the organization (rolled back afterwards).
            await conn.execute(
                text("INSERT INTO analyst_scopes VALUES (pg_backend_pid(), :org_id)"),
                {"org_id": ctx.organization_id},
            )
            await conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            await conn.exec_driver_sql(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
            await conn.exec_driver_sql("SET LOCAL ROLE agentos_analyst")
            # exec_driver_sql passes the SQL through untouched (no ":param" parsing).
            result = await conn.exec_driver_sql(data.sql)
            if not result.returns_rows:
                raise ToolError("Only SELECT queries are allowed")
            columns = list(result.keys())
            rows = result.fetchmany(MAX_ROWS + 1)
        except DBAPIError as exc:
            raise ToolError(f"Query failed: {_short_error(exc)}") from exc
        finally:
            await transaction.rollback()

    output: dict[str, Any] = {
        "columns": columns,
        "rows": [list(row) for row in rows[:MAX_ROWS]],
        "row_count": min(len(rows), MAX_ROWS),
    }
    if len(rows) > MAX_ROWS:
        output["truncated"] = f"Only the first {MAX_ROWS} rows are shown; aggregate or add LIMIT."
    return to_json(output)


def _short_error(exc: DBAPIError) -> str:
    # The driver's message without SQLAlchemy's SQL echo and background link.
    return str(exc.orig).split("\n")[0][:300] if exc.orig else "database error"


RUN_SQL = pydantic_tool(
    name="run_sql",
    description=(
        "Run one read-only SQL SELECT against the business database and get the rows "
        f"back as JSON (max {MAX_ROWS} rows).\n\n{SCHEMA_DESCRIPTION}"
    ),
    input_model=RunSqlInput,
    handler=_run_sql,
)
