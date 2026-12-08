"use client";

// Who is signed in, and which organization they're working in.
//
// The token lives in localStorage, so this only renders in the browser
// (`use(browser())`); during prerendering the nearest <Suspense> fallback shows.
// Fine for a demo; a production app would rather use an httpOnly cookie.

import { createContext, use, useCallback, useMemo, useState } from "react";
import { browser } from "react-dom";
import useSWR from "swr";

import { api, ApiError, type CurrentUser, type Membership } from "./api";

const TOKEN_KEY = "agentos.token";
const ORG_KEY = "agentos.organization";

interface Session {
  token: string | null;
  user: CurrentUser | undefined;
  /** Set when the signed-in user can't be loaded (e.g. the API is down). */
  userError: unknown;
  organization: Membership | undefined;
  signIn: (token: string) => void;
  signOut: () => void;
  switchOrganization: (organizationId: string) => void;
  /** Fetch from the API as the current user, in the current organization. */
  request: <T>(path: string, init?: Parameters<typeof api>[2]) => Promise<T>;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  use(browser("The sign-in token is stored in localStorage."));

  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY));
  const [organizationId, setOrganizationId] = useState(() => localStorage.getItem(ORG_KEY));

  const signOut = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY);
    setToken(null);
  }, []);

  // SWR keeps retrying on errors, so the app recovers by itself once the API is back.
  const { data: user, error: userError } = useSWR(token ? ["me", token] : null, () =>
    api<CurrentUser>("/users/me", { token: token! }).catch((error) => {
      if (error instanceof ApiError && error.status === 401) signOut(); // expired token
      throw error;
    }),
  );

  const organization =
    user?.organizations.find((o) => o.organization_id === organizationId) ??
    user?.organizations[0];

  const session = useMemo<Session>(
    () => ({
      token,
      user,
      userError,
      organization,
      signIn: (newToken) => {
        localStorage.setItem(TOKEN_KEY, newToken);
        setToken(newToken);
      },
      signOut,
      switchOrganization: (id) => {
        localStorage.setItem(ORG_KEY, id);
        setOrganizationId(id);
      },
      request: <T,>(path: string, init?: Parameters<typeof api>[2]) =>
        api<T>(path, { token: token ?? "", organizationId: organization?.organization_id }, init).catch(
          (error) => {
            if (error instanceof ApiError && error.status === 401) signOut();
            throw error;
          },
        ),
    }),
    [token, user, userError, organization, signOut],
  );

  return <SessionContext value={session}>{children}</SessionContext>;
}

export function useSession(): Session {
  const session = use(SessionContext);
  if (!session) throw new Error("useSession must be used inside <SessionProvider>");
  return session;
}

/** SWR bound to the current organization: `useApi<Run[]>("/runs")`. Pass null to skip. */
export function useApi<T>(path: string | null, options?: Parameters<typeof useSWR<T>>[2]) {
  const { request, organization } = useSession();
  const orgId = organization?.organization_id;
  return useSWR<T>(path && orgId ? [path, orgId] : null, () => request<T>(path!), options);
}
