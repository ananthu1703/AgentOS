"use client";

import { Badge, Card, Empty, ErrorNote, PageHeader, formatTime } from "@/components/ui";
import type { AuditEvent } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

const ACTOR_STYLE: Record<string, string> = { user: "user", agent: "running", system: "queued" };

function summary(event: AuditEvent): string {
  const d = event.details as Record<string, string>;
  if (d.passage) return `possible prompt injection: “${d.passage}”`;
  if (d.tool) return `${d.agent ?? ""} · ${d.tool}`;
  if (d.email) return d.email;
  if (d.to) return `to ${d.to}`;
  return event.resource_type;
}

export default function AuditPage() {
  const { organization } = useSession();
  const isAdmin = organization?.role === "admin";
  const { data: events, error } = useApi<AuditEvent[]>(isAdmin ? "/audit-events?limit=100" : null, {
    refreshInterval: 5000,
  });

  const header = (
    <PageHeader
      title="Audit log"
      description="Every action by people and agents, recorded in the same database transaction as the change itself."
    />
  );
  if (!isAdmin) {
    return (
      <div className="mx-auto max-w-4xl">
        {header}
        <Card><Empty>Only admins can see the audit log.</Empty></Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl">
      {header}
      <ErrorNote error={error} />
      <Card>
        {events?.length === 0 && <Empty>No events yet.</Empty>}
        <table className="w-full text-sm">
          <tbody className="divide-y divide-slate-100">
            {events?.map((event) => (
              <tr key={event.id} className="align-top">
                <td className="w-32 px-4 py-2.5 text-xs whitespace-nowrap text-slate-400">
                  {formatTime(event.created_at)}
                </td>
                <td className="w-20 py-2.5">
                  <Badge value={ACTOR_STYLE[event.actor_type]} label={event.actor_type} />
                </td>
                <td className="py-2.5 font-mono text-xs text-slate-900">{event.action}</td>
                <td className="px-4 py-2.5 text-xs text-slate-500">{summary(event)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
