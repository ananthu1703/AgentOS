"use client";

// One run, live: the final answer, actions waiting for approval, and a timeline
// of every delegation and tool call. Polls while the agents are working.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef } from "react";

import { ApprovalCard, ToolInput } from "@/components/approval-card";
import { TraceWaterfall } from "@/components/trace-waterfall";
import { AGENTS, AgentTag, Badge, Card, ErrorNote, MarkdownText, cx } from "@/components/ui";
import type { RunDetail, SearchResultBlock, ToolCall, TraceSpan } from "@/lib/api";
import { type LiveState, useRunEvents } from "@/lib/live";
import { useApi } from "@/lib/session";

const ACTIVE = new Set(["queued", "running"]);

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const connected = useRef(false);
  const { data: run, error, mutate } = useApi<RunDetail>(`/runs/${id}`, {
    // Live events drive updates; polling is the fallback (fast while agents work,
    // slower while waiting, rare while the stream is connected).
    refreshInterval: (data) =>
      data && !ACTIVE.has(data.status) && data.status !== "awaiting_approval"
        ? 0
        : connected.current
          ? 5000
          : data?.status === "awaiting_approval"
            ? 3000
            : 1000,
  });
  const live = useRunEvents(id, () => mutate());
  useEffect(() => {
    connected.current = live.connected;
  }, [live.connected]);

  if (error) return <ErrorNote error={error} />;
  if (!run) return <p className="text-slate-400">Loading…</p>;

  const pending = run.tool_calls.filter((c) => c.status === "pending_approval");
  const isScripted = run.usage.llm_calls > 0 && run.usage.input_tokens === 0;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <Link href="/" className="text-sm text-slate-500 hover:text-slate-900">
          ← Agent console
        </Link>
        <div className="mt-2 flex items-start justify-between gap-4">
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">{run.request}</h1>
          <Badge value={run.status} />
        </div>
        <p className="mt-1 text-xs text-slate-500">
          {run.usage.llm_calls} model calls ·{" "}
          {isScripted
            ? "scripted demo mode (no Claude API cost)"
            : `${(run.usage.input_tokens + run.usage.output_tokens).toLocaleString()} tokens · $${Number(run.usage.cost_usd).toFixed(4)}`}
        </p>
      </div>

      <SecurityBanner calls={run.tool_calls} />

      {pending.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-amber-800">
            Waiting for approval ({pending.length}): the run continues once these are decided
          </h2>
          {pending.map((call) => (
            <ApprovalCard key={call.id} call={call} onDecided={() => mutate()} />
          ))}
        </section>
      )}

      {run.result && (
        <Card className="p-5">
          <h2 className="mb-3 text-sm font-semibold text-slate-900">Result</h2>
          <MarkdownText>{run.result}</MarkdownText>
        </Card>
      )}
      {run.error && <ErrorNote error={run.error} />}

      <section>
        <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-900">
          How the agents worked
          {live.connected && ACTIVE.has(run.status) && (
            <span className="flex items-center gap-1 text-xs font-normal text-emerald-600">
              <span className="size-1.5 animate-pulse rounded-full bg-emerald-500" /> live
            </span>
          )}
        </h2>
        <Timeline run={run} live={live} />
      </section>

      <section>
        <h2 className="mb-1 text-sm font-semibold text-slate-900">Trace</h2>
        <p className="mb-3 text-xs text-slate-500">
          OpenTelemetry spans of this run (GenAI conventions): where the time went, per agent, model call and tool.
        </p>
        <Card className="p-5">
          <RunTrace run={run} />
        </Card>
      </section>
    </div>
  );
}

function Timeline({ run, live }: { run: RunDetail; live: LiveState }) {
  // Depth of each agent conversation: orchestrator 0, specialists 1.
  const byId = new Map(run.invocations.map((i) => [i.id, i]));
  const depth = (invocationId: string): number => {
    const parent = byId.get(invocationId)?.parent_id;
    return parent ? 1 + depth(parent) : 0;
  };
  const calls = [...run.tool_calls].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const working = ACTIVE.has(run.status);

  return (
    <Card className="p-5">
      <ol className="space-y-4">
        <li className="flex items-center gap-2 text-sm">
          <AgentTag name="orchestrator" />
          <span className="text-slate-600">received the request and planned the work</span>
        </li>
        {calls.map((call) => (
          <li key={call.id} className={cx(depth(call.invocation_id) > 0 && "ml-8 border-l-2 border-slate-100 pl-4")}>
            <TimelineStep call={call} waiting={run.status === "awaiting_approval"} />
          </li>
        ))}
        {working && <LiveStep live={live} />}
      </ol>
    </Card>
  );
}

const OUTCOME: Record<string, string> = { completed: "completed", failed: "failed", awaiting_approval: "paused" };

function RunTrace({ run }: { run: RunDetail }) {
  // Spans are exported a moment after each step: refresh until the latest
  // execution's outcome matches the run's status.
  const { data } = useApi<TraceSpan[]>(`/runs/${run.id}/trace?status=${run.status}`, {
    refreshInterval: (spans) => {
      const roots = (spans ?? []).filter((s) => s.kind === "run");
      const latest = roots.at(-1)?.attributes["agentos.run.outcome"];
      return latest && latest === OUTCOME[run.status] ? 0 : 1500;
    },
  });
  if (!data) return <p className="text-sm text-slate-400">Loading…</p>;
  return <TraceWaterfall spans={data} />;
}

/** What's happening right now, from the live event stream. */
function LiveStep({ live }: { live: LiveState }) {
  if (live.writing) {
    return (
      <li className="space-y-2">
        <p className="flex items-center gap-2 text-sm">
          <AgentTag name={live.writing.agent} />
          <span className="text-slate-600">is writing</span>
        </p>
        <div className="rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-sm text-slate-700">
          <MarkdownText>{live.writing.text}</MarkdownText>
          <span className="inline-block h-4 w-1.5 animate-pulse bg-indigo-500" aria-label="writing" />
        </div>
      </li>
    );
  }
  return (
    <li className="flex items-center gap-2 text-sm text-slate-400">
      <span className="size-2 animate-pulse rounded-full bg-indigo-500" />
      {live.thinking ? (
        <>
          <AgentTag name={live.thinking} /> <span>is thinking…</span>
        </>
      ) : (
        "Agents are working…"
      )}
    </li>
  );
}

function TimelineStep({ call, waiting }: { call: ToolCall; waiting: boolean }) {
  const input = call.input as Record<string, string>;
  if (call.tool_name === "delegate_to_agent") {
    const target = AGENTS[input.agent]?.label ?? input.agent;
    return (
      <div className="space-y-2">
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <AgentTag name={call.agent_name} />
          <span className="text-slate-600">delegated to</span>
          <AgentTag name={input.agent} />
          {call.status === "executing" ? (
            <Badge value={waiting ? "awaiting_approval" : "running"} />
          ) : (
            <Badge value={call.status} />
          )}
        </p>
        <p className="rounded-lg bg-slate-50 px-3 py-2 text-sm whitespace-pre-wrap text-slate-600">
          {input.task.split("\n")[0]}
        </p>
        {call.output && (
          <details className="text-sm">
            <summary className="cursor-pointer text-indigo-600">Report from {target}</summary>
            <div className="mt-2 rounded-lg border border-slate-100 p-3">
              <MarkdownText>{call.output}</MarkdownText>
            </div>
          </details>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <AgentTag name={call.agent_name} />
        <span className="text-slate-600">used</span>
        <code className="text-slate-900">{call.tool_name}</code>
        <Badge value={call.status} />
        {call.requires_approval && <span className="text-xs text-slate-400">needs approval</span>}
        {call.security_flag && <Badge value="failed" label="possible prompt injection" />}
      </p>
      {/* Emails are shown in full in the approval cards and the outbox. */}
      <ToolInput call={call} compact />
      {call.decision_comment && (
        <p className="text-xs text-slate-500">Reviewer: “{call.decision_comment}”</p>
      )}
      {call.output_blocks && <SearchResults blocks={call.output_blocks} />}
      {call.output && <ToolOutput call={call} />}
    </div>
  );
}

/** Shown when anything the agents read looked like instructions planted for AI agents. */
function SecurityBanner({ calls }: { calls: ToolCall[] }) {
  const flagged = calls.filter((c) => c.security_flag);
  if (flagged.length === 0) return null;
  return (
    <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm">
      <p className="font-semibold text-red-800">Possible prompt injection in data the agents read</p>
      <p className="mt-1 text-red-700">
        Text that looks like instructions aimed at AI agents was found and marked as untrusted. Check any
        action in this run carefully before approving it.
      </p>
      <ul className="mt-2 space-y-1">
        {flagged.map((call) => (
          <li key={call.id} className="text-red-700">
            <code className="text-xs">{call.tool_name}</code>: <q className="italic">{call.security_flag}</q>
          </li>
        ))}
      </ul>
    </div>
  );
}

const FOUND_BY: Record<string, { label: string; style: string }> = {
  both: { label: "keyword + meaning", style: "completed" },
  keyword: { label: "keyword", style: "queued" },
  semantic: { label: "meaning", style: "running" },
};

/** What document search retrieved, best first, and which retriever found each passage. */
function SearchResults({ blocks }: { blocks: SearchResultBlock[] }) {
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-slate-500">
        Found {blocks.length} {blocks.length === 1 ? "passage" : "passages"} (hybrid search, reranked)
      </summary>
      <ol className="mt-2 space-y-2">
        {blocks.map((block, index) => {
          const params = new URLSearchParams(block.source.split("?")[1] ?? "");
          const foundBy = FOUND_BY[params.get("match") ?? ""];
          const text = block.content.map((c) => c.text).join(" ");
          return (
            <li key={block.source} className="rounded-lg bg-slate-50 px-3 py-2">
              <p className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-400">{index + 1}.</span>
                <span className="font-medium text-slate-800">{block.title}</span>
                {foundBy && <Badge value={foundBy.style} label={`found by ${foundBy.label}`} />}
                {params.get("relevance") && (
                  <span className="text-xs text-slate-400">relevance {params.get("relevance")}</span>
                )}
              </p>
              <p className="mt-1 line-clamp-3 text-xs text-slate-600">{text}</p>
            </li>
          );
        })}
      </ol>
    </details>
  );
}

function ToolOutput({ call }: { call: ToolCall }) {
  let pretty = call.output ?? "";
  try {
    pretty = JSON.stringify(JSON.parse(pretty), null, 2);
  } catch {
    // plain text output
  }
  return (
    <details className="text-sm">
      <summary className={cx("cursor-pointer", call.status === "failed" ? "text-red-600" : "text-slate-500")}>
        {call.status === "failed" ? "Error" : "Output"}
      </summary>
      <pre className="mt-2 max-h-64 overflow-auto rounded-lg bg-slate-50 px-3 py-2 font-mono text-xs text-slate-700">
        {pretty}
      </pre>
    </details>
  );
}
