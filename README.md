# AgentOS API

FastAPI backend for AgentOS – Enterprise AI Workforce.

## Setup

```bash
uv sync                          # install dependencies
cp .env.example .env             # then set JWT_SECRET_KEY
docker compose up -d             # start Postgres (with pgvector)
uv run alembic upgrade head      # create/upgrade the schema
uv run fastapi dev               # http://localhost:8000/docs
```

## Tests

```bash
docker compose up -d
uv run pytest
```

Tests use a separate `agentos_test` database, rebuilt from the migrations on every run.

## Database changes

```bash
# 1. edit models in app/models/
uv run alembic revision --autogenerate -m "describe the change"
# 2. review the generated file in alembic/versions/
uv run alembic upgrade head
```

## Using the API

1. `POST /api/v1/auth/register` – creates a user and their organization (they become admin).
2. `POST /api/v1/auth/token` – log in (form fields `username` = email, `password`).
3. Send `Authorization: Bearer <token>` on every request, plus
   `X-Organization-ID: <org id>` on organization-scoped endpoints
   (tasks, members, audit events). `GET /api/v1/users/me` lists your organizations.

Roles: `member` < `approver` < `admin`.

## Agents

Set `ANTHROPIC_API_KEY` in `.env` (model: `AGENT_MODEL`, default `claude-opus-5-5`).

1. `POST /api/v1/runs` `{"request": "..."}` – returns `202` at once; agents run in the background.
2. `GET /api/v1/runs/{id}` – status, final result, every agent and tool call, tokens and cost.
3. If the status is `awaiting_approval`: `GET /api/v1/approvals` lists what the agent wants
   to do; an `approver` or `admin` calls `POST /api/v1/approvals/{id}/approve` (or `/reject`,
   optionally with `{"comment": "..."}`), and the run continues.

Agents are defined in `app/agents/definitions.py`; their tools in `app/agents/tools.py`.
Tests use a scripted fake (`tests/fake_llm.py`), so they never call the real API.

### Specialist agents

| Agent | Does | Tools |
|---|---|---|
| `research` | Answers from company documents, with citations | `search_documents` (Postgres full-text search) |
| `data_analyst` | Queries customers, invoices, support tickets | `run_sql` (read-only, sandboxed by the database) |
| `workflow` | Sends emails, updates tickets, manages tasks, uses MCP tools | `send_email`*, `update_support_ticket`*, `create_task`*, `list_tasks`, `mcp__<server>__<tool>`* |

\* needs human approval (MCP: per server, on by default).

### Try the demo

1. `POST /api/v1/demo/seed` (admin) – sample customers, invoices, tickets and three policy documents.
2. `POST /api/v1/runs` with e.g. `"Follow up on overdue invoices according to our collections policy"`.
3. Approve the drafted emails at `/api/v1/approvals`; sent emails appear in `GET /api/v1/outbox`
   (no email provider is connected yet, so they wait there as `pending_delivery`).

### Documents

`POST /api/v1/documents` (multipart `file`, optional `title`): .txt, .md or .pdf up to 10 MB.

### MCP servers

`POST /api/v1/mcp-servers` (admin) `{"name": "crm", "url": "https://…/mcp", "headers": {"Authorization": "Bearer …"}}`.
Headers are encrypted with `SECRETS_ENCRYPTION_KEY`. `GET /api/v1/mcp-servers/{id}/tools` tests the connection.
