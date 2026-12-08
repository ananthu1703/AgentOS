"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button, ErrorNote } from "@/components/ui";
import { api, login } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function LoginPage() {
  const { signIn } = useSession();
  const router = useRouter();
  const [mode, setMode] = useState<"signin" | "register">("signin");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(form: FormData) {
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    setBusy(true);
    setError(null);
    try {
      if (mode === "register") {
        // Creates the user and a new organization they administer.
        await api("/auth/register", null, {
          method: "POST",
          json: {
            email,
            password,
            full_name: form.get("full_name"),
            organization_name: form.get("organization_name"),
          },
        });
      }
      signIn(await login(email, password));
      router.replace("/");
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }

  const input =
    "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100";

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <section className="hidden flex-col justify-between bg-slate-900 p-12 text-slate-300 lg:flex">
        <p className="text-xl font-semibold text-white">
          Agent<span className="text-indigo-400">OS</span>
        </p>
        <div>
          <h2 className="text-3xl font-semibold leading-tight text-white">
            Your AI workforce,
            <br />
            with a human in the loop.
          </h2>
          <ul className="mt-6 space-y-2 text-sm">
            <li>✦ An orchestrator plans each request and delegates to specialist agents</li>
            <li>✦ Research, data analysis and workflow agents with real tools</li>
            <li>✦ Sensitive actions wait for human approval</li>
            <li>✦ Every step is recorded in an audit log</li>
          </ul>
        </div>
        <p className="text-xs text-slate-500">Next.js · FastAPI · PostgreSQL · Claude</p>
      </section>

      <section className="flex items-center justify-center p-8">
        <form action={submit} className="w-full max-w-sm space-y-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">
              {mode === "signin" ? "Sign in" : "Create your organization"}
            </h1>
            <p className="mt-1 text-sm text-slate-500">
              {mode === "signin" ? "Welcome back." : "You'll be its admin."}
            </p>
          </div>
          {mode === "register" && (
            <>
              <input name="full_name" placeholder="Your name" required className={input} />
              <input name="organization_name" placeholder="Organization name" required className={input} />
            </>
          )}
          <input name="email" type="email" placeholder="Email" required className={input} />
          <input
            name="password"
            type="password"
            placeholder="Password (min. 8 characters)"
            minLength={8}
            required
            className={input}
          />
          <ErrorNote error={error} />
          <Button type="submit" disabled={busy} className="w-full">
            {busy ? "Please wait…" : mode === "signin" ? "Sign in" : "Create account"}
          </Button>
          <p className="text-center text-sm text-slate-500">
            {mode === "signin" ? "New here? " : "Already have an account? "}
            <button
              type="button"
              onClick={() => {
                setMode(mode === "signin" ? "register" : "signin");
                setError(null);
              }}
              className="font-medium text-indigo-600 hover:underline"
            >
              {mode === "signin" ? "Create an organization" : "Sign in"}
            </button>
          </p>
        </form>
      </section>
    </div>
  );
}
