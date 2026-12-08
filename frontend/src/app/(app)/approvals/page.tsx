"use client";

import { ApprovalCard } from "@/components/approval-card";
import { Card, Empty, PageHeader } from "@/components/ui";
import type { ToolCall } from "@/lib/api";
import { useApi } from "@/lib/session";

export default function ApprovalsPage() {
  const { data: pending, mutate } = useApi<ToolCall[]>("/approvals", { refreshInterval: 3000 });

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="Approvals"
        description="Agents never send emails or change records on their own: each action waits here, exactly as it will be executed."
      />
      {pending?.length === 0 && (
        <Card>
          <Empty>Nothing waiting for approval.</Empty>
        </Card>
      )}
      <div className="space-y-4">
        {pending?.map((call) => (
          <ApprovalCard key={call.id} call={call} onDecided={() => mutate()} showRunLink />
        ))}
      </div>
    </div>
  );
}
