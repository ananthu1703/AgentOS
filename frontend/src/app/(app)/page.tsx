"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Badge, Button, Card, Empty, ErrorNote, PageHeader, formatTime } from "@/components/ui";
import { VoiceInput } from "@/components/voice-input";
import type { Customer, Run } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

const SUGGESTIONS = [
  "Follow up on overdue invoices according to our collections policy",
  "What does our refund policy say about duplicate charges?",
  "Investigate our open support tickets and flag anything breaching the SLA",
  "Give me a report on receivables by customer",
];

export default function ConsolePage() {
  const { request, organization } = useSession();
  const router = useRouter();
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const runs = useApi<Run[]>("/runs", {
    // Keep statuses fresh while anything is still in progress.
    refreshInterval: (data) =>
      data?.some((r) => r.status === "queued" || r.status === "running") ? 1500 : 5000,
  });
  const customers = useApi<Customer[]>("/customers");

  async function startRun(requestText: string) {
    setBusy(true);
    setError(null);
    try {
      const run = await request<Run>("/runs", { method: "POST", json: { request: requestText } });
      router.push(`/runs/${run.id}`);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }

  async function seedDemo() {
    setError(null);
    try {
      await request("/demo/seed", { method: "POST" });
      await customers.mutate();
    } catch (e) {
      setError(e);
    }
  }

  const needsDemoData = customers.data?.length === 0;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Agent console"
        description="Describe the work. The orchestrator plans it and delegates to specialist agents."
      />

      {needsDemoData && (
        <Card className="mb-6 flex items-center justify-between gap-4 border-indigo-200 bg-indigo-50 p-4">
          <p className="text-sm text-indigo-900">
            This organization has no business data yet. Load sample customers, invoices, support
            tickets and policy documents to try the demo.
          </p>
          {organization?.role === "admin" ? (
            <Button onClick={seedDemo}>Load demo data</Button>
          ) : (
            <p className="text-xs text-indigo-700">Ask an admin to load it.</p>
          )}
        </Card>
      )}

      <Card className="p-4">
        <form
          action={() => {
            if (text.trim()) startRun(text.trim());
          }}
        >
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) e.currentTarget.form?.requestSubmit();
            }}
            rows={3}
            placeholder="e.g. Follow up on overdue invoices according to our collections policy"
            className="w-full resize-none border-0 text-base outline-none placeholder:text-slate-400"
          />
          <div className="flex items-center justify-between gap-4 border-t border-slate-100 pt-3">
            <p className="text-xs text-slate-400">⌘ + Enter to run</p>
            <span className="flex items-center gap-2">
              {/* The transcript fills the box; the user checks it, then presses Run. */}
              <VoiceInput onText={(spoken) => setText((current) => (current.trim() ? `${current.trim()} ${spoken}` : spoken))} />
              <Button type="submit" disabled={busy || !text.trim()}>
                {busy ? "Starting…" : "Run agents"}
              </Button>
            </span>
          </div>
        </form>
      </Card>
      <div className="mt-3 flex flex-wrap gap-2">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            onClick={() => setText(s)}
            className="rounded-full border border-slate-200 bg-white px-3 py-1 text-xs text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
          >
            {s}
          </button>
        ))}
      </div>
      <div className="mt-3">
        <ErrorNote error={error} />
      </div>

      <h2 className="mt-10 mb-3 text-sm font-semibold text-slate-900">Recent runs</h2>
      <Card>
        {runs.data?.length === 0 && <Empty>No runs yet. Start one above.</Empty>}
        <ul className="divide-y divide-slate-100">
          {runs.data?.map((run) => (
            <li key={run.id}>
              <Link
                href={`/runs/${run.id}`}
                className="flex items-center justify-between gap-4 px-4 py-3 hover:bg-slate-50"
              >
                <span className="truncate text-sm text-slate-800">{run.request}</span>
                <span className="flex shrink-0 items-center gap-3">
                  <span className="text-xs text-slate-400">{formatTime(run.created_at)}</span>
                  <Badge value={run.status} />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
