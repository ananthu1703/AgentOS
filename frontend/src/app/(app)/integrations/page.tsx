"use client";

// MCP servers: external tools the Workflow agent can use. Admins add a
// server, test the connection (which lists its tools) and remove it.

import { useState } from "react";

import { Badge, Button, Card, Empty, ErrorNote, PageHeader, formatTime } from "@/components/ui";
import type { McpServer, McpTool } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

export default function IntegrationsPage() {
  const { organization } = useSession();
  const isAdmin = organization?.role === "admin";
  const { data, mutate } = useApi<McpServer[]>(isAdmin ? "/mcp-servers" : null);

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader
        title="Integrations"
        description="Connect MCP servers (Model Context Protocol) to give the Workflow agent new tools, such as a CRM or ticketing system."
      />
      {!isAdmin ? (
        <Card><Empty>Only admins can manage integrations.</Empty></Card>
      ) : (
        <>
          <Card>
            {data?.length === 0 && <Empty>No MCP servers connected yet.</Empty>}
            <ul className="divide-y divide-slate-100">
              {data?.map((server) => (
                <ServerRow key={server.id} server={server} onRemoved={() => mutate()} />
              ))}
            </ul>
          </Card>
          <AddServer onAdded={() => mutate()} />
        </>
      )}
    </div>
  );
}

function ServerRow({ server, onRemoved }: { server: McpServer; onRemoved: () => void }) {
  const { request } = useSession();
  const [tools, setTools] = useState<McpTool[] | null>(null);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function test() {
    setTesting(true);
    setError(null);
    try {
      setTools(await request<McpTool[]>(`/mcp-servers/${server.id}/tools`));
    } catch (e) {
      setTools(null);
      setError(e);
    } finally {
      setTesting(false);
    }
  }

  async function remove() {
    if (!confirm(`Disconnect "${server.name}"? The agents lose its tools.`)) return;
    try {
      await request(`/mcp-servers/${server.id}`, { method: "DELETE" });
      onRemoved();
    } catch (e) {
      setError(e);
    }
  }

  return (
    <li className="space-y-3 px-5 py-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-mono text-sm font-semibold text-slate-900">{server.name}</span>
        <span className="truncate text-sm text-slate-500">{server.url}</span>
        {server.require_approval ? (
          <Badge value="pending_approval" label="actions need approval" />
        ) : (
          <Badge value="high" label="runs without approval" />
        )}
        {server.has_credentials && <Badge value="queued" label="credentials stored (encrypted)" />}
        <span className="ml-auto flex gap-2">
          <Button variant="secondary" onClick={test} disabled={testing}>
            {testing ? "Connecting…" : "Test connection"}
          </Button>
          <Button variant="danger" onClick={remove}>Remove</Button>
        </span>
      </div>
      <p className="text-xs text-slate-400">Added {formatTime(server.created_at)}</p>
      <ErrorNote error={error} />
      {tools && (
        <div className="rounded-lg bg-emerald-50/60 p-3">
          <p className="text-sm font-medium text-emerald-800">
            Connected · {tools.length} {tools.length === 1 ? "tool" : "tools"} available to the Workflow agent
          </p>
          <ul className="mt-2 space-y-1 text-sm">
            {tools.map((tool) => (
              <li key={tool.name}>
                <code className="text-slate-900">{tool.name}</code>
                {tool.description && <span className="text-slate-500"> · {tool.description}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

function AddServer({ onAdded }: { onAdded: () => void }) {
  const { request } = useSession();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [headerName, setHeaderName] = useState("Authorization");
  const [headerValue, setHeaderValue] = useState("");
  const [requireApproval, setRequireApproval] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await request("/mcp-servers", {
        method: "POST",
        json: {
          name,
          url,
          headers: headerName.trim() && headerValue ? { [headerName.trim()]: headerValue } : null,
          require_approval: requireApproval,
        },
      });
      setName("");
      setUrl("");
      setHeaderValue("");
      setRequireApproval(true);
      onAdded();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const input = "rounded-lg border border-slate-300 px-3 py-2 text-sm";
  return (
    <Card className="p-5">
      <h2 className="text-sm font-semibold text-slate-900">Connect an MCP server</h2>
      <form onSubmit={add} className="mt-3 grid gap-3 sm:grid-cols-[12rem_1fr]">
        <label className="text-sm text-slate-600" htmlFor="mcp-name">Name</label>
        <div>
          <input
            id="mcp-name"
            required
            pattern="[a-z0-9_\-]{1,20}"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="crm"
            className={`${input} w-48 font-mono`}
          />
          <p className="mt-1 text-xs text-slate-500">
            Lowercase letters, digits, _ or -. Tools appear as <code>mcp__{name || "name"}__tool</code>.
          </p>
        </div>
        <label className="text-sm text-slate-600" htmlFor="mcp-url">URL</label>
        <input
          id="mcp-url"
          type="url"
          required
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://example.com/mcp"
          className={input}
        />
        <label className="text-sm text-slate-600" htmlFor="mcp-header">Credentials (optional)</label>
        <div className="flex flex-wrap gap-2">
          <input
            id="mcp-header"
            value={headerName}
            onChange={(e) => setHeaderName(e.target.value)}
            aria-label="Header name"
            className={`${input} w-40`}
          />
          <input
            type="password"
            value={headerValue}
            onChange={(e) => setHeaderValue(e.target.value)}
            aria-label="Header value"
            placeholder="Bearer …"
            autoComplete="off"
            className={`${input} flex-1`}
          />
          <p className="w-full text-xs text-slate-500">Encrypted in the database and never shown again.</p>
        </div>
        <span className="text-sm text-slate-600">Approval</span>
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={requireApproval}
            onChange={(e) => setRequireApproval(e.target.checked)}
            className="mt-0.5"
          />
          <span>
            Every call to this server&apos;s tools needs human approval
            <span className="block text-xs text-slate-500">Turn off only for read-only servers you trust.</span>
          </span>
        </label>
        <div className="sm:col-start-2">
          <Button type="submit" disabled={busy}>{busy ? "Connecting…" : "Connect server"}</Button>
        </div>
      </form>
      {error ? <div className="mt-3"><ErrorNote error={error} /></div> : null}
    </Card>
  );
}
