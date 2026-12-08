"use client";

// One action an agent wants to take, shown exactly as it will be executed,
// with approve / reject buttons for approvers.

import Link from "next/link";
import { useState } from "react";

import type { ToolCall } from "@/lib/api";
import { useSession } from "@/lib/session";
import { AgentTag, Button, Card, ErrorNote, formatTime } from "./ui";

export function ToolInput({ call, compact = false }: { call: ToolCall; compact?: boolean }) {
  const input = call.input as Record<string, string>;
  switch (call.tool_name) {
    case "send_email":
      if (compact) {
        return (
          <p className="text-sm text-slate-600">
            To {input.to}: <span className="font-medium text-slate-900">{input.subject}</span>
          </p>
        );
      }
      return (
        <div className="rounded-lg border border-slate-200 text-sm">
          <div className="space-y-0.5 border-b border-slate-100 bg-slate-50 px-3 py-2 text-xs text-slate-600">
            <p><span className="text-slate-400">To:</span> {input.to}</p>
            <p><span className="text-slate-400">Subject:</span> <span className="font-medium text-slate-900">{input.subject}</span></p>
          </div>
          <p className="whitespace-pre-wrap px-3 py-2 text-slate-700">{input.body}</p>
        </div>
      );
    case "update_support_ticket":
      return (
        <div className="rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-700">
          <p className="text-xs text-slate-500">
            Ticket <code>{input.ticket_id.slice(0, 8)}</code> · status: {input.status} · priority: {input.priority}
          </p>
          {input.note && <p className="mt-1">Note: {input.note}</p>}
        </div>
      );
    case "run_sql":
      return (
        <pre className="overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 font-mono text-xs text-slate-100">
          {input.sql}
        </pre>
      );
    case "search_documents":
      return <p className="text-sm text-slate-600">Search: “{input.query}”</p>;
    default:
      return (
        <pre className="overflow-x-auto rounded-lg bg-slate-50 px-3 py-2 font-mono text-xs text-slate-700">
          {JSON.stringify(call.input, null, 2)}
        </pre>
      );
  }
}

const canDecide = (role: string | undefined) => role === "approver" || role === "admin";

export function ApprovalCard({
  call,
  onDecided,
  showRunLink = false,
}: {
  call: ToolCall;
  onDecided: () => void;
  showRunLink?: boolean;
}) {
  const { request, organization } = useSession();
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function decide(decision: "approve" | "reject") {
    setBusy(true);
    setError(null);
    try {
      await request(`/approvals/${call.id}/${decision}`, {
        method: "POST",
        json: { comment: comment.trim() || null },
      });
      onDecided();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }

  return (
    <Card className="border-amber-200 p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-sm">
          <AgentTag name={call.agent_name} />
          <span className="text-slate-600">wants to</span>
          <code className="font-medium text-slate-900">{call.tool_name}</code>
        </p>
        <span className="flex items-center gap-3 text-xs text-slate-400">
          {showRunLink && (
            <Link href={`/runs/${call.run_id}`} className="text-indigo-600 hover:underline">
              View run
            </Link>
          )}
          {formatTime(call.created_at)}
        </span>
      </div>
      <ToolInput call={call} />
      {canDecide(organization?.role) ? (
        <div className="mt-3 flex items-center gap-2">
          <input
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Comment for the agent (optional)"
            className="flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm outline-none focus:border-indigo-500"
          />
          <Button variant="danger" disabled={busy} onClick={() => decide("reject")}>
            Reject
          </Button>
          <Button disabled={busy} onClick={() => decide("approve")}>
            Approve
          </Button>
        </div>
      ) : (
        <p className="mt-3 text-xs text-slate-500">Waiting for an approver.</p>
      )}
      <div className="mt-2">
        <ErrorNote error={error} />
      </div>
    </Card>
  );
}
