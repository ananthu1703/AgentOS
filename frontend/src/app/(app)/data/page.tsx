"use client";

import { useState } from "react";

import { Badge, Card, Empty, PageHeader, cx, formatMoney, formatTime } from "@/components/ui";
import type { Customer, DocumentInfo, Invoice, OutboxEmail, Ticket } from "@/lib/api";
import { useApi } from "@/lib/session";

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
  const { data } = useApi<DocumentInfo[]>("/documents");
  if (data?.length === 0) return <Empty>No documents.</Empty>;
  return (
    <ul className="divide-y divide-slate-100">
      {data?.map((d) => (
        <li key={d.id} className="flex items-center justify-between px-4 py-3 text-sm">
          <span><span className="font-medium">{d.title}</span> <span className="text-slate-400">{d.filename}</span></span>
          <span className="text-xs text-slate-500">{d.chunk_count} passages · {formatTime(d.created_at)}</span>
        </li>
      ))}
    </ul>
  );
}
