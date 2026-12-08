# AgentOS frontend

Next.js app for AgentOS: agent console with live run progress, approvals inbox,
business data and audit log. It talks to the FastAPI backend in the repo root.

```bash
nvm use            # Node 24 (see .nvmrc)
npm install
npm run dev        # http://localhost:3000
```

The backend must be running (`uv run fastapi dev` in the repo root). Requests to
`/api/*` are forwarded to it by `next.config.ts`; set `BACKEND_URL` if it isn't on
`http://localhost:8000`.

| Path | What it does |
|---|---|
| `src/lib/api.ts` | Typed `fetch` client and the API's response types |
| `src/lib/session.tsx` | Signed-in user, token (localStorage) and current organization; `useApi` hook (SWR) |
| `src/components/app-shell.tsx` | Sidebar navigation, approval count, sign-in guard |
| `src/components/approval-card.tsx` | An action awaiting approval, shown exactly as it will run |
| `src/components/ui.tsx` | Badges, cards, buttons, Markdown rendering |
| `src/app/login` | Sign in, or create an organization |
| `src/app/(app)/page.tsx` | Agent console: start a run, recent runs, load demo data |
| `src/app/(app)/runs/[id]` | A run, live: result, pending approvals, timeline of agents and tools |
| `src/app/(app)/approvals`, `audit` | Approvals inbox, audit log |
| `src/app/(app)/data` | Business data: invoices, tickets, outbox; upload and delete documents |
| `src/app/(app)/monitoring` | Runs, cost, tokens, latency, approvals, per agent and tool; runs-per-day chart |
| `src/app/(app)/evaluations` | Run the evaluation suite and see each check |
| `src/app/(app)/team` | Members and roles |
| `src/app/(app)/integrations` | Connect, test and remove MCP servers |
