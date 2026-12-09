"use client";

// AgentOS as an MCP server: the endpoint, API keys, and setup for MCP clients.

import { useState } from "react";

import type { ApiKey, ApiKeyCreated } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorNote, formatTime } from "./ui";

export function McpServerAccess() {
  const { request } = useSession();
  const { data: keys, mutate } = useApi<ApiKey[]>("/api-keys");
  const [name, setName] = useState("Claude Code");
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const endpoint = typeof window === "undefined" ? "/api/mcp" : `${window.location.origin}/api/mcp`;
  const key = created?.key ?? "agentos_…";

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      setCreated(await request<ApiKeyCreated>("/api-keys", { method: "POST", json: { name } }));
      setCopied(false);
      await mutate();
    } catch (e) {
      setError(e);
    }
  }

  async function revoke(id: string) {
    if (!confirm("Revoke this key? Apps using it lose access immediately.")) return;
    try {
      await request(`/api-keys/${id}`, { method: "DELETE" });
      await mutate();
    } catch (e) {
      setError(e);
    }
  }

  const claudeCode = `claude mcp add --transport http agentos ${endpoint} \\\n  --header "Authorization: Bearer ${key}"`;
  const cursor = JSON.stringify(
    { mcpServers: { agentos: { url: endpoint, headers: { Authorization: `Bearer ${key}` } } } },
    null,
    2,
  );

  return (
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="text-sm font-semibold text-slate-900">Use AgentOS from other AI apps</h2>
        <p className="mt-1 text-sm text-slate-600">
          AgentOS is also an MCP server: Claude Code, Cursor or any MCP client can ask the agents, check runs,
          search documents and see pending approvals. Actions still wait for a person here: AI clients can&apos;t
          approve them.
        </p>
        <p className="mt-2 text-sm">
          Endpoint: <code className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-800">{endpoint}</code>
        </p>
      </div>

      <form onSubmit={create} className="flex flex-wrap items-center gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          maxLength={100}
          aria-label="Key name"
          placeholder="What it's for, e.g. Claude Code"
          className="min-w-56 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
        />
        <Button type="submit">Create API key</Button>
      </form>
      <ErrorNote error={error} />

      {created && (
        <div className="space-y-3 rounded-lg border border-emerald-200 bg-emerald-50/60 p-4 text-sm">
          <p className="font-medium text-emerald-900">
            Key created. Copy it now: it won&apos;t be shown again.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="rounded bg-white px-2 py-1 break-all text-slate-900 ring-1 ring-emerald-200">{created.key}</code>
            <Button
              variant="secondary"
              onClick={async () => {
                await navigator.clipboard.writeText(created.key);
                setCopied(true);
              }}
            >
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
        </div>
      )}

      <details className="text-sm">
        <summary className="cursor-pointer text-indigo-600">How to connect an AI app</summary>
        <div className="mt-3 space-y-3">
          <div>
            <p className="mb-1 text-xs font-medium text-slate-500">Claude Code</p>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 font-mono text-xs text-slate-100">{claudeCode}</pre>
          </div>
          <div>
            <p className="mb-1 text-xs font-medium text-slate-500">Cursor (.cursor/mcp.json)</p>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 font-mono text-xs text-slate-100">{cursor}</pre>
          </div>
          <p className="text-xs text-slate-500">
            Then ask, for example: “Ask AgentOS which invoices are overdue.”
          </p>
        </div>
      </details>

      {keys && keys.length > 0 && (
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 text-left text-xs text-slate-500">
            <tr>
              <th className="py-2 font-medium">Name</th>
              <th className="py-2 font-medium">Key</th>
              <th className="py-2 font-medium">Created</th>
              <th className="py-2 font-medium">Last used</th>
              <th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {keys.map((k) => (
              <tr key={k.id}>
                <td className="py-2">{k.name}</td>
                <td className="py-2 font-mono text-xs text-slate-500">{k.prefix}…</td>
                <td className="py-2 text-slate-500">{formatTime(k.created_at)}</td>
                <td className="py-2 text-slate-500">{k.last_used_at ? formatTime(k.last_used_at) : "never"}</td>
                <td className="py-2 text-right">
                  {k.revoked_at ? (
                    <Badge value="rejected" label="revoked" />
                  ) : (
                    <button onClick={() => revoke(k.id)} className="text-xs text-red-600 hover:text-red-800">
                      Revoke
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
