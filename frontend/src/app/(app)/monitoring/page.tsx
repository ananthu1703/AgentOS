"use client";

// Agent activity: runs, model usage and cost, latency, tools and approvals,
// plus the latest evaluation score. Everything comes from GET /monitoring.

import Link from "next/link";
import { useState } from "react";

import { AgentTag, Card, Empty, PageHeader, cx, formatDuration } from "@/components/ui";
import type { Monitoring } from "@/lib/api";
import { useApi } from "@/lib/session";

const RANGES = [7, 14, 30] as const;

export default function MonitoringPage() {
  const [days, setDays] = useState<number>(14);
  const { data, error } = useApi<Monitoring>(`/monitoring?days=${days}`, { refreshInterval: 10000 });

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PageHeader
        title="Monitoring"
        description="How the agents are doing: volume, reliability, cost and speed. Evaluation runs are not counted here."
        actions={
          <div className="flex rounded-lg border border-slate-300 bg-white p-0.5 text-sm">
            {RANGES.map((range) => (
              <button
                key={range}
                onClick={() => setDays(range)}
                className={cx(
                  "rounded-md px-3 py-1",
                  range === days ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900",
                )}
              >
                {range} days
              </button>
            ))}
          </div>
        }
      />
      {error && <p className="text-sm text-red-600">{String(error.message ?? error)}</p>}
      {!data ? <p className="text-slate-400">Loading…</p> : <Dashboard data={data} />}
    </div>
  );
}

function Dashboard({ data }: { data: Monitoring }) {
  const { runs, usage, approvals } = data;
  const scripted = usage.llm_calls > 0 && usage.input_tokens === 0;
  const evaluation = data.latest_evaluation;

  return (
    <>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Runs" value={runs.total.toLocaleString()}>
          {runs.completed} completed · {runs.failed} failed
          {runs.awaiting_approval > 0 && ` · ${runs.awaiting_approval} waiting`}
        </Stat>
        <Stat
          label="Success rate"
          value={runs.success_rate === null ? "–" : `${Math.round(runs.success_rate * 100)}%`}
        >
          of finished runs
        </Stat>
        <Stat label="Model cost" value={`$${Number(usage.cost_usd).toFixed(2)}`}>
          {scripted ? "scripted demo mode: no API cost" : `${usage.llm_calls.toLocaleString()} model calls`}
        </Stat>
        <Stat
          label="Tokens"
          value={(usage.input_tokens + usage.output_tokens).toLocaleString()}
        >
          {usage.input_tokens.toLocaleString()} in · {usage.output_tokens.toLocaleString()} out
          {usage.cache_read_input_tokens > 0 && ` · ${usage.cache_read_input_tokens.toLocaleString()} cached`}
        </Stat>
        <Stat label="Model latency (p95)" value={formatDuration(usage.p95_latency_ms)}>
          average {formatDuration(usage.avg_latency_ms)} per call
        </Stat>
        <Stat label="Run duration" value={formatDuration(runs.avg_duration_seconds && runs.avg_duration_seconds * 1000)}>
          average, including time waiting for approval
        </Stat>
        <Stat label="Approval decisions" value={formatDuration(approvals.median_decision_seconds && approvals.median_decision_seconds * 1000)}>
          median wait · {approvals.approved} approved · {approvals.rejected} rejected
          {approvals.pending > 0 && ` · ${approvals.pending} pending`}
        </Stat>
        <Link href="/evaluations" className="group">
          <Stat
            label="Evaluation accuracy"
            value={evaluation ? `${evaluation.cases_passed}/${evaluation.cases_total}` : "–"}
          >
            <span className="text-indigo-600 group-hover:underline">
              {evaluation ? "test cases passed in the latest run →" : "Run the evaluation suite →"}
            </span>
          </Stat>
        </Link>
      </div>

      <Card className="p-5">
        <h2 className="text-sm font-semibold text-slate-900">Runs per day</h2>
        <DailyRuns daily={data.daily} />
      </Card>

      <div className="grid gap-6">
        <Card>
          <h2 className="px-5 pt-4 text-sm font-semibold text-slate-900">By agent</h2>
          {data.agents.length === 0 ? (
            <Empty>No agent activity in this period.</Empty>
          ) : (
            <table className="mt-2 w-full text-sm">
              <thead className="border-b border-slate-200">
                <tr>
                  <th className={th}>Agent</th>
                  <th className={thNum}>Model calls</th>
                  <th className={thNum}>Tokens</th>
                  <th className={thNum}>Cost</th>
                  <th className={thNum}>Latency avg / p95</th>
                  <th className={thNum}>Tool calls</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.agents.map((a) => (
                  <tr key={a.agent_name}>
                    <td className={td}><AgentTag name={a.agent_name} /></td>
                    <td className={tdNum}>{a.llm_calls}</td>
                    <td className={tdNum}>{(a.input_tokens + a.output_tokens).toLocaleString()}</td>
                    <td className={tdNum}>${Number(a.cost_usd).toFixed(4)}</td>
                    <td className={tdNum}>
                      {formatDuration(a.avg_latency_ms)} / {formatDuration(a.p95_latency_ms)}
                    </td>
                    <td className={tdNum}>
                      {a.tool_calls}
                      {a.failed_tool_calls > 0 && <span className="text-red-600"> ({a.failed_tool_calls} failed)</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card>
          <h2 className="px-5 pt-4 text-sm font-semibold text-slate-900">By tool</h2>
          {data.tools.length === 0 ? (
            <Empty>No tools used in this period.</Empty>
          ) : (
            <table className="mt-2 w-full text-sm">
              <thead className="border-b border-slate-200">
                <tr>
                  <th className={th}>Tool</th>
                  <th className={thNum}>Calls</th>
                  <th className={thNum}>Approved</th>
                  <th className={thNum}>Rejected</th>
                  <th className={thNum}>Failed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.tools.map((t) => (
                  <tr key={t.tool_name}>
                    <td className={cx(td, "font-mono text-xs")}>{t.tool_name}</td>
                    <td className={tdNum}>{t.calls}</td>
                    <td className={tdNum}>{t.approved || "–"}</td>
                    <td className={tdNum}>{t.rejected || "–"}</td>
                    <td className={cx(tdNum, t.failed > 0 && "text-red-600")}>{t.failed || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    </>
  );
}

const th = "px-5 py-2 text-left text-xs font-medium text-slate-500";
const thNum = "px-5 py-2 text-right text-xs font-medium text-slate-500";
const td = "px-5 py-2.5";
const tdNum = "px-5 py-2.5 text-right tabular-nums text-slate-700";

function Stat({ label, value, children }: { label: string; value: string; children: React.ReactNode }) {
  return (
    <Card className="h-full p-4">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{children}</p>
    </Card>
  );
}

/** One series (runs), so no legend: the title names it. Hover a day for its details. */
function DailyRuns({ daily }: { daily: Monitoring["daily"] }) {
  const [hovered, setHovered] = useState<number | null>(null);
  const max = Math.max(1, ...daily.map((d) => d.runs));
  // A round top value for the axis, so the gridline label reads cleanly.
  const top = max <= 5 ? max : Math.ceil(max / 5) * 5;
  const label = (day: string) =>
    new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  const point = hovered === null ? null : daily[hovered];

  return (
    <div className="mt-4">
      <div className="relative flex h-40 items-end gap-0.5 border-b border-slate-300 pl-8">
        <span className="absolute top-2 left-0 -translate-y-1/2 text-xs text-slate-400 tabular-nums">{top}</span>
        <span className="absolute bottom-0 left-0 text-xs text-slate-400">0</span>
        <div className="pointer-events-none absolute top-2 right-0 left-8 border-t border-dashed border-slate-200" />
        {daily.map((d, i) => (
          <div
            key={d.day}
            onMouseEnter={() => setHovered(i)}
            onMouseLeave={() => setHovered(null)}
            className="relative flex h-full flex-1 items-end"
          >
            <div
              className={cx("w-full rounded-t-[4px] transition-colors", hovered === i ? "bg-indigo-700" : "bg-indigo-500")}
              style={{ height: `calc((100% - 0.5rem) * ${d.runs / top})` }}
            />
          </div>
        ))}
        {point && hovered !== null && (
          <div
            className={cx(
              "pointer-events-none absolute -top-2 z-10 w-44 -translate-y-full rounded-lg bg-slate-900 px-3 py-2 text-xs text-slate-200 shadow-lg",
              // Keep the tooltip inside the chart near either edge.
              hovered < daily.length * 0.2 ? "" : hovered > daily.length * 0.8 ? "-translate-x-full" : "-translate-x-1/2",
            )}
            style={{ left: `calc(2rem + (100% - 2rem) * ${(hovered + 0.5) / daily.length})` }}
          >
            <p className="font-medium text-white">{label(point.day)}</p>
            <p>{point.runs} runs{point.failed > 0 && ` · ${point.failed} failed`}</p>
            <p>{point.tokens.toLocaleString()} tokens · ${Number(point.cost_usd).toFixed(4)}</p>
          </div>
        )}
      </div>
      <div className="mt-1 flex justify-between pl-8 text-xs text-slate-400">
        <span>{label(daily[0].day)}</span>
        <span>{label(daily[daily.length - 1].day)}</span>
      </div>
    </div>
  );
}
