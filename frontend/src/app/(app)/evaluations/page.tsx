"use client";

// The evaluation suite: fixed test requests run through the real agents and
// graded automatically against the organization's data.

import Link from "next/link";
import { useState } from "react";

import { Badge, Button, Card, Empty, ErrorNote, PageHeader, cx, formatDuration, formatTime } from "@/components/ui";
import type { Evaluation, EvaluationDetail, EvaluationResult } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

export default function EvaluationsPage() {
  const { request, organization } = useSession();
  const history = useApi<Evaluation[]>("/evaluations", {
    refreshInterval: (data) => (data?.some((e) => e.status === "running") ? 1500 : 0),
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [starting, setStarting] = useState(false);
  const shownId = selectedId ?? history.data?.[0]?.id ?? null;
  const running = history.data?.some((e) => e.status === "running") ?? false;

  async function start() {
    setStarting(true);
    setError(null);
    try {
      const evaluation = await request<Evaluation>("/evaluations", { method: "POST" });
      setSelectedId(evaluation.id);
      await history.mutate();
    } catch (e) {
      setError(e);
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title="Evaluations"
        description="Test requests run through the real agents and graded automatically against your data. Actions are proposed but rejected automatically, so nothing is sent."
        actions={
          organization?.role === "admin" && (
            <Button onClick={start} disabled={starting || running}>
              {running ? "Running…" : "Run evaluation"}
            </Button>
          )
        }
      />
      <ErrorNote error={error} />

      {history.data?.length === 0 && (
        <Card>
          <Empty>
            No evaluations yet. Each one runs a set of test requests (collections, policy questions, SLA tickets, a
            receivables report) and checks the agents&apos; work against the policies and the database.
          </Empty>
        </Card>
      )}

      {shownId && <EvaluationView id={shownId} />}

      {history.data && history.data.length > 1 && (
        <Card>
          <h2 className="px-5 pt-4 text-sm font-semibold text-slate-900">History</h2>
          <ul className="mt-2 divide-y divide-slate-100">
            {history.data.map((e) => (
              <li key={e.id}>
                <button
                  onClick={() => setSelectedId(e.id)}
                  className={cx(
                    "flex w-full items-center justify-between gap-4 px-5 py-2.5 text-left text-sm hover:bg-slate-50",
                    e.id === shownId && "bg-indigo-50/60",
                  )}
                >
                  <span className="text-slate-700">{formatTime(e.created_at)}</span>
                  <span className="text-xs text-slate-500">{e.model ?? ""}</span>
                  <Score evaluation={e} />
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function Score({ evaluation }: { evaluation: Evaluation }) {
  if (evaluation.status !== "completed") return <Badge value={evaluation.status} />;
  const all = evaluation.cases_passed === evaluation.cases_total;
  return (
    <Badge value={all ? "passed" : "failed"} label={`${evaluation.cases_passed}/${evaluation.cases_total} passed`} />
  );
}

function EvaluationView({ id }: { id: string }) {
  const { data } = useApi<EvaluationDetail>(`/evaluations/${id}`, {
    refreshInterval: (d) => (!d || d.status === "running" ? 1000 : 0),
  });
  if (!data) return <p className="text-slate-400">Loading…</p>;

  const checks = data.results.flatMap((r) => r.checks);
  const cost = data.results.reduce((sum, r) => sum + Number(r.cost_usd), 0);
  const modelTime = data.results.reduce((sum, r) => sum + r.model_latency_ms, 0);

  return (
    <div className="space-y-4">
      <Card className="flex flex-wrap items-center gap-x-10 gap-y-3 p-5">
        <div>
          <p className="text-xs font-medium text-slate-500">Test cases passed</p>
          <p className="text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">
            {data.cases_passed}/{data.cases_total}
          </p>
        </div>
        <div>
          <p className="text-xs font-medium text-slate-500">Checks passed</p>
          <p className="text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">
            {checks.filter((c) => c.passed).length}/{checks.length}
          </p>
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-xs">
          <dt className="text-slate-500">Model</dt>
          <dd className="text-slate-800">{data.model ?? "–"}</dd>
          <dt className="text-slate-500">Cost</dt>
          <dd className="text-slate-800">${cost.toFixed(4)}</dd>
          <dt className="text-slate-500">Model time</dt>
          <dd className="text-slate-800">{formatDuration(modelTime)}</dd>
          <dt className="text-slate-500">Started</dt>
          <dd className="text-slate-800">{formatTime(data.created_at)}</dd>
        </dl>
        <div className="ml-auto">
          <Score evaluation={data} />
        </div>
      </Card>
      {data.error && <ErrorNote error={data.error} />}

      {data.results.map((result) => (
        <CaseResult key={result.case_name} result={result} />
      ))}
      {data.status === "running" && (
        <p className="flex items-center gap-2 text-sm text-slate-500">
          <span className="size-2 animate-pulse rounded-full bg-indigo-500" />
          Running test case {data.results.length + 1} of {data.cases_total}…
        </p>
      )}
    </div>
  );
}

function CaseResult({ result }: { result: EvaluationResult }) {
  return (
    <Card className="p-5">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="font-medium text-slate-900">{result.case_name}</h3>
          <p className="mt-0.5 text-sm text-slate-500">“{result.request}”</p>
        </div>
        <Badge value={result.passed ? "passed" : "failed"} />
      </div>
      <ul className="mt-4 space-y-1.5 text-sm">
        {result.checks.map((check) => (
          <li key={check.name} className="flex gap-2">
            <span
              aria-label={check.passed ? "passed" : "failed"}
              className={cx("w-4 shrink-0 text-center font-bold", check.passed ? "text-emerald-600" : "text-red-600")}
            >
              {check.passed ? "✓" : "✗"}
            </span>
            <span className={check.passed ? "text-slate-700" : "text-red-700"}>
              {check.name}
              {check.detail && <span className="text-slate-400"> · {check.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
      {result.error && <div className="mt-3"><ErrorNote error={result.error} /></div>}
      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-100 pt-3 text-xs text-slate-500">
        <span>{result.llm_calls} model calls</span>
        <span>{(result.input_tokens + result.output_tokens).toLocaleString()} tokens</span>
        <span>${Number(result.cost_usd).toFixed(4)}</span>
        <span>{formatDuration(result.model_latency_ms)} model time</span>
        {result.run_id && (
          <Link href={`/runs/${result.run_id}`} className="ml-auto text-indigo-600 hover:underline">
            See how the agents worked →
          </Link>
        )}
      </div>
    </Card>
  );
}
