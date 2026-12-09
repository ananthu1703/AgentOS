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
  /** Document search results (instead of `output`). */
  output_blocks: SearchResultBlock[] | null;
  decision_comment: string | null;
  /** The suspicious passage, if this tool's output looked like a prompt injection. */
  security_flag: string | null;
  created_at: string;
}

export interface SearchResultBlock {
  type: "search_result";
  source: string; // doc://<document>/chunk-<n>?match=keyword|semantic|both&relevance=<score>
  title: string;
  content: { type: "text"; text: string }[];
}

export interface TraceSpan {
  span_id: string;
  trace_id: string;
  parent_span_id: string | null;
  name: string;
  kind: "run" | "agent" | "llm" | "tool";
  status: "ok" | "error";
  start_time: string;
  end_time: string;
  duration_ms: number;
  attributes: Record<string, unknown>;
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
  injection_warning: string | null;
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

export interface Member {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  joined_at: string;
}

export interface McpServer {
  id: string;
  name: string;
  url: string;
  has_credentials: boolean;
  require_approval: boolean;
  auto_approve_read_only: boolean;
  enabled: boolean;
  created_at: string;
}

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  user_id: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface ApiKeyCreated extends ApiKey {
  key: string;
}

export interface McpTool {
  name: string;
  remote_name: string;
  description: string;
  read_only: boolean;
  requires_approval: boolean;
}

export interface Evaluation {
  id: string;
  status: "running" | "completed" | "failed";
  model: string | null;
  cases_total: number;
  cases_passed: number;
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface EvaluationCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface EvaluationResult {
  case_name: string;
  request: string;
  run_id: string | null;
  passed: boolean;
  checks: EvaluationCheck[];
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string;
  model_latency_ms: number;
  error: string | null;
}

export interface EvaluationDetail extends Evaluation {
  results: EvaluationResult[];
}

export interface AgentStats {
  agent_name: string;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  tool_calls: number;
  failed_tool_calls: number;
}

export interface Monitoring {
  days: number;
  since: string;
  runs: {
    total: number;
    completed: number;
    failed: number;
    awaiting_approval: number;
    in_progress: number;
    success_rate: number | null;
    avg_duration_seconds: number | null;
  };
  usage: {
    llm_calls: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_input_tokens: number;
    cost_usd: string;
    avg_latency_ms: number | null;
    p95_latency_ms: number | null;
  };
  agents: AgentStats[];
  tools: { tool_name: string; calls: number; failed: number; approved: number; rejected: number }[];
  approvals: {
    requested: number;
    approved: number;
    rejected: number;
    pending: number;
    median_decision_seconds: number | null;
  };
  daily: { day: string; runs: number; failed: number; tokens: number; cost_usd: string }[];
  latest_evaluation: Evaluation | null;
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

export function authHeaders(credentials: Credentials | null, base?: HeadersInit): Headers {
  const headers = new Headers(base);
  if (credentials) headers.set("Authorization", `Bearer ${credentials.token}`);
  if (credentials?.organizationId) headers.set("X-Organization-ID", credentials.organizationId);
  return headers;
}

/** Calls the backend; throws ApiError with the server's `detail` message on failure. */
export async function api<T>(
  path: string,
  credentials: Credentials | null,
  init: RequestInit & { json?: unknown } = {},
): Promise<T> {
  const headers = authHeaders(credentials, init.headers);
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
  if (response.status >= 500) {
    // The Next.js proxy answers like this when the FastAPI backend isn't running.
    return `The AgentOS API is not responding (${response.status}). Is the backend running?`;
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
