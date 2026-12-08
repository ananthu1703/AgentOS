"use client";

// Sidebar navigation around every signed-in page. Sends signed-out users to /login.

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import type { ToolCall } from "@/lib/api";
import { useApi, useSession } from "@/lib/session";
import { cx } from "./ui";

const NAV = [
  { href: "/", label: "Agent console", icon: "✦" },
  { href: "/approvals", label: "Approvals", icon: "✓" },
  { href: "/data", label: "Business data", icon: "▦" },
  { href: "/monitoring", label: "Monitoring", icon: "◔" },
  { href: "/evaluations", label: "Evaluations", icon: "◎" },
  { href: "/audit", label: "Audit log", icon: "≡", adminOnly: true },
];

const SETTINGS = [
  { href: "/team", label: "Team", icon: "☺" },
  { href: "/integrations", label: "Integrations", icon: "⇄", adminOnly: true },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { token, user, userError, organization, signOut, switchOrganization } = useSession();
  const router = useRouter();
  const pathname = usePathname();
  // Polled, so the badge appears as soon as an agent asks for approval.
  const { data: pending } = useApi<ToolCall[]>("/approvals", { refreshInterval: 3000 });

  useEffect(() => {
    if (!token) router.replace("/login");
  }, [token, router]);

  if (token && !user && userError) {
    return (
      <div className="grid min-h-screen place-items-center bg-slate-50 px-6">
        <div className="max-w-md rounded-xl border border-slate-200 bg-white p-6 text-center shadow-sm">
          <p className="font-medium text-slate-900">Can&apos;t load your account</p>
          <p className="mt-2 text-sm text-slate-600">
            {userError instanceof Error ? userError.message : String(userError)}
          </p>
          <p className="mt-3 text-xs text-slate-400">This page retries by itself and continues once the API is back.</p>
          <button onClick={signOut} className="mt-4 text-sm text-indigo-600 hover:underline">
            Sign out
          </button>
        </div>
      </div>
    );
  }
  if (!token || !user || !organization) {
    return <div className="grid min-h-screen place-items-center text-slate-400">Loading…</div>;
  }

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-60 shrink-0 flex-col bg-slate-900 text-slate-300">
        <div className="px-5 py-5">
          <p className="text-lg font-semibold tracking-tight text-white">
            Agent<span className="text-indigo-400">OS</span>
          </p>
          <p className="text-xs text-slate-500">Enterprise AI Workforce</p>
        </div>
        <nav className="flex-1 space-y-1 px-3">
          {/* Pages whose API is admin-only are not offered to other roles. */}
          {[...NAV, null, ...SETTINGS].filter((item) => !item?.adminOnly || organization.role === "admin").map((item) => {
            if (item === null) {
              return (
                <p key="settings" className="px-3 pt-4 pb-1 text-xs font-medium tracking-wide text-slate-500 uppercase">
                  Settings
                </p>
              );
            }
            const active =
              item.href === "/" ? pathname === "/" || pathname.startsWith("/runs") : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cx(
                  "flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition",
                  active ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white",
                )}
              >
                <span className="w-4 text-center text-slate-500">{item.icon}</span>
                <span className="flex-1">{item.label}</span>
                {item.href === "/approvals" && pending && pending.length > 0 && (
                  <span className="rounded-full bg-amber-400 px-2 text-xs font-semibold text-slate-900">
                    {pending.length}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>
        <div className="border-t border-slate-800 p-4 text-sm">
          {user.organizations.length > 1 ? (
            <select
              value={organization.organization_id}
              onChange={(e) => switchOrganization(e.target.value)}
              className="mb-2 w-full rounded-md bg-slate-800 px-2 py-1 text-white"
            >
              {user.organizations.map((o) => (
                <option key={o.organization_id} value={o.organization_id}>
                  {o.organization_name}
                </option>
              ))}
            </select>
          ) : (
            <p className="font-medium text-white">{organization.organization_name}</p>
          )}
          <p className="truncate text-xs text-slate-500">
            {user.full_name} · {organization.role}
          </p>
          <button onClick={signOut} className="mt-2 text-xs text-slate-400 hover:text-white">
            Sign out
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 bg-slate-50 px-10 py-8">{children}</main>
    </div>
  );
}
