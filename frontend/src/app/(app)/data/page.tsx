"use client";

import { useState } from "react";

import { Badge, Button, Card, Empty, ErrorNote, PageHeader, cx, formatMoney, formatTime } from "@/components/ui";
import type { Customer, DocumentInfo, Invoice, OutboxEmail, Ticket } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

const TABS = ["Invoices", "Support tickets", "Outbox", "Documents"] as const;
type Tab = (typeof TABS)[number];

export default function DataPage() {
  const [tab, setTab] = useState<Tab>("Invoices");
  const customers = useApi<Customer[]>("/customers");
  const customerName = (id: string) => {
    const c = customers.data?.find((c) => c.id === id);
    return c?.company ?? c?.name ?? "";
  };

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Business data"
        description="What the agents work with. The data analyst can only read it through a sandboxed, read-only SQL role."
      />
      <div className="mb-4 flex gap-1 border-b border-slate-200">
        {TABS.map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={cx(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              t === tab ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-slate-500 hover:text-slate-900",
            )}
          >
            {t}
          </button>
        ))}
      </div>
      <Card>
        {tab === "Invoices" && <Invoices customerName={customerName} />}
        {tab === "Support tickets" && <Tickets customerName={customerName} />}
        {tab === "Outbox" && <Outbox />}
        {tab === "Documents" && <Documents />}
      </Card>
    </div>
  );
}

const th = "px-4 py-2 text-left text-xs font-medium text-slate-500";
const td = "px-4 py-2.5";

function Invoices({ customerName }: { customerName: (id: string) => string }) {
  const { data } = useApi<Invoice[]>("/invoices");
  if (data?.length === 0) return <Empty>No invoices. Load the demo data from the console.</Empty>;
  const today = new Date().toISOString().slice(0, 10);
  return (
    <table className="w-full text-sm">
      <thead className="border-b border-slate-200">
        <tr><th className={th}>Invoice</th><th className={th}>Customer</th><th className={th}>Amount</th><th className={th}>Due</th><th className={th}>Status</th></tr>
      </thead>
      <tbody className="divide-y divide-slate-100">
        {data?.map((i) => (
          <tr key={i.id}>
            <td className={cx(td, "font-medium")}>{i.number}</td>
            <td className={td}>{customerName(i.customer_id)}</td>
            <td className={cx(td, "tabular-nums")}>{formatMoney(i.amount, i.currency)}</td>
            <td className={cx(td, "text-slate-500")}>{i.due_on}</td>
            <td className={td}>
              {i.status === "unpaid" && i.due_on < today ? <Badge value="overdue" /> : <Badge value={i.status} />}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Tickets({ customerName }: { customerName: (id: string) => string }) {
  const { data } = useApi<Ticket[]>("/support-tickets");
  if (data?.length === 0) return <Empty>No support tickets.</Empty>;
  return (
    <table className="w-full text-sm">
      <thead className="border-b border-slate-200">
        <tr><th className={th}>Subject</th><th className={th}>Customer</th><th className={th}>Priority</th><th className={th}>Status</th><th className={th}>Opened</th></tr>
      </thead>
      <tbody className="divide-y divide-slate-100">
        {data?.map((t) => (
          <tr key={t.id} className="align-top">
            <td className={td}>
              <p className="font-medium">{t.subject}</p>
              {t.notes && <p className="mt-1 text-xs whitespace-pre-wrap text-amber-700">{t.notes}</p>}
            </td>
            <td className={td}>{customerName(t.customer_id)}</td>
            <td className={td}><Badge value={t.priority} /></td>
            <td className={td}><Badge value={t.status} /></td>
            <td className={cx(td, "text-xs whitespace-nowrap text-slate-500")}>{formatTime(t.created_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Outbox() {
  const { data } = useApi<OutboxEmail[]>("/outbox");
  if (data?.length === 0) return <Empty>No emails yet. Approved agent emails appear here.</Empty>;
  return (
    <ul className="divide-y divide-slate-100">
      {data?.map((e) => (
        <li key={e.id} className="px-4 py-3">
          <details>
            <summary className="flex cursor-pointer items-center justify-between gap-4 text-sm">
              <span><span className="font-medium">{e.subject}</span> <span className="text-slate-500">→ {e.to}</span></span>
              <span className="flex shrink-0 items-center gap-3">
                <span className="text-xs text-slate-400">{formatTime(e.created_at)}</span>
                <Badge value={e.status} label="pending delivery" />
              </span>
            </summary>
            <p className="mt-2 rounded-lg bg-slate-50 px-3 py-2 text-sm whitespace-pre-wrap text-slate-700">{e.body}</p>
          </details>
        </li>
      ))}
    </ul>
  );
}

function Documents() {
  const { request, organization } = useSession();
  const { data, mutate } = useApi<DocumentInfo[]>("/documents");
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const isAdmin = organization?.role === "admin";

  async function upload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;
    const formElement = event.currentTarget; // React clears currentTarget after an await
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    setBusy(true);
    setError(null);
    try {
      await request("/documents", { method: "POST", body: form });
      setFile(null);
      setTitle("");
      formElement.reset();
      await mutate();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function remove(document: DocumentInfo) {
    if (!confirm(`Delete "${document.title}"? Agents will no longer find it.`)) return;
    try {
      await request(`/documents/${document.id}`, { method: "DELETE" });
      await mutate();
    } catch (e) {
      setError(e);
    }
  }

  return (
    <div>
      <form onSubmit={upload} className="flex flex-wrap items-center gap-3 border-b border-slate-100 p-4">
        <input
          type="file"
          accept=".txt,.md,.pdf"
          required
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-2 file:text-sm file:font-medium file:text-slate-700 hover:file:bg-slate-200"
        />
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Title (optional)"
          maxLength={300}
          className="min-w-48 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
        />
        <Button type="submit" disabled={!file || busy}>{busy ? "Uploading…" : "Upload"}</Button>
        <p className="w-full text-xs text-slate-500">
          .txt, .md or .pdf, up to 10 MB. The Research agent can search it as soon as it is uploaded.
        </p>
        {error ? <div className="w-full"><ErrorNote error={error} /></div> : null}
      </form>
      {data?.length === 0 && <Empty>No documents yet.</Empty>}
      <ul className="divide-y divide-slate-100">
        {data?.map((d) => (
          <li key={d.id} className="flex items-center justify-between gap-4 px-4 py-3 text-sm">
            <span className="space-y-1">
              <span className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{d.title}</span>
                <span className="text-slate-400">{d.filename}</span>
                {d.injection_warning && <Badge value="failed" label="possible prompt injection" />}
              </span>
              {d.injection_warning && (
                <span className="block text-xs text-red-700">
                  Contains text aimed at AI agents: <q className="italic">{d.injection_warning}</q>
                </span>
              )}
            </span>
            <span className="flex items-center gap-4 text-xs text-slate-500">
              {d.chunk_count} {d.chunk_count === 1 ? "passage" : "passages"} · {formatTime(d.created_at)}
              {isAdmin && (
                <button onClick={() => remove(d)} className="text-red-600 hover:text-red-800">Delete</button>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
