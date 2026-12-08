// Small presentational building blocks shared by the pages.

import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}

const STATUS_STYLES: Record<string, string> = {
  queued: "bg-slate-100 text-slate-700",
  running: "bg-blue-100 text-blue-700",
  executing: "bg-blue-100 text-blue-700",
  awaiting_approval: "bg-amber-100 text-amber-800",
  pending_approval: "bg-amber-100 text-amber-800",
  completed: "bg-emerald-100 text-emerald-700",
  succeeded: "bg-emerald-100 text-emerald-700",
  approved: "bg-emerald-100 text-emerald-700",
  paid: "bg-emerald-100 text-emerald-700",
  resolved: "bg-emerald-100 text-emerald-700",
  passed: "bg-emerald-100 text-emerald-700",
  failed: "bg-red-100 text-red-700",
  rejected: "bg-red-100 text-red-700",
  unpaid: "bg-orange-100 text-orange-800",
  overdue: "bg-red-100 text-red-700",
  urgent: "bg-red-100 text-red-700",
  high: "bg-orange-100 text-orange-800",
};

export function Badge({ value, label }: { value: string; label?: string }) {
  const animated = value === "running" || value === "executing" || value === "queued";
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        STATUS_STYLES[value] ?? "bg-slate-100 text-slate-700",
      )}
    >
      {animated && <span className="size-1.5 animate-pulse rounded-full bg-current" />}
      {label ?? value.replaceAll("_", " ")}
    </span>
  );
}

export const AGENTS: Record<string, { label: string; color: string; dot: string }> = {
  orchestrator: { label: "Orchestrator", color: "text-violet-700 bg-violet-50 ring-violet-200", dot: "bg-violet-500" },
  research: { label: "Research", color: "text-sky-700 bg-sky-50 ring-sky-200", dot: "bg-sky-500" },
  data_analyst: { label: "Data Analyst", color: "text-emerald-700 bg-emerald-50 ring-emerald-200", dot: "bg-emerald-500" },
  workflow: { label: "Workflow", color: "text-amber-700 bg-amber-50 ring-amber-200", dot: "bg-amber-500" },
};

export function AgentTag({ name }: { name: string }) {
  const agent = AGENTS[name] ?? { label: name, color: "text-slate-700 bg-slate-50 ring-slate-200" };
  return (
    <span className={cx("rounded-md px-2 py-0.5 text-xs font-semibold ring-1 ring-inset", agent.color)}>
      {agent.label}
    </span>
  );
}

export function Card({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={cx("rounded-xl border border-slate-200 bg-white shadow-sm", className)}>
      {children}
    </div>
  );
}

export function PageHeader({ title, description, actions }: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        {description && <p className="mt-1 text-sm text-slate-500">{description}</p>}
      </div>
      {actions}
    </div>
  );
}

export function Button({
  variant = "primary",
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" }) {
  return (
    <button
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 whitespace-nowrap text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
        variant === "primary" && "bg-indigo-600 text-white hover:bg-indigo-500",
        variant === "secondary" && "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
        variant === "danger" && "border border-red-200 bg-white text-red-700 hover:bg-red-50",
        className,
      )}
      {...props}
    />
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-4 py-10 text-center text-sm text-slate-500">{children}</p>;
}

/** Agent answers are Markdown (lists, tables, [n] citations). */
export function MarkdownText({ children }: { children: string }) {
  // Agents write one line per item ("Sources:\n[1] ...\n[2] ..."); Markdown would
  // merge those lines, so keep each one as a line break (except lists and tables).
  const text = children.replace(/([^\n])\n(?=[^\n\-*|\d])/g, "$1  \n");
  return (
    <div className="markdown">
      <Markdown remarkPlugins={[remarkGfm]}>{text}</Markdown>
    </div>
  );
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatMoney(amount: string, currency = "USD"): string {
  return Number(amount).toLocaleString(undefined, { style: "currency", currency });
}

/** 850 → "850 ms", 4200 → "4.2 s", 125000 → "2m 5s". */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}
