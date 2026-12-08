// Typed client for the AgentOS FastAPI backend (see app/schemas in the backend).

export type Role = "member" | "approver" | "admin";
export type RunStatus = "queued" | "running" | "awaiting_approval" | "completed" | "failed";
export type ToolCallStatus =
  | "pending_approval"
  | "approved"
  | "rejected"
  | "executing"
  | "succeeded"
  | "failed";

export interface Membership {
  organization_id: string;
  organization_name: string;
  role: Role;
}

export interface CurrentUser {
  id: string;
  email: string;
  full_name: string;
  organizations: Membership[];
}

export interface Run {
  id: string;
  request: string;
  status: RunStatus;
  result: string | null;
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface Invocation {
  id: string;
  parent_id: string | null;
  agent_name: string;
  input: string;
  status: string;
  result: string | null;
  created_at: string;
}

export interface ToolCall {
  id: string;
  run_id: string;
  invocation_id: string;
  agent_name: string;
  tool_name: string;
  input: Record<string, unknown>;
  requires_approval: boolean;
  status: ToolCallStatus;
  output: string | null;
  decision_comment: string | null;
  created_at: string;
}

export interface RunDetail extends Run {
  usage: { llm_calls: number; input_tokens: number; output_tokens: number; cost_usd: string };
  invocations: Invocation[];
  tool_calls: ToolCall[];
}

export interface Invoice {
  id: string;
  customer_id: string;
  number: string;
  amount: string;
  currency: string;
  issued_on: string;
  due_on: string;
  status: "unpaid" | "paid" | "void";
}

export interface Customer {
  id: string;
  name: string;
  email: string;
  company: string | null;
}

export interface Ticket {
  id: string;
  customer_id: string;
  subject: string;
  status: string;
  priority: string;
  notes: string | null;
  created_at: string;
}

export interface OutboxEmail {
  id: string;
  run_id: string | null;
  to: string;
  subject: string;
  body: string;
  status: string;
  created_at: string;
}

export interface DocumentInfo {
  id: string;
  title: string;
  filename: string;
  chunk_count: number;
  created_at: string;
}

export interface AuditEvent {
  id: string;
  actor_type: "user" | "agent" | "system";
  action: string;
  resource_type: string;
  details: Record<string, unknown>;
  created_at: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface Credentials {
  token: string;
  organizationId?: string;
}

/** Calls the backend; throws ApiError with the server's `detail` message on failure. */
export async function api<T>(
  path: string,
  credentials: Credentials | null,
  init: RequestInit & { json?: unknown } = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (credentials) headers.set("Authorization", `Bearer ${credentials.token}`);
  if (credentials?.organizationId) headers.set("X-Organization-ID", credentials.organizationId);
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  const response = await fetch(`/api/v1${path}`, { ...init, headers, body });
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response));
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const { detail } = await response.json();
    if (typeof detail === "string") return detail;
    // FastAPI validation errors: a list of {loc, msg}.
    if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
  } catch {
    // not JSON
  }
  return `Request failed (${response.status})`;
}

export async function login(email: string, password: string): Promise<string> {
  const response = await fetch("/api/v1/auth/token", {
    method: "POST",
    body: new URLSearchParams({ username: email, password }),
  });
  if (!response.ok) throw new ApiError(response.status, await errorMessage(response));
  return (await response.json()).access_token;
}
