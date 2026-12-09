"use client";

// A run's OpenTelemetry trace as a waterfall: one row per span (agents, model
// calls, tools), placed on a shared time axis per execution. A run that waited
// for approval has one execution before the pause and one after.

import { useState } from "react";

import type { TraceSpan } from "@/lib/api";
import { cx, formatDuration } from "./ui";

const KINDS: Record<TraceSpan["kind"], { label: string; bar: string }> = {
  run: { label: "Run", bar: "bg-slate-400" },
  agent: { label: "Agent", bar: "bg-violet-500" },
  llm: { label: "Model call", bar: "bg-indigo-500" },
  tool: { label: "Tool", bar: "bg-amber-500" },
};

interface Row {
  span: TraceSpan;
  depth: number;
  start: number; // ms since the execution started
}

function rows(spans: TraceSpan[]): Row[] {
  const children = new Map<string | null, TraceSpan[]>();
  const ids = new Set(spans.map((s) => s.span_id));
  for (const span of spans) {
    const parent = span.parent_span_id && ids.has(span.parent_span_id) ? span.parent_span_id : null;
    children.set(parent, [...(children.get(parent) ?? []), span]);
  }
  const origin = Math.min(...spans.map((s) => Date.parse(s.start_time)));
  const out: Row[] = [];
  const visit = (parent: string | null, depth: number) => {
    const list = (children.get(parent) ?? []).sort((a, b) => a.start_time.localeCompare(b.start_time));
    for (const span of list) {
      out.push({ span, depth, start: Date.parse(span.start_time) - origin });
      visit(span.span_id, depth + 1);
    }
  };
  visit(null, 0);
  return out;
}

function label(span: TraceSpan): string {
  const a = span.attributes;
  if (span.kind === "llm") {
    const tokens = `${Number(a["gen_ai.usage.input_tokens"] ?? 0).toLocaleString()} in · ${Number(a["gen_ai.usage.output_tokens"] ?? 0).toLocaleString()} out`;
    return `${String(a["gen_ai.agent.name"] ?? "")} · ${tokens}`;
  }
  if (span.kind === "run") return String(a["agentos.run.outcome"] ?? "");
  if (a["agentos.paused_for_approval"]) return "paused for approval";
  return "";
}

export function TraceWaterfall({ spans }: { spans: TraceSpan[] }) {
  const [hovered, setHovered] = useState<string | null>(null);
  if (spans.length === 0) return <p className="text-sm text-slate-400">No trace yet.</p>;

  // One block per execution (trace), in order; gaps between them are approval waits.
  const traces = [...new Set(spans.map((s) => s.trace_id))]
    .map((id) => spans.filter((s) => s.trace_id === id))
    .sort((a, b) => a[0].start_time.localeCompare(b[0].start_time));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-4 text-xs text-slate-600">
        {Object.entries(KINDS).map(([kind, { label: name, bar }]) => (
          <span key={kind} className="flex items-center gap-1.5">
            <span className={cx("h-2 w-4 rounded-sm", bar)} />
            {name}
          </span>
        ))}
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-4 rounded-sm bg-red-500" />
          Error
        </span>
      </div>
      {traces.map((traceSpans, index) => {
        const all = rows(traceSpans);
        const total = Math.max(1, ...traceSpans.map((s) => Date.parse(s.end_time))) -
          Math.min(...traceSpans.map((s) => Date.parse(s.start_time)));
        const previous = traces[index - 1];
        const waited = previous
          ? Date.parse(traceSpans[0].start_time) - Math.max(...previous.map((s) => Date.parse(s.end_time)))
          : 0;
        return (
          <div key={traceSpans[0].trace_id}>
            {previous && (
              <p className="mb-3 flex items-center gap-2 text-xs text-amber-700">
                <span className="h-px flex-1 border-t border-dashed border-amber-300" />
                waited {formatDuration(waited)} for a human decision
                <span className="h-px flex-1 border-t border-dashed border-amber-300" />
              </p>
            )}
            <p className="mb-1 text-xs font-medium text-slate-500">
              Execution {index + 1} · {formatDuration(total)} · trace <code>{traceSpans[0].trace_id.slice(0, 8)}</code>
            </p>
            <ul className="space-y-0.5">
              {all.map(({ span, depth, start }) => (
                <li
                  key={span.span_id}
                  onMouseEnter={() => setHovered(span.span_id)}
                  onMouseLeave={() => setHovered(null)}
                  className={cx("grid grid-cols-[minmax(0,27rem)_1fr] items-center gap-3 rounded px-1 text-xs", hovered === span.span_id && "bg-slate-50")}
                >
                  <span className="truncate" style={{ paddingLeft: `${depth * 0.9}rem` }} title={span.name}>
                    <span className="font-mono text-slate-800">{span.name}</span>
                    {label(span) && <span className="text-slate-400"> · {label(span)}</span>}
                  </span>
                  <span className="relative h-4" title={`${span.name} · ${formatDuration(span.duration_ms)}`}>
                    <span
                      className={cx(
                        "absolute top-0 h-4 rounded-sm",
                        span.status === "error" ? "bg-red-500" : KINDS[span.kind]?.bar ?? "bg-slate-400",
                      )}
                      style={{
                        left: `${(start / total) * 100}%`,
                        width: `max(2px, ${(span.duration_ms / total) * 100}%)`,
                      }}
                    />
                    {(start + span.duration_ms) / total > 0.85 ? (
                      // No room after the bar: label inside its end, on the bar's color.
                      <span
                        className="absolute top-0 pr-1 text-[10px] leading-4 font-medium text-white tabular-nums"
                        style={{ right: `${100 - ((start + span.duration_ms) / total) * 100}%` }}
                      >
                        {formatDuration(span.duration_ms)}
                      </span>
                    ) : (
                      <span
                        className="absolute top-0 text-[10px] leading-4 text-slate-500 tabular-nums"
                        style={{ left: `calc(${((start + span.duration_ms) / total) * 100}% + 4px)` }}
                      >
                        {formatDuration(span.duration_ms)}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
