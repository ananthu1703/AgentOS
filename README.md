# AgentOS API

[![Tests](https://github.com/ananthu1703/AgentOS/actions/workflows/tests.yml/badge.svg)](https://github.com/ananthu1703/AgentOS/actions/workflows/tests.yml)

FastAPI backend for AgentOS – Enterprise AI Workforce. The Next.js frontend is in
[`frontend/`](frontend/README.md): run the backend, then `cd frontend && npm install && npm run dev`.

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

Agents call Claude: set `ANTHROPIC_API_KEY` in `.env`, or sign in with `ant auth login`
(model: `AGENT_MODEL`, default `claude-opus-5-5`). No credits? Use scripted demo mode (below).

1. `POST /api/v1/runs` `{"request": "..."}` – returns `202` at once; agents run in the background.
2. `GET /api/v1/runs/{id}` – status, final result, every agent and tool call, tokens and cost.
3. If the status is `awaiting_approval`: `GET /api/v1/approvals` lists what the agent wants
   to do; an `approver` or `admin` calls `POST /api/v1/approvals/{id}/approve` (or `/reject`,
   optionally with `{"comment": "..."}`), and the run continues.

Agents are defined in `app/agents/definitions.py`; their tools in `app/agents/tools/`.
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

### Scripted demo mode (no Claude API needed)

Set `LLM_PROVIDER=scripted` in `.env`. Claude is then replaced by
`app/agents/scripted_llm.py`, which plays each agent from a script for these requests:

- "Follow up on overdue invoices according to our collections policy"
- "What does our refund policy say about duplicate charges?"
- "Investigate our open support tickets and flag anything breaching the SLA"
- "Give me a report on receivables by customer"

Only the agents' decisions are scripted. The tools are real: SQL runs in the sandbox, the
documents are searched and cited, and emails and ticket updates wait for approval and are
audited. Other requests get a reply explaining the mode. Set `LLM_PROVIDER=claude` for real agents.

### Documents

`POST /api/v1/documents` (multipart `file`, optional `title`): .txt, .md or .pdf up to 10 MB.

### MCP servers

`POST /api/v1/mcp-servers` (admin) `{"name": "crm", "url": "https://…/mcp", "headers": {"Authorization": "Bearer …"}}`.
Headers are encrypted with `SECRETS_ENCRYPTION_KEY`. `GET /api/v1/mcp-servers/{id}/tools` tests the connection.
