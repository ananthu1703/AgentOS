"use client";

// Members of the organization and their roles. Admins can add people who
// already have an account and change roles.

import { useState } from "react";

import { Button, Card, ErrorNote, PageHeader, formatTime } from "@/components/ui";
import type { Member, Role } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";

const ROLES: { value: Role; label: string; description: string }[] = [
  { value: "member", label: "Member", description: "Asks the agents for work and sees the results." },
  { value: "approver", label: "Approver", description: "Also approves or rejects the agents' actions." },
  { value: "admin", label: "Admin", description: "Also manages the team, data, integrations and evaluations." },
];

export default function TeamPage() {
  const { request, organization, user } = useSession();
  const { data, mutate } = useApi<Member[]>("/members");
  const [error, setError] = useState<unknown>(null);
  const isAdmin = organization?.role === "admin";

  async function changeRole(member: Member, role: Role) {
    setError(null);
    try {
      await request(`/members/${member.user_id}`, { method: "PATCH", json: { role } });
      await mutate();
    } catch (e) {
      setError(e);
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader title="Team" description={`People in ${organization?.organization_name} and what they can do.`} />

      <div className="grid gap-3 sm:grid-cols-3">
        {ROLES.map((role) => (
          <div key={role.value} className="rounded-lg border border-slate-200 bg-white px-4 py-3">
            <p className="text-sm font-medium text-slate-900">{role.label}</p>
            <p className="mt-0.5 text-xs text-slate-500">{role.description}</p>
          </div>
        ))}
      </div>

      <ErrorNote error={error} />
      <Card>
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200">
            <tr>
              <th className={th}>Name</th>
              <th className={th}>Email</th>
              <th className={th}>Role</th>
              <th className={th}>Joined</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data?.map((member) => (
              <tr key={member.user_id}>
                <td className={td}>
                  {member.full_name}
                  {member.user_id === user?.id && <span className="text-slate-400"> (you)</span>}
                </td>
                <td className={`${td} text-slate-600`}>{member.email}</td>
                <td className={td}>
                  {isAdmin ? (
                    <select
                      value={member.role}
                      onChange={(e) => changeRole(member, e.target.value as Role)}
                      aria-label={`Role of ${member.full_name}`}
                      className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm"
                    >
                      {ROLES.map((r) => (
                        <option key={r.value} value={r.value}>{r.label}</option>
                      ))}
                    </select>
                  ) : (
                    <span className="capitalize">{member.role}</span>
                  )}
                </td>
                <td className={`${td} text-slate-500`}>{formatTime(member.joined_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {isAdmin && <AddMember onAdded={() => mutate()} />}
    </div>
  );
}

const th = "px-4 py-2 text-left text-xs font-medium text-slate-500";
const td = "px-4 py-2.5";

function AddMember({ onAdded }: { onAdded: () => void }) {
  const { request } = useSession();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await request("/members", { method: "POST", json: { email, role } });
      setEmail("");
      onAdded();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="p-5">
      <h2 className="text-sm font-semibold text-slate-900">Add a member</h2>
      <p className="mt-0.5 text-xs text-slate-500">
        They need an AgentOS account first: they can sign up on the login page with “Create an organization”, then
        you add them here by email.
      </p>
      <form onSubmit={add} className="mt-3 flex flex-wrap gap-3">
        <input
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="colleague@company.com"
          className="min-w-64 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
        />
        <select
          value={role}
          onChange={(e) => setRole(e.target.value as Role)}
          aria-label="Role"
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          {ROLES.map((r) => (
            <option key={r.value} value={r.value}>{r.label}</option>
          ))}
        </select>
        <Button type="submit" disabled={busy}>{busy ? "Adding…" : "Add member"}</Button>
      </form>
      {error ? <div className="mt-3"><ErrorNote error={error} /></div> : null}
    </Card>
  );
}
